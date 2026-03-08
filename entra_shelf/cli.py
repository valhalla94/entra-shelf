"""
cli.py - Command-line interface for entra-shelf.

Provides commands for provisioning, offboarding, and inspecting
Entra ID / M365 user lifecycle resources.
"""

import logging
import sys

import click

from entra_shelf.container import (
    ContainerConfig,
    detect_host_platform,
    destroy_container,
    get_container_status,
    provision_container,
)
from entra_shelf.registry import RegistryDB
from entra_shelf.terraform import (
    apply_terraform,
    destroy_terraform,
    generate_user_hcl,
    write_hcl_file,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@click.group()
@click.version_option(package_name="entra-shelf")
def cli():
    """entra-shelf: Entra ID / M365 lifecycle management via Terraform and Docker."""


@cli.command("provision")
@click.option("--user-id", required=True, help="Unique identifier for the user.")
@click.option("--display-name", required=True, help="Display name for the Entra ID user.")
@click.option("--upn", required=True, help="User principal name (email).")
@click.option("--tenant-id", required=True, envvar="ENTRA_TENANT_ID", help="Azure tenant ID.")
@click.option("--client-id", required=True, envvar="ENTRA_CLIENT_ID", help="Service principal client ID.")
@click.option("--client-secret", required=True, envvar="ENTRA_CLIENT_SECRET", help="Service principal client secret.")
@click.option("--access-token", default="", envvar="ENTRA_ACCESS_TOKEN", help="Pre-obtained access token.")
@click.option("--roles", default="", help="Comma-separated list of roles to assign.")
@click.option("--platform", "host_platform", default=None, type=click.Choice(["linux", "windows"]), help="Container base image platform.")
@click.option("--work-dir", default="./tf_workspace", help="Terraform working directory.")
@click.option("--db-path", default="entra_shelf.db", help="Path to the SQLite registry database.")
def provision(
    user_id,
    display_name,
    upn,
    tenant_id,
    client_id,
    client_secret,
    access_token,
    roles,
    host_platform,
    work_dir,
    db_path,
):
    """Provision an Entra ID user with Terraform and a scoped Docker container."""
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    resolved_platform = host_platform or detect_host_platform()

    # --- Terraform HCL generation and apply ---
    logger.info("Generating Terraform HCL for user '%s'.", user_id)
    hcl_content = generate_user_hcl(
        user_id=user_id,
        display_name=display_name,
        upn=upn,
        tenant_id=tenant_id,
        client_id=client_id,
        client_secret=client_secret,
    )
    hcl_path = write_hcl_file(work_dir=work_dir, user_id=user_id, content=hcl_content)
    logger.info("HCL written to '%s'.", hcl_path)

    tf_result = apply_terraform(work_dir=work_dir)
    if not tf_result.success:
        click.echo(f"[ERROR] Terraform apply failed: {tf_result.error}", err=True)
        sys.exit(1)
    click.echo(f"[OK] Terraform apply succeeded for user '{user_id}'.")

    # --- Container provisioning ---
    container_cfg = ContainerConfig(
        user_id=user_id,
        tenant_id=tenant_id,
        client_id=client_id,
        client_secret=client_secret,
        access_token=access_token,
        roles=role_list,
        platform=resolved_platform,
    )
    container_result = provision_container(container_cfg)
    if not container_result.success:
        click.echo(
            f"[ERROR] Container provisioning failed: {container_result.error}", err=True
        )
        sys.exit(1)
    click.echo(
        f"[OK] Container '{container_result.container_name}' started "
        f"(ID: {(container_result.container_id or '')[:12]})."
    )

    # --- Registry ---
    db = RegistryDB(db_path)
    db.upsert_user(
        user_id=user_id,
        upn=upn,
        display_name=display_name,
        tenant_id=tenant_id,
        container_name=container_result.container_name,
        state="active",
    )
    click.echo(f"[OK] User '{user_id}' registered in lifecycle registry.")


@cli.command("offboard")
@click.option("--user-id", required=True, help="User ID to offboard.")
@click.option("--work-dir", default="./tf_workspace", help="Terraform working directory.")
@click.option("--db-path", default="entra_shelf.db", help="Path to the SQLite registry database.")
def offboard(user_id, work_dir, db_path):
    """Offboard a user: destroy container, revoke Terraform resources, update registry."""
    db = RegistryDB(db_path)
    user = db.get_user(user_id)
    if user is None:
        click.echo(f"[ERROR] User '{user_id}' not found in registry.", err=True)
        sys.exit(1)

    container_name = user.get("container_name") or f"entra-shelf-{user_id}"

    # Destroy container
    container_result = destroy_container(container_name)
    if container_result.success:
        click.echo(f"[OK] Container '{container_name}' destroyed.")
    else:
        click.echo(
            f"[WARN] Container removal issue: {container_result.error}", err=True
        )

    # Destroy Terraform resources
    tf_result = destroy_terraform(work_dir=work_dir, user_id=user_id)
    if not tf_result.success:
        click.echo(f"[ERROR] Terraform destroy failed: {tf_result.error}", err=True)
        sys.exit(1)
    click.echo(f"[OK] Terraform resources destroyed for user '{user_id}'.")

    # Update registry
    db.upsert_user(
        user_id=user_id,
        upn=user.get("upn", ""),
        display_name=user.get("display_name", ""),
        tenant_id=user.get("tenant_id", ""),
        container_name=container_name,
        state="offboarded",
    )
    click.echo(f"[OK] User '{user_id}' marked as offboarded in registry.")


@cli.command("status")
@click.option("--user-id", required=True, help="User ID to inspect.")
@click.option("--db-path", default="entra_shelf.db", help="Path to the SQLite registry database.")
def status(user_id, db_path):
    """Show lifecycle status and container state for a user."""
    db = RegistryDB(db_path)
    user = db.get_user(user_id)
    if user is None:
        click.echo(f"[ERROR] User '{user_id}' not found in registry.", err=True)
        sys.exit(1)

    container_name = user.get("container_name") or f"entra-shelf-{user_id}"
    container_state = get_container_status(container_name) or "unknown"

    click.echo(f"User ID       : {user_id}")
    click.echo(f"UPN           : {user.get('upn', 'N/A')}")
    click.echo(f"Display Name  : {user.get('display_name', 'N/A')}")
    click.echo(f"Tenant ID     : {user.get('tenant_id', 'N/A')}")
    click.echo(f"Lifecycle State: {user.get('state', 'N/A')}")
    click.echo(f"Container     : {container_name} [{container_state}]")


if __name__ == "__main__":
    cli()
