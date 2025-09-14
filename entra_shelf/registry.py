"""
registry.py - SQLite-backed lifecycle registry for entra-shelf.

This module provides a lightweight, file-based registry that tracks the
provisioning state of every user managed by entra-shelf.  All state is
persisted in a single SQLite database so that the tool can resume after a
restart and evaluate offboarding schedules without an external service.

Schema overview::

    users
    -----
    id             INTEGER  PRIMARY KEY AUTOINCREMENT
    username       TEXT     UNIQUE NOT NULL
    display_name   TEXT
    email          TEXT
    entra_id       TEXT     -- Azure AD object ID, populated after apply
    state          TEXT     -- 'pending' | 'active' | 'offboarding' | 'removed'
    container_id   TEXT     -- Docker container ID for the user's workspace
    created_at     TEXT     -- ISO-8601 UTC timestamp
    updated_at     TEXT     -- ISO-8601 UTC timestamp
    offboard_at    TEXT     -- ISO-8601 UTC scheduled offboard time (nullable)

Typical usage example::

    from entra_shelf.registry import Registry

    reg = Registry("/var/lib/entra-shelf/registry.db")
    reg.add_user(
        username="jdoe",
        display_name="Jane Doe",
        email="jdoe@contoso.onmicrosoft.com",
    )
    reg.set_state("jdoe", "active")
    users_due = reg.users_due_for_offboarding()
"""

import sqlite3
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# Valid lifecycle states for a managed user.
VALID_STATES = frozenset({"pending", "active", "offboarding", "removed"})

