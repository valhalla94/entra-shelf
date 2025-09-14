"""
terraform.py - Terraform HCL generation and execution module for entra-shelf.

This module handles all interactions with Terraform, including:
- Generating HCL configuration files for Entra ID users and groups
- Executing Terraform CLI commands via subprocess orchestration
- Parsing and returning Terraform output values
- Managing per-user Terraform workspaces

Typical usage example::

    from entra_shelf.terraform import TerraformManager

    mgr = TerraformManager(workspace_root="/opt/entra-shelf/tf")
    mgr.generate_user_hcl(
        username="jdoe",
        display_name="Jane Doe",
        email="jdoe@contoso.com",
        groups=["Engineering", "M365-E3"]
    )
    mgr.apply(username="jdoe")
"""

import os
import subprocess
import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class TerraformError(Exception):
    """Raised when a Terraform CLI command exits with a non-zero return code.

    Attributes:
        returncode: The process exit code returned by Terraform.
        stderr: Standard error output captured from the Terraform process.
    """

    def __init__(self, message: str, returncode: int = -1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class TerraformManager:
    """Manages Terraform workspaces, HCL generation, and command execution.

    Each user provisioned by entra-shelf receives a dedicated subdirectory
    under ``workspace_root``. The manager writes ``main.tf`` into that
    directory, then shells out to the ``terraform`` binary to init, plan,
    apply, and destroy resources.

    Args:
        workspace_root: Absolute path to the directory that will contain
            per-user Terraform workspace subdirectories.  Defaults to
            ``./tf_workspaces`` relative to the current working directory.
        terraform_bin: Path or name of the Terraform binary.  Defaults to
            ``"terraform"`` (resolved via ``$PATH``).

    Raises:
        FileNotFoundError: If ``workspace_root`` cannot be created.
    """

    DEFAULT_WORKSPACE_ROOT = Path("tf_workspaces")
    HCL_FILENAME = "main.tf"

    def __init__(
        self,
        workspace_root: Optional[str] = None,
        terraform_bin: str = "terraform",
    ):
        self.workspace_root = (
            Path(workspace_root) if workspace_root else self.DEFAULT_WORKSPACE_ROOT
        )
        self.terraform_bin = terraform_bin
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        logger.debug("TerraformManager initialised with root=%s", self.workspace_root)

    # ------------------------------------------------------------------
    # HCL generation helpers
    # ------------------------------------------------------------------

    def _user_workspace(self, username: str) -> Path:
        """Return the workspace ``Path`` for *username*, creating it if absent."""
        ws = self.workspace_root / username
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def generate_user_hcl(
        self,
        username: str,
        display_name: str,
        email: str,
        groups: Optional[list] = None,
        force_password_change: bool = True,
    ) -> Path:
        """Generate a ``main.tf`` file that provisions an Entra ID user.

        The generated HCL uses the ``azuread`` Terraform provider to create
        an ``azuread_user`` resource and, optionally, adds the user as a
        member of one or more existing ``azuread_group`` data sources.

        Args:
            username: Short username / UPN prefix (e.g. ``"jdoe"``).  Used
                as the Terraform resource label and workspace directory name.
            display_name: Full display name written to ``display_name``
                attribute (e.g. ``"Jane Doe"``).
            email: Full UPN / primary SMTP address
                (e.g. ``"jdoe@contoso.onmicrosoft.com"``).
            groups: Optional list of Entra ID group display-names to add the
                user to.  Each entry produces a
                ``azuread_group_member`` resource block.
            force_password_change: When ``True`` (default) the generated HCL
                sets ``force_password_change = true`` so the user must reset
                their password on first login.

        Returns:
            The ``Path`` of the written ``main.tf`` file.

        Raises:
            OSError: If the file cannot be written to disk.
        """
        groups = groups or []
        ws = self._user_workspace(username)
        hcl_path = ws / self.HCL_FILENAME

        force_pw = "true" if force_password_change else "false"
        group_blocks = self._render_group_blocks(username, groups)

        hcl = (
            'terraform {\n'
            '  required_providers {\n'
            '    azuread = {\n'
            '      source  = "hashicorp/azuread"\n'
            '      version = "~> 2.0"\n'
            '    }\n'
            '  }\n'
            '}\n\n'
            'provider "azuread" {}\n\n'
            f'resource "azuread_user" "{username}" {{\n'
            f'  user_principal_name   = "{email}"\n'
            f'  display_name          = "{display_name}"\n'
            f'  mail_nickname         = "{username}"\n'
            f'  password              = "TempP@ss{username}!"\n'
            f'  force_password_change = {force_pw}\n'
            '}\n'
            f'{group_blocks}'
        )

        hcl_path.write_text(hcl, encoding="utf-8")
        logger.info("Generated HCL for user '%s' at %s", username, hcl_path)
        return hcl_path

    def _render_group_blocks(self, username: str, groups: list) -> str:
        """Return HCL ``azuread_group_member`` blocks for *groups*.

        For each group display-name a ``data "azuread_group"`` source and a
        corresponding ``azuread_group_member`` resource are emitted so that
        the generated configuration is self-contained.

        Args:
            username: Resource label of the user resource being provisioned.
            groups: List of group display-name strings.

        Returns:
            A string of HCL blocks (may be empty if *groups* is empty).
        """
        if not groups:
            return ""
        lines = []
        for group in groups:
            safe_label = group.lower().replace(" ", "_").replace("-", "_")
            lines.append(
                f'\ndata "azuread_group" "{safe_label}" {{\n'
                f'  display_name = "{group}"\n'
                '}\n'
                f'\nresource "azuread_group_member" "{username}_{safe_label}" {{\n'
                f'  group_object_id  = data.azuread_group.{safe_label}.object_id\n'
                f'  member_object_id = azuread_user.{username}.object_id\n'
                '}\n'
            )
        return "".join(lines)

    # ------------------------------------------------------------------
    # Terraform command execution
    # ------------------------------------------------------------------

    def _run(self, args: list, cwd: Path, capture: bool = True) -> subprocess.CompletedProcess:
        """Execute a Terraform command and return the completed process.

        Args:
            args: List of command tokens (e.g. ``["terraform", "init"]``).
            cwd: Working directory in which to run the command.
            capture: When ``True`` stdout and stderr are captured; set
                ``False`` to stream output directly to the terminal.

        Returns:
            A :class:`subprocess.CompletedProcess` instance.

        Raises:
            TerraformError: If the process exits with a non-zero return code.
        """
        logger.debug("Running: %s (cwd=%s)", " ".join(args), cwd)
        result = subprocess.run(
            args,
            cwd=cwd,
            capture_output=capture,
            text=True,
        )
        if result.returncode != 0:
            stderr = result.stderr if capture else ""
            raise TerraformError(
                f"Terraform command failed: {' '.join(args)}",
                returncode=result.returncode,
                stderr=stderr,
            )
        return result

    def init(self, username: str) -> None:
        """Run ``terraform init`` in the user's workspace.

        Downloads provider plugins required by the generated HCL.  Safe to
        call multiple times — Terraform skips re-downloading when the
        ``.terraform`` directory is already present.

        Args:
            username: Username whose workspace should be initialised.

        Raises:
            TerraformError: If ``terraform init`` exits non-zero.
        """
        ws = self._user_workspace(username)
        self._run([self.terraform_bin, "init", "-input=false"], cwd=ws)
        logger.info("terraform init completed for user '%s'", username)

    def plan(self, username: str, plan_file: str = "tfplan") -> Path:
        """Run ``terraform plan`` and save the plan to *plan_file*.

        Args:
            username: Username whose workspace should be planned.
            plan_file: Filename for the saved plan (relative to workspace).
                Defaults to ``"tfplan"``.

        Returns:
            Absolute ``Path`` of the saved plan file.

        Raises:
            TerraformError: If ``terraform plan`` exits non-zero.
        """
        ws = self._user_workspace(username)
        plan_path = ws / plan_file
        self._run(
            [self.terraform_bin, "plan", "-input=false", f"-out={plan_file}"],
            cwd=ws,
        )
        logger.info("terraform plan saved to %s", plan_path)
        return plan_path

    def apply(self, username: str, auto_approve: bool = True) -> None:
        """Run ``terraform apply`` in the user's workspace.

        Applies the most recently generated plan or runs a fresh
        plan-and-apply cycle when *auto_approve* is ``True``.

        Args:
            username: Username whose workspace should be applied.
            auto_approve: When ``True`` (default) passes ``-auto-approve``
                so no interactive prompt is required.  Set ``False`` to
                require manual confirmation (useful in interactive shells).

        Raises:
            TerraformError: If ``terraform apply`` exits non-zero.
        """
        ws = self._user_workspace(username)
        cmd = [self.terraform_bin, "apply", "-input=false"]
        if auto_approve:
            cmd.append("-auto-approve")
        self._run(cmd, cwd=ws)
        logger.info("terraform apply completed for user '%s'", username)

    def destroy(self, username: str, auto_approve: bool = True) -> None:
        """Destroy all Terraform-managed resources for *username*.

        Typically called during offboarding to remove the Entra ID user,
        group memberships, and any associated resources from the tenant.

        Args:
            username: Username whose resources should be destroyed.
            auto_approve: When ``True`` (default) passes ``-auto-approve``.

        Raises:
            TerraformError: If ``terraform destroy`` exits non-zero.
        """
        ws = self._user_workspace(username)
        cmd = [self.terraform_bin, "destroy", "-input=false"]
        if auto_approve:
            cmd.append("-auto-approve")
        self._run(cmd, cwd=ws)
        logger.info("terraform destroy completed for user '%s'", username)

    def output(self, username: str) -> dict:
        """Return Terraform output values for *username* as a dictionary.

        Runs ``terraform output -json`` and parses the result into a plain
        Python dict.  Output values are typically used to retrieve the Entra
        object ID of the provisioned user for storage in the SQLite registry.

        Args:
            username: Username whose workspace outputs should be fetched.

        Returns:
            A dict mapping output name to its value.  Returns an empty dict
            if no outputs are defined in the configuration.

        Raises:
            TerraformError: If the ``terraform output`` command fails.
        """
        ws = self._user_workspace(username)
        result = self._run([self.terraform_bin, "output", "-json"], cwd=ws)
        try:
            raw = json.loads(result.stdout)
            return {k: v.get("value") for k, v in raw.items()}
        except (json.JSONDecodeError, AttributeError):
            logger.warning("Could not parse terraform output for user '%s'", username)
            return {}
