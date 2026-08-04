"""
cli.py - Command-line interface for entra-shelf.

Provides commands for provisioning, offboarding, and inspecting
Entra ID / M365 user lifecycle resources.
"""

import logging
import sys
import click

from entra_shelf.container import ContainerConfig, provision_container, destroy_container, get_container_status
from entra_shelf.registry import Registry
from entra_shelf.terraform import TerraformManager

logger = logging.getLogger(__name__)

@click.group()
@click.option("--debug/--no-debug", default=False, help="Enable debug logging.")
def main(debug: bool) -> None:
    """entra-shelf: M365 and Entra ID lifecycle management CLI."""
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

@main.command()
@click.option("--username", required=True, help="User principal name")
@click.option("--display-name", required=True, help="User display name")
@click.option("--role", default="Developer", help="Entra ID role")
def provision(username: str, display_name: str, role: str) -> None:
    """Provision a new Entra ID user environment."""
    click.echo(f"Provisioning {username} ({display_name}) with role {role}...")
    reg = Registry()
    user_id = reg.add_user(username, display_name, role)
    click.echo(f"User registered with ID {user_id}.")

if __name__ == "__main__":
    main()
