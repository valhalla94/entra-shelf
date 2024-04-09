"""entra-shelf: Microsoft 365 and Entra ID lifecycle management tool."""

__version__ = "0.1.0"
__author__ = "entra-shelf contributors"
__description__ = "Automates M365/Entra ID lifecycle management via Terraform-backed Docker containers"

from entra_shelf import cli, terraform, docker, registry, offboarding

__all__ = [
    "cli",
    "terraform",
    "docker",
    "registry",
    "offboarding",
]
