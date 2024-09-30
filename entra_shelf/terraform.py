"""Terraform orchestration for Entra ID resource provisioning."""

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 300  # 5 minutes
TERRAFORM_BINARY = "terraform"


class TerraformError(Exception):
    """Raised when a Terraform operation fails."""

    def __init__(self, message: str, returncode: Optional[int] = None, stderr: Optional[str] = None):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


class TerraformBinaryNotFoundError(TerraformError):
    """Raised when the Terraform binary cannot be located on PATH."""

    def __init__(self):
        super().__init__(
            "Terraform binary not found. Please install Terraform and ensure it is available on PATH. "
            "See https://developer.hashicorp.com/terraform/downloads for installation instructions."
        )


class TerraformTimeoutError(TerraformError):
    """Raised when a Terraform subprocess exceeds the allowed timeout."""

    def __init__(self, command: str, timeout: int):
        super().__init__(
            f"Terraform command '{command}' timed out after {timeout} seconds."
        )
        self.command = command
        self.timeout = timeout


def _find_terraform_binary() -> str:
    """Locate the Terraform binary on the system PATH.

    Returns:
        Absolute path to the Terraform binary.

    Raises:
        TerraformBinaryNotFoundError: If the binary is not found.
    """
    binary_path = shutil.which(TERRAFORM_BINARY)
    if binary_path is None:
        raise TerraformBinaryNotFoundError()
    logger.debug("Found Terraform binary at: %s", binary_path)
    return binary_path


def _run_terraform(
    args: list[str],
    working_dir: Path,
    timeout: int = DEFAULT_TIMEOUT,
    env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run a Terraform subprocess with the given arguments.

    Args:
        args: List of Terraform subcommand and flags, e.g. ["init"].
        working_dir: Directory in which to run Terraform.
        timeout: Maximum seconds to wait for the process to complete.
        env: Optional environment variable overrides.

    Returns:
        CompletedProcess instance with stdout and stderr captured.

    Raises:
        TerraformBinaryNotFoundError: If Terraform is not installed.
        TerraformTimeoutError: If the command exceeds the timeout.
        TerraformError: If the command exits with a non-zero return code.
    """
    binary = _find_terraform_binary()
    cmd = [binary] + args

    process_env = os.environ.copy()
    if env:
        process_env.update(env)

    # Disable interactive prompts in CI/automation contexts
    process_env.setdefault("TF_INPUT", "false")

    logger.debug("Running Terraform command: %s (cwd=%s)", " ".join(cmd), working_dir)

    try:
        result = subprocess.run(
            cmd,
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=process_env,
        )
    except subprocess.TimeoutExpired as exc:
        subcommand = args[0] if args else "unknown"
        logger.error(
            "Terraform '%s' timed out after %d seconds in %s",
            subcommand,
            timeout,
            working_dir,
        )
        raise TerraformTimeoutError(command=subcommand, timeout=timeout) from exc
    except FileNotFoundError as exc:
        # Can occur if the binary disappears between the which() check and subprocess.run()
        raise TerraformBinaryNotFoundError() from exc

    if result.returncode != 0:
        logger.error(
            "Terraform command failed (rc=%d):\nSTDOUT: %s\nSTDERR: %s",
            result.returncode,
            result.stdout.strip(),
            result.stderr.strip(),
        )
        raise TerraformError(
            f"Terraform {args[0]!r} failed with return code {result.returncode}.",
            returncode=result.returncode,
            stderr=result.stderr,
        )

    logger.debug("Terraform command succeeded.\nSTDOUT: %s", result.stdout.strip())
    return result


def terraform_init(working_dir: Path, timeout: int = DEFAULT_TIMEOUT) -> None:
    """Run `terraform init` in the specified directory.

    Args:
        working_dir: Path to the directory containing .tf files.
        timeout: Subprocess timeout in seconds.
    """
    logger.info("Initialising Terraform workspace at %s", working_dir)
    _run_terraform(["init", "-upgrade"], working_dir=working_dir, timeout=timeout)


def terraform_apply(
    working_dir: Path,
    var_file: Optional[Path] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """Run `terraform apply` in the specified directory.

    Args:
        working_dir: Path to the directory containing .tf files.
        var_file: Optional path to a .tfvars file.
        timeout: Subprocess timeout in seconds.
    """
    logger.info("Applying Terraform plan in %s", working_dir)
    args = ["apply", "-auto-approve"]
    if var_file is not None:
        args += ["-var-file", str(var_file)]
    _run_terraform(args, working_dir=working_dir, timeout=timeout)


def terraform_destroy(
    working_dir: Path,
    var_file: Optional[Path] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """Run `terraform destroy` in the specified directory.

    Args:
        working_dir: Path to the directory containing .tf files.
        var_file: Optional path to a .tfvars file.
        timeout: Subprocess timeout in seconds.
    """
    logger.info("Destroying Terraform-managed resources in %s", working_dir)
    args = ["destroy", "-auto-approve"]
    if var_file is not None:
        args += ["-var-file", str(var_file)]
    _run_terraform(args, working_dir=working_dir, timeout=timeout)


def terraform_output(working_dir: Path, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Retrieve Terraform outputs as a Python dictionary.

    Args:
        working_dir: Path to the directory containing .tf state.
        timeout: Subprocess timeout in seconds.

    Returns:
        Dictionary of output name -> value mappings.
    """
    logger.info("Retrieving Terraform outputs from %s", working_dir)
    result = _run_terraform(
        ["output", "-json"],
        working_dir=working_dir,
        timeout=timeout,
    )
    try:
        raw: dict = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise TerraformError(
            "Failed to parse Terraform output as JSON."
        ) from exc

    # Flatten {name: {value: ..., type: ...}} -> {name: value}
    return {key: meta.get("value") for key, meta in raw.items()}
