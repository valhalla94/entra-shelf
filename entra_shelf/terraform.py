"""Terraform orchestration for Entra ID resource management."""

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

TERRAFORM_BINARY = "terraform"


class TerraformError(Exception):
    """Raised when a Terraform operation fails."""

    def __init__(self, message: str, returncode: int = -1, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class TerraformNotFoundError(TerraformError):
    """Raised when the Terraform binary cannot be found."""

    def __init__(self):
        super().__init__(
            "Terraform binary not found. Please install Terraform and ensure it is on your PATH.",
            returncode=-1,
        )


def _find_terraform() -> str:
    """Locate the Terraform binary on the system PATH.

    Returns:
        Absolute path to the Terraform binary.

    Raises:
        TerraformNotFoundError: If Terraform is not installed or not on PATH.
    """
    binary = shutil.which(TERRAFORM_BINARY)
    if binary is None:
        raise TerraformNotFoundError()
    logger.debug("Found Terraform binary at: %s", binary)
    return binary


def _run_terraform(
    args: list[str],
    working_dir: str | Path,
    capture_output: bool = True,
    timeout: int = 300,
) -> subprocess.CompletedProcess:
    """Execute a Terraform subcommand.

    Args:
        args: Terraform subcommand and flags, e.g. ["init", "-no-color"].
        working_dir: Directory from which Terraform will be invoked.
        capture_output: Whether to capture stdout/stderr.
        timeout: Maximum seconds to wait for the process.

    Returns:
        CompletedProcess instance with returncode, stdout, stderr.

    Raises:
        TerraformNotFoundError: If Terraform binary is missing.
        TerraformError: If the subprocess exits with a non-zero return code.
    """
    binary = _find_terraform()
    cmd = [binary] + args
    working_dir = Path(working_dir).resolve()

    if not working_dir.exists():
        raise TerraformError(
            f"Working directory does not exist: {working_dir}"
        )

    logger.info("Running: %s (cwd=%s)", " ".join(cmd), working_dir)

    try:
        result = subprocess.run(
            cmd,
            cwd=str(working_dir),
            capture_output=capture_output,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        # Binary disappeared between _find_terraform() and subprocess.run()
        raise TerraformNotFoundError()
    except subprocess.TimeoutExpired as exc:
        raise TerraformError(
            f"Terraform command timed out after {timeout}s: {' '.join(cmd)}",
            returncode=-1,
        ) from exc
    except OSError as exc:
        raise TerraformError(
            f"OS error while running Terraform: {exc}",
            returncode=-1,
        ) from exc

    if result.returncode != 0:
        stderr = result.stderr or ""
        stdout = result.stdout or ""
        logger.error(
            "Terraform command failed (rc=%d):\nSTDOUT:\n%s\nSTDERR:\n%s",
            result.returncode,
            stdout,
            stderr,
        )
        raise TerraformError(
            f"Terraform exited with code {result.returncode}",
            returncode=result.returncode,
            stderr=stderr,
        )

    logger.debug("Terraform output:\n%s", result.stdout)
    return result


def init(working_dir: str | Path) -> None:
    """Run `terraform init` in the given directory.

    Args:
        working_dir: Path to the Terraform workspace.

    Raises:
        TerraformNotFoundError: If Terraform is not installed.
        TerraformError: If init fails.
    """
    _run_terraform(["init", "-no-color", "-input=false"], working_dir)
    logger.info("Terraform init completed in %s", working_dir)


def apply(working_dir: str | Path, auto_approve: bool = True) -> None:
    """Run `terraform apply` in the given directory.

    Args:
        working_dir: Path to the Terraform workspace.
        auto_approve: Pass -auto-approve flag (default True).

    Raises:
        TerraformNotFoundError: If Terraform is not installed.
        TerraformError: If apply fails.
    """
    args = ["apply", "-no-color", "-input=false"]
    if auto_approve:
        args.append("-auto-approve")
    _run_terraform(args, working_dir)
    logger.info("Terraform apply completed in %s", working_dir)


def destroy(working_dir: str | Path, auto_approve: bool = True) -> None:
    """Run `terraform destroy` in the given directory.

    Args:
        working_dir: Path to the Terraform workspace.
        auto_approve: Pass -auto-approve flag (default True).

    Raises:
        TerraformNotFoundError: If Terraform is not installed.
        TerraformError: If destroy fails.
    """
    args = ["destroy", "-no-color", "-input=false"]
    if auto_approve:
        args.append("-auto-approve")
    _run_terraform(args, working_dir)
    logger.info("Terraform destroy completed in %s", working_dir)


def output(working_dir: str | Path) -> dict[str, Any]:
    """Retrieve Terraform outputs as a dictionary.

    Args:
        working_dir: Path to the Terraform workspace.

    Returns:
        Dictionary of output name -> parsed value.  Returns an empty dict
        if there are no outputs rather than raising.

    Raises:
        TerraformNotFoundError: If Terraform is not installed.
        TerraformError: If the output command fails for a non-empty-state reason.
    """
    try:
        result = _run_terraform(
            ["output", "-no-color", "-json"], working_dir
        )
    except TerraformError as exc:
        # Exit code 1 with empty state produces no output — treat as empty.
        if exc.returncode == 1 and "no outputs defined" in exc.stderr.lower():
            logger.debug("No Terraform outputs defined; returning empty dict.")
            return {}
        raise

    raw = result.stdout.strip()
    if not raw:
        return {}

    try:
        parsed: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TerraformError(
            f"Failed to parse Terraform output JSON: {exc}"
        ) from exc

    # Unwrap the {"key": {"value": ..., "type": ...}} structure.
    return {k: v.get("value") for k, v in parsed.items()}


def generate_user_hcl(
    display_name: str,
    user_principal_name: str,
    password: str,
    group_ids: Optional[list[str]] = None,
) -> str:
    """Generate HCL for an Entra ID user resource.

    Args:
        display_name: Full display name of the user.
        user_principal_name: UPN (e.g. alice@contoso.onmicrosoft.com).
        password: Initial password for the account.
        group_ids: Optional list of Entra group object IDs to assign.

    Returns:
        HCL string suitable for writing to a .tf file.
    """
    # Derive a safe Terraform resource label from the UPN local-part.
    resource_label = user_principal_name.split("@")[0].replace(".", "_").replace("-", "_")

    lines = [
        f'resource "azuread_user" "{resource_label}" {{',
        f'  display_name        = "{display_name}"',
        f'  user_principal_name = "{user_principal_name}"',
        f'  password            = "{password}"',
        '  force_password_change_next_login = true',
        '}',
    ]

    if group_ids:
        for idx, gid in enumerate(group_ids):
            lines += [
                "",
                f'resource "azuread_group_member" "{resource_label}_membership_{idx}" {{',
                f'  group_object_id  = "{gid}"',
                f'  member_object_id = azuread_user.{resource_label}.object_id',
                '}',
            ]

    return "\n".join(lines) + "\n"
