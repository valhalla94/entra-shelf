import os
import subprocess
import logging
import shutil
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 300  # seconds


class TerraformError(Exception):
    """Raised when a Terraform operation fails."""
    pass


class TerraformNotFoundError(TerraformError):
    """Raised when the Terraform binary cannot be located."""
    pass


def _get_terraform_binary() -> str:
    """Locate the Terraform binary on the system PATH.

    Returns:
        str: Absolute path to the terraform executable.

    Raises:
        TerraformNotFoundError: If terraform is not found on PATH.
    """
    binary = shutil.which("terraform")
    if binary is None:
        raise TerraformNotFoundError(
            "terraform binary not found on PATH. "
            "Please install Terraform: https://developer.hashicorp.com/terraform/install"
        )
    return binary


def _run_terraform(
    args: list[str],
    cwd: str,
    timeout: int = DEFAULT_TIMEOUT,
    env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run a terraform subcommand and return the completed process.

    Args:
        args: List of arguments to pass to terraform (e.g. ["init"]).
        cwd: Working directory in which to run the command.
        timeout: Maximum seconds to wait before killing the process.
        env: Optional environment variables to merge with the current environment.

    Returns:
        subprocess.CompletedProcess: Result of the subprocess call.

    Raises:
        TerraformNotFoundError: If the terraform binary is missing.
        TerraformError: If terraform exits with a non-zero return code or times out.
    """
    binary = _get_terraform_binary()
    cmd = [binary] + args

    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    logger.debug("Running command: %s (cwd=%s)", " ".join(cmd), cwd)

    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            env=merged_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise TerraformError(
            f"Terraform command timed out after {timeout}s: {' '.join(cmd)}"
        ) from exc
    except FileNotFoundError as exc:
        # Binary disappeared between the which() check and subprocess.run()
        raise TerraformNotFoundError(
            f"Terraform binary not found when executing: {' '.join(cmd)}"
        ) from exc

    if result.returncode != 0:
        logger.error("Terraform stderr:\n%s", result.stderr)
        raise TerraformError(
            f"Terraform command failed (exit {result.returncode}): {' '.join(args)}\n"
            f"{result.stderr.strip()}"
        )

    logger.debug("Terraform stdout:\n%s", result.stdout)
    return result


def generate_user_hcl(
    username: str,
    display_name: str,
    tenant_domain: str,
    groups: Optional[list[str]] = None,
    output_dir: str = ".",
) -> str:
    """Generate a Terraform HCL file for an Entra ID user.

    Args:
        username: The user principal name prefix (before the @).
        display_name: Human-readable display name.
        tenant_domain: Azure tenant domain (e.g. contoso.onmicrosoft.com).
        groups: Optional list of Entra ID group display names to assign.
        output_dir: Directory in which to write the .tf file.

    Returns:
        str: Path to the generated .tf file.
    """
    upn = f"{username}@{tenant_domain}"
    groups = groups or []

    group_blocks = ""
    for group in groups:
        safe_name = group.lower().replace(" ", "_")
        group_blocks += (
            f'\nresource "azuread_group_member" "{username}_{safe_name}" {{\n'
            f'  group_object_id  = azuread_group.{safe_name}.id\n'
            f'  member_object_id = azuread_user.{username}.object_id\n'
            f'}}\n'
        )

    hcl = (
        f'resource "azuread_user" "{username}" {{\n'
        f'  user_principal_name   = "{upn}"\n'
        f'  display_name          = "{display_name}"\n'
        f'  mail_nickname         = "{username}"\n'
        f'  password              = var.initial_password\n'
        f'  force_password_change = true\n'
        f'}}\n'
        f'{group_blocks}'
    )

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    tf_path = os.path.join(output_dir, f"{username}.tf")
    with open(tf_path, "w", encoding="utf-8") as fh:
        fh.write(hcl)

    logger.info("Generated HCL file: %s", tf_path)
    return tf_path


def init(working_dir: str, timeout: int = DEFAULT_TIMEOUT) -> None:
    """Run terraform init in the given directory.

    Args:
        working_dir: Path to the Terraform workspace directory.
        timeout: Seconds before the subprocess is killed.

    Raises:
        TerraformNotFoundError: If terraform is not installed.
        TerraformError: If init fails or times out.
    """
    _run_terraform(["init", "-input=false"], cwd=working_dir, timeout=timeout)
    logger.info("terraform init completed in %s", working_dir)


def apply(
    working_dir: str,
    var_file: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """Run terraform apply in the given directory.

    Args:
        working_dir: Path to the Terraform workspace directory.
        var_file: Optional path to a .tfvars file.
        timeout: Seconds before the subprocess is killed.

    Raises:
        TerraformNotFoundError: If terraform is not installed.
        TerraformError: If apply fails or times out.
    """
    args = ["apply", "-auto-approve", "-input=false"]
    if var_file:
        args += ["-var-file", var_file]
    _run_terraform(args, cwd=working_dir, timeout=timeout)
    logger.info("terraform apply completed in %s", working_dir)


def destroy(
    working_dir: str,
    var_file: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """Run terraform destroy in the given directory.

    Args:
        working_dir: Path to the Terraform workspace directory.
        var_file: Optional path to a .tfvars file.
        timeout: Seconds before the subprocess is killed.

    Raises:
        TerraformNotFoundError: If terraform is not installed.
        TerraformError: If destroy fails or times out.
    """
    args = ["destroy", "-auto-approve", "-input=false"]
    if var_file:
        args += ["-var-file", var_file]
    _run_terraform(args, cwd=working_dir, timeout=timeout)
    logger.info("terraform destroy completed in %s", working_dir)
