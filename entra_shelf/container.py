"""
container.py - Docker container provisioning and lifecycle management
for per-user M365/Entra ID environments.
"""

import logging
import platform
import subprocess
import shutil
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_LINUX_IMAGE = "mcr.microsoft.com/azure-cli:latest"
DEFAULT_WINDOWS_IMAGE = "mcr.microsoft.com/windows/servercore:ltsc2022"


@dataclass
class ContainerConfig:
    """Configuration for a per-user Docker container."""

    user_id: str
    tenant_id: str
    client_id: str
    client_secret: str
    access_token: str
    roles: list = field(default_factory=list)
    image: Optional[str] = None
    platform: str = "linux"
    container_name: Optional[str] = None

    def __post_init__(self):
        if self.container_name is None:
            self.container_name = f"entra-shelf-{self.user_id}"
        if self.image is None:
            self.image = (
                DEFAULT_WINDOWS_IMAGE
                if self.platform == "windows"
                else DEFAULT_LINUX_IMAGE
            )


@dataclass
class ContainerResult:
    """Result of a container operation."""

    success: bool
    container_id: Optional[str] = None
    container_name: Optional[str] = None
    error: Optional[str] = None


def _check_docker_available() -> bool:
    """Check whether the Docker CLI is available on the host system."""
    return shutil.which("docker") is not None


def _run_docker_command(args: list, capture: bool = True) -> subprocess.CompletedProcess:
    """Run a Docker CLI command and return the completed process."""
    cmd = ["docker"] + args
    logger.debug("Running docker command: %s", " ".join(cmd))
    return subprocess.run(
        cmd,
        capture_output=capture,
        text=True,
        check=False,
    )


def _build_env_flags(config: ContainerConfig) -> list:
    """Build -e flags for environment variable injection."""
    env_vars = {
        "ENTRA_TENANT_ID": config.tenant_id,
        "ENTRA_CLIENT_ID": config.client_id,
        "ENTRA_CLIENT_SECRET": config.client_secret,
        "ENTRA_ACCESS_TOKEN": config.access_token,
        "ENTRA_USER_ID": config.user_id,
        "ENTRA_ROLES": ",".join(config.roles),
    }
    flags = []
    for key, value in env_vars.items():
        flags.extend(["-e", f"{key}={value}"])
    return flags


def provision_container(config: ContainerConfig) -> ContainerResult:
    """
    Provision a Docker container for a given user.

    Pulls the target image if not present, then starts a named detached
    container with injected M365 credentials and role assignments.

    Args:
        config: ContainerConfig instance with user and credential details.

    Returns:
        ContainerResult indicating success or failure.
    """
    if not _check_docker_available():
        return ContainerResult(
            success=False,
            error="Docker CLI not found. Ensure Docker is installed and on PATH.",
        )

    logger.info(
        "Provisioning container '%s' for user '%s'",
        config.container_name,
        config.user_id,
    )

    # Pull image
    pull_result = _run_docker_command(["pull", config.image])
    if pull_result.returncode != 0:
        logger.error("Failed to pull image '%s': %s", config.image, pull_result.stderr)
        return ContainerResult(
            success=False,
            error=f"Image pull failed: {pull_result.stderr.strip()}",
        )

    # Build run command
    run_args = [
        "run",
        "-d",
        "--name", config.container_name,
        "--restart", "unless-stopped",
    ] + _build_env_flags(config) + [config.image]

    run_result = _run_docker_command(run_args)
    if run_result.returncode != 0:
        logger.error(
            "Failed to start container '%s': %s",
            config.container_name,
            run_result.stderr,
        )
        return ContainerResult(
            success=False,
            container_name=config.container_name,
            error=f"Container start failed: {run_result.stderr.strip()}",
        )

    container_id = run_result.stdout.strip()
    logger.info(
        "Container '%s' started with ID '%s'", config.container_name, container_id[:12]
    )
    return ContainerResult(
        success=True,
        container_id=container_id,
        container_name=config.container_name,
    )


def destroy_container(container_name: str, force: bool = True) -> ContainerResult:
    """
    Stop and remove a Docker container by name.

    Args:
        container_name: The name of the container to destroy.
        force: If True, forcefully remove the container even if running.

    Returns:
        ContainerResult indicating success or failure.
    """
    if not _check_docker_available():
        return ContainerResult(
            success=False,
            error="Docker CLI not found. Ensure Docker is installed and on PATH.",
        )

    logger.info("Destroying container '%s'", container_name)

    rm_args = ["rm", container_name]
    if force:
        rm_args = ["rm", "-f", container_name]

    result = _run_docker_command(rm_args)
    if result.returncode != 0:
        logger.error(
            "Failed to remove container '%s': %s", container_name, result.stderr
        )
        return ContainerResult(
            success=False,
            container_name=container_name,
            error=f"Container removal failed: {result.stderr.strip()}",
        )

    logger.info("Container '%s' successfully removed.", container_name)
    return ContainerResult(success=True, container_name=container_name)


def get_container_status(container_name: str) -> Optional[str]:
    """
    Return the current status of a Docker container.

    Args:
        container_name: The name of the container to inspect.

    Returns:
        Status string (e.g. 'running', 'exited') or None if not found.
    """
    result = _run_docker_command(
        ["inspect", "--format", "{{.State.Status}}", container_name]
    )
    if result.returncode != 0:
        logger.debug("Container '%s' not found or inspect failed.", container_name)
        return None
    return result.stdout.strip()


def detect_host_platform() -> str:
    """
    Detect the host operating system to select an appropriate base image.

    Returns:
        'windows' if running on Windows, otherwise 'linux'.
    """
    system = platform.system().lower()
    return "windows" if system == "windows" else "linux"
