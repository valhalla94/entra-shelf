"""Terraform HCL generation and orchestration for Entra ID resources."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_TERRAFORM_DIR = Path("terraform_workspaces")


class TerraformError(Exception):
    """Raised when a Terraform operation fails."""


class TerraformManager:
    """Manages Terraform workspaces and HCL file generation for Entra ID resources."""

    def __init__(self, workspace_root: Path = DEFAULT_TERRAFORM_DIR) -> None:
        self.workspace_root = Path(workspace_root)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        logger.debug("TerraformManager initialised with workspace: %s", self.workspace_root)

    def workspace_path(self, user_id: str) -> Path:
        """Return the workspace directory for a given user."""
        return self.workspace_root / user_id

    def generate_user_hcl(self, user: dict[str, Any]) -> Path:
        """Generate a Terraform HCL file for an Entra ID user.

        Args:
            user: Dictionary containing user attributes such as
                  ``display_name``, ``user_principal_name``, and ``department``.

        Returns:
            Path to the generated ``.tf`` file.
        """
        user_id: str = user["user_principal_name"].replace("@", "_at_").replace(".", "_")
        workspace = self.workspace_path(user_id)
        workspace.mkdir(parents=True, exist_ok=True)

        hcl_content = self._build_user_hcl(user)
        hcl_path = workspace / "main.tf"
        hcl_path.write_text(hcl_content, encoding="utf-8")
        logger.info("Generated HCL for user '%s' at %s", user_id, hcl_path)
        return hcl_path

    def _build_user_hcl(self, user: dict[str, Any]) -> str:
        """Render HCL content for a user resource."""
        display_name = user.get("display_name", "")
        upn = user["user_principal_name"]
        department = user.get("department", "")
        password = user.get("temp_password", "TempP@ss123!")

        return (
            'terraform {\n'
            '  required_providers {\n'
            '    azuread = {\n'
            '      source  = "hashicorp/azuread"\n'
            '      version = "~> 2.47"\n'
            '    }\n'
            '  }\n'
            '}\n\n'
            'provider "azuread" {}\n\n'
            'resource "azuread_user" "user" {\n'
            f'  display_name        = "{display_name}"\n'
            f'  user_principal_name = "{upn}"\n'
            f'  department          = "{department}"\n'
            f'  password            = "{password}"\n'
            '  force_password_change_on_next_login = true\n'
            '}\n'
        )

    def init(self, user_id: str) -> None:
        """Run ``terraform init`` in the user workspace."""
        self._run(["terraform", "init"], user_id)

    def apply(self, user_id: str) -> None:
        """Run ``terraform apply -auto-approve`` in the user workspace."""
        self._run(["terraform", "apply", "-auto-approve"], user_id)

    def destroy(self, user_id: str) -> None:
        """Run ``terraform destroy -auto-approve`` in the user workspace."""
        self._run(["terraform", "destroy", "-auto-approve"], user_id)

    def _run(self, cmd: list[str], user_id: str) -> subprocess.CompletedProcess[str]:
        """Execute a Terraform command inside the correct workspace."""
        workspace = self.workspace_path(user_id)
        if not workspace.exists():
            raise TerraformError(f"Workspace not found for user '{user_id}': {workspace}")

        logger.info("Running: %s in %s", " ".join(cmd), workspace)
        result = subprocess.run(
            cmd,
            cwd=workspace,
            capture_output=True,
            text=True,
            env={**os.environ},
        )
        if result.returncode != 0:
            raise TerraformError(
                f"Command {cmd} failed (exit {result.returncode}):\n{result.stderr}"
            )
        logger.debug("stdout: %s", result.stdout)
        return result
