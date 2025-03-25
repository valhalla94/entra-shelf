"""SQLite-backed lifecycle registry for tracking Entra ID users and Docker containers."""

import sqlite3
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path.home() / ".entra_shelf" / "registry.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    upn TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    object_id TEXT,
    state TEXT NOT NULL DEFAULT 'provisioning',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    offboarded_at TEXT
);

CREATE TABLE IF NOT EXISTS containers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_upn TEXT NOT NULL,
    container_id TEXT,
    container_name TEXT NOT NULL,
    image TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'linux',
    state TEXT NOT NULL DEFAULT 'creating',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    destroyed_at TEXT,
    FOREIGN KEY (user_upn) REFERENCES users(upn)
);

CREATE TABLE IF NOT EXISTS terraform_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_upn TEXT NOT NULL,
    workspace TEXT NOT NULL,
    tf_state_path TEXT,
    last_apply_at TEXT,
    last_destroy_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    FOREIGN KEY (user_upn) REFERENCES users(upn)
);
"""

USER_STATES = {
    "provisioning",
    "active",
    "suspended",
    "offboarding",
    "offboarded",
}

CONTAINER_STATES = {
    "creating",
    "running",
    "stopped",
    "destroying",
    "destroyed",
}


class RegistryError(Exception):
    """Raised for registry-level errors."""


class Registry:
    """Manages lifecycle state for users and containers in a local SQLite database."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None

    def connect(self) -> None:
        """Open the database connection and initialize schema."""
        if self._conn is not None:
            return
        logger.debug("Connecting to registry at %s", self.db_path)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def close(self) -> None:
        """Close the database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Registry":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def _init_schema(self) -> None:
        """Create tables if they don't already exist."""
        self._conn.executescript(SCHEMA)
        self._conn.commit()
        logger.debug("Schema initialized.")

    def _now(self) -> str:
        return datetime.utcnow().isoformat()

    # ------------------------------------------------------------------
    # User operations
    # ------------------------------------------------------------------

    def add_user(
        self,
        upn: str,
        display_name: str,
        tenant_id: str,
        object_id: Optional[str] = None,
    ) -> int:
        """Insert a new user record and return the row id."""
        now = self._now()
        try:
            cur = self._conn.execute(
                """
                INSERT INTO users (upn, display_name, tenant_id, object_id, state, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'provisioning', ?, ?)
                """,
                (upn, display_name, tenant_id, object_id, now, now),
            )
            self._conn.commit()
            logger.info("Registered user %s (row %d)", upn, cur.lastrowid)
            return cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise RegistryError(f"User '{upn}' already exists in registry.") from exc

    def get_user(self, upn: str) -> Optional[Dict[str, Any]]:
        """Fetch a single user record by UPN."""
        row = self._conn.execute(
            "SELECT * FROM users WHERE upn = ?", (upn,)
        ).fetchone()
        return dict(row) if row else None

    def list_users(
        self, state: Optional[str] = None, tenant_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return all users, optionally filtered by state or tenant."""
        query = "SELECT * FROM users WHERE 1=1"
        params: list = []
        if state:
            query += " AND state = ?"
            params.append(state)
        if tenant_id:
            query += " AND tenant_id = ?"
            params.append(tenant_id)
        rows = self._conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def update_user_state(self, upn: str, state: str) -> None:
        """Transition a user to a new lifecycle state."""
        if state not in USER_STATES:
            raise RegistryError(
                f"Invalid user state '{state}'. Must be one of: {USER_STATES}"
            )
        now = self._now()
        extra_fields = ""
        if state == "offboarded":
            extra_fields = ", offboarded_at = ?"
            self._conn.execute(
                f"UPDATE users SET state = ?, updated_at = ?{extra_fields} WHERE upn = ?",
                (state, now, now, upn),
            )
        else:
            self._conn.execute(
                "UPDATE users SET state = ?, updated_at = ? WHERE upn = ?",
                (state, now, upn),
            )
        self._conn.commit()
        logger.info("User %s transitioned to state '%s'", upn, state)

    def set_user_object_id(self, upn: str, object_id: str) -> None:
        """Store the Entra object ID after successful Terraform apply."""
        now = self._now()
        self._conn.execute(
            "UPDATE users SET object_id = ?, updated_at = ? WHERE upn = ?",
            (object_id, now, upn),
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Container operations
    # ------------------------------------------------------------------

    def add_container(
        self,
        user_upn: str,
        container_name: str,
        image: str,
        platform: str = "linux",
    ) -> int:
        """Register a container record and return the row id."""
        now = self._now()
        cur = self._conn.execute(
            """
            INSERT INTO containers (user_upn, container_name, image, platform, state, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'creating', ?, ?)
            """,
            (user_upn, container_name, image, platform, now, now),
        )
        self._conn.commit()
        logger.info("Registered container '%s' for user %s", container_name, user_upn)
        return cur.lastrowid

    def update_container_id(self, container_name: str, container_id: str) -> None:
        """Store the Docker container ID once the container is created."""
        now = self._now()
        self._conn.execute(
            "UPDATE containers SET container_id = ?, updated_at = ? WHERE container_name = ?",
            (container_id, now, container_name),
        )
        self._conn.commit()

    def update_container_state(self, container_name: str, state: str) -> None:
        """Transition a container to a new state."""
        if state not in CONTAINER_STATES:
            raise RegistryError(
                f"Invalid container state '{state}'. Must be one of: {CONTAINER_STATES}"
            )
        now = self._now()
        extra_fields = ""
        if state == "destroyed":
            extra_fields = ", destroyed_at = ?"
            self._conn.execute(
                f"UPDATE containers SET state = ?, updated_at = ?{extra_fields} WHERE container_name = ?",
                (state, now, now, container_name),
            )
        else:
            self._conn.execute(
                "UPDATE containers SET state = ?, updated_at = ? WHERE container_name = ?",
                (state, now, container_name),
            )
        self._conn.commit()
        logger.info("Container '%s' transitioned to state '%s'", container_name, state)

    def get_containers_for_user(self, user_upn: str) -> List[Dict[str, Any]]:
        """Return all container records for the given user."""
        rows = self._conn.execute(
            "SELECT * FROM containers WHERE user_upn = ?", (user_upn,)
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Terraform state operations
    # ------------------------------------------------------------------

    def upsert_terraform_state(
        self,
        user_upn: str,
        workspace: str,
        tf_state_path: Optional[str] = None,
    ) -> None:
        """Insert or update the Terraform state record for a user workspace."""
        now = self._now()
        existing = self._conn.execute(
            "SELECT id FROM terraform_states WHERE user_upn = ? AND workspace = ?",
            (user_upn, workspace),
        ).fetchone()
        if existing:
            self._conn.execute(
                """
                UPDATE terraform_states
                SET tf_state_path = ?, last_apply_at = ?, status = 'applied'
                WHERE user_upn = ? AND workspace = ?
                """,
                (tf_state_path, now, user_upn, workspace),
            )
        else:
            self._conn.execute(
                """
                INSERT INTO terraform_states (user_upn, workspace, tf_state_path, last_apply_at, status)
                VALUES (?, ?, ?, ?, 'applied')
                """,
                (user_upn, workspace, tf_state_path, now),
            )
        self._conn.commit()
        logger.info("Terraform state upserted for %s / %s", user_upn, workspace)

    def mark_terraform_destroyed(self, user_upn: str, workspace: str) -> None:
        """Record that Terraform resources for this workspace have been destroyed."""
        now = self._now()
        self._conn.execute(
            """
            UPDATE terraform_states
            SET last_destroy_at = ?, status = 'destroyed'
            WHERE user_upn = ? AND workspace = ?
            """,
            (now, user_upn, workspace),
        )
        self._conn.commit()
        logger.info("Terraform state marked destroyed for %s / %s", user_upn, workspace)

    def get_terraform_state(self, user_upn: str, workspace: str) -> Optional[Dict[str, Any]]:
        """Fetch the Terraform state record for a user and workspace."""
        row = self._conn.execute(
            "SELECT * FROM terraform_states WHERE user_upn = ? AND workspace = ?",
            (user_upn, workspace),
        ).fetchone()
        return dict(row) if row else None
