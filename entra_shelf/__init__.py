"""entra-shelf: Microsoft 365 and Entra ID lifecycle management tool."""

__version__ = "0.1.0"
__author__ = "valhalla94"
__description__ = "Automates M365/Entra ID lifecycle management via Terraform-backed Docker containers"

from entra_shelf import cli, terraform, container, registry

__all__ = [
    "cli",
    "terraform",
    "container",
    "registry",
]