_CREATE_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    UNIQUE NOT NULL,
    display_name  TEXT,
    email         TEXT,
    entra_id      TEXT,
    state         TEXT    NOT NULL DEFAULT 'pending',
    container_id  TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    offboard_at   TEXT
);
"""


def _utcnow() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class RegistryError(Exception):
    """Base exception for Registry operations.

    Subclass this to distinguish between specific error categories
    (e.g. duplicate usernames, invalid state transitions) in calling code.
    """


class UserNotFoundError(RegistryError):
    """Raised when an operation targets a username that does not exist."""


class InvalidStateError(RegistryError):
    """Raised when an unsupported lifecycle state value is supplied."""


class Registry:
    """SQLite-backed store for entra-shelf user lifecycle records.

    All database operations are synchronous and executed within explicit
    transactions.  The database file is created (including parent
    directories) if it does not already exist.

    Args:
        db_path: Filesystem path for the SQLite database file.  Pass
            ``":memory:"`` to use an in-memory database (useful for tests).

    Example::

        reg = Registry("/var/lib/entra-shelf/registry.db")
        reg.add_user("jdoe", "Jane Doe", "jdoe@contoso.com")
        print(reg.get_user("jdoe"))
    """

    def __init__(self, db_path: str = "entra_shelf.db"):
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._migrate()
        logger.debug("Registry opened at '%s'", db_path)

    # ------------------------------------------------------------------
    # Schema management
    # ------------------------------------------------------------------

    def _migrate(self) -> None:
        """Apply schema migrations to bring the database up to date.

        Currently only creates the ``users`` table if it does not exist.
        Future versions may add additional migration steps.
        """
        with self._conn:
            self._conn.execute(_CREATE_USERS_TABLE)
        logger.debug("Schema migration complete")

    # ------------------------------------------------------------------
    # User CRUD
    # ------------------------------------------------------------------

    def add_user(
        self,
        username: str,
        display_name: str,
        email: str,
        offboard_at: Optional[str] = None,
    ) -> int:
        """Insert a new user record with state ``'pending'``.

        Args:
            username: Short username / UPN prefix used as the unique key
                (e.g. ``"jdoe"``).
            display_name: Human-readable full name (e.g. ``"Jane Doe"``).
            email: Primary SMTP / UPN address
                (e.g. ``"jdoe@contoso.onmicrosoft.com"``).
            offboard_at: Optional ISO-8601 UTC timestamp at which automated
                offboarding should be triggered.  ``None`` means the user
                will not be offboarded automatically.

        Returns:
            The auto-incremented primary key ``id`` of the inserted row.

        Raises:
            RegistryError: If a user with the same *username* already exists
                (wraps ``sqlite3.IntegrityError``).
        """
        now = _utcnow()
        try:
            with self._conn:
                cursor = self._conn.execute(
                    """
                    INSERT INTO users
                        (username, display_name, email, state, created_at, updated_at, offboard_at)
                    VALUES
                        (?, ?, ?, 'pending', ?, ?, ?)
                    """,
                    (username, display_name, email, now, now, offboard_at),
                )
            logger.info("Registered user '%s' (id=%d)", username, cursor.lastrowid)
            return cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise RegistryError(f"User '{username}' already exists in the registry.") from exc

    def get_user(self, username: str) -> Dict:
        """Retrieve a single user record by *username*.

        Args:
            username: The username to look up.

        Returns:
            A dictionary with keys matching the ``users`` table columns.

        Raises:
            UserNotFoundError: If no record with *username* exists.
        """
        row = self._conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if row is None:
            raise UserNotFoundError(f"No registry entry found for user '{username}'.")
        return dict(row)

    def list_users(self, state: Optional[str] = None) -> List[Dict]:
        """Return all user records, optionally filtered by *state*.

        Args:
            state: When provided, only records with a matching ``state``
                value are returned.  Must be one of ``'pending'``,
                ``'active'``, ``'offboarding'``, or ``'removed'``.
                Pass ``None`` (default) to return all records.

        Returns:
            A list of dicts, each representing one user row.  May be empty.

        Raises:
            InvalidStateError: If *state* is not a recognised lifecycle state.
        """
        if state is not None and state not in VALID_STATES:
            raise InvalidStateError(
                f"'{state}' is not a valid state. Choose from: {sorted(VALID_STATES)}"
            )
        if state:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE state = ? ORDER BY created_at", (state,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM users ORDER BY created_at"
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # State management
    # ------------------------------------------------------------------

    def set_state(self, username: str, state: str) -> None:
        """Update the lifecycle *state* for *username*.

        Args:
            username: The username whose state should be updated.
            state: New lifecycle state.  Must be one of ``'pending'``,
                ``'active'``, ``'offboarding'``, or ``'removed'``.

        Raises:
            InvalidStateError: If *state* is not a recognised value.
            UserNotFoundError: If *username* does not exist in the registry.
        """
        if state not in VALID_STATES:
            raise InvalidStateError(
                f"'{state}' is not a valid state. Choose from: {sorted(VALID_STATES)}"
            )
        self._assert_exists(username)
        with self._conn:
            self._conn.execute(
                "UPDATE users SET state = ?, updated_at = ? WHERE username = ?",
                (state, _utcnow(), username),
            )
        logger.info("User '%s' state -> '%s'", username, state)

    def set_entra_id(self, username: str, entra_id: str) -> None:
        """Persist the Azure AD object ID returned after Terraform apply.

        Args:
            username: The username to update.
            entra_id: The Azure AD object (GUID) for the provisioned user.

        Raises:
            UserNotFoundError: If *username* does not exist in the registry.
        """
        self._assert_exists(username)
        with self._conn:
            self._conn.execute(
                "UPDATE users SET entra_id = ?, updated_at = ? WHERE username = ?",
                (entra_id, _utcnow(), username),
            )
        logger.debug("Set entra_id for '%s': %s", username, entra_id)

    def set_container_id(self, username: str, container_id: str) -> None:
        """Store the Docker container ID for *username*'s workspace container.

        Args:
            username: The username to update.
            container_id: Short or full Docker container ID or name.

        Raises:
            UserNotFoundError: If *username* does not exist in the registry.
        """
        self._assert_exists(username)
        with self._conn:
            self._conn.execute(
                "UPDATE users SET container_id = ?, updated_at = ? WHERE username = ?",
                (container_id, _utcnow(), username),
            )
        logger.debug("Set container_id for '%s': %s", username, container_id)

    # ------------------------------------------------------------------
    # Offboarding helpers
    # ------------------------------------------------------------------

    def users_due_for_offboarding(self) -> List[Dict]:
        """Return active users whose ``offboard_at`` time has passed.

        Queries for all records where:
        - ``state`` is ``'active'``
        - ``offboard_at`` is not ``NULL``
        - ``offboard_at`` <= current UTC time

        Returns:
            A (possibly empty) list of user dicts ready for offboarding.
        """
        now = _utcnow()
        rows = self._conn.execute(
            """
            SELECT * FROM users
            WHERE state = 'active'
              AND offboard_at IS NOT NULL
              AND offboard_at <= ?
            ORDER BY offboard_at
            """,
            (now,),
        ).fetchall()
        users = [dict(r) for r in rows]
        if users:
            logger.info(
                "%d user(s) due for offboarding as of %s", len(users), now
            )
        return users

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _assert_exists(self, username: str) -> None:
        """Raise :exc:`UserNotFoundError` if *username* is not registered.

        Args:
            username: Username to verify.

        Raises:
            UserNotFoundError: When no matching row is found.
        """
        row = self._conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if row is None:
            raise UserNotFoundError(f"No registry entry found for user '{username}'.")

    def close(self) -> None:
        """Close the underlying SQLite connection.

        Should be called when the registry is no longer needed, especially
        in long-running daemon processes, to release file handles cleanly.
        """
        self._conn.close()
        logger.debug("Registry connection closed.")

    def __enter__(self):
        """Support usage as a context manager."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Close the registry connection on context exit."""
        self.close()
        return False
