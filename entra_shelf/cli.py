"""entra-shelf: M365/Entra ID lifecycle management CLI."""

import argparse
import logging
import sys
from datetime import datetime, timedelta

from entra_shelf.db import LifecycleDB
from entra_shelf.terraform import TerraformManager
from entra_shelf.docker_manager import DockerManager
from entra_shelf.entra import EntraClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


def cmd_onboard(args: argparse.Namespace) -> int:
    """Provision a new user: Terraform + Entra ID + Docker workspace."""
    db = LifecycleDB()
    tf = TerraformManager()
    docker = DockerManager()
    entra = EntraClient()

    upn = args.upn
    display_name = args.display_name
    license_sku = args.license

    if db.get_user(upn):
        log.error("User %s already exists in registry.", upn)
        return 1

    log.info("Generating Terraform config for %s ...", upn)
    tf_dir = tf.generate_user_config(upn=upn, display_name=display_name)

    log.info("Applying Terraform (this may take a moment) ...")
    tf.apply(tf_dir)

    log.info("Assigning license %s to %s ...", license_sku, upn)
    user_id = entra.get_user_id(upn)
    entra.assign_license(user_id, license_sku)

    log.info("Spinning up Docker workspace for %s ...", upn)
    container_id = docker.create_user_workspace(
        upn=upn,
        base_image=args.image,
    )

    expires_at = None
    if args.expires_days:
        expires_at = datetime.utcnow() + timedelta(days=args.expires_days)

    db.add_user(
        upn=upn,
        display_name=display_name,
        license_sku=license_sku,
        container_id=container_id,
        tf_dir=str(tf_dir),
        expires_at=expires_at,
    )

    log.info("Onboarding complete for %s (container: %s)", upn, container_id[:12])
    return 0


def cmd_offboard(args: argparse.Namespace) -> int:
    """Revoke licenses, disable account, destroy Terraform resources."""
    db = LifecycleDB()
    tf = TerraformManager()
    docker = DockerManager()
    entra = EntraClient()

    upn = args.upn
    record = db.get_user(upn)
    if not record:
        log.error("User %s not found in registry.", upn)
        return 1

    log.info("Revoking license for %s ...", upn)
    user_id = entra.get_user_id(upn)
    entra.revoke_license(user_id, record["license_sku"])

    log.info("Disabling Entra ID account for %s ...", upn)
    entra.disable_account(user_id)

    log.info("Stopping and removing Docker workspace ...", )
    docker.remove_workspace(record["container_id"])

    log.info("Destroying Terraform resources ...")
    tf.destroy(record["tf_dir"])

    db.set_state(upn, "offboarded")
    log.info("Offboarding complete for %s.", upn)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """List all users and their lifecycle state."""
    db = LifecycleDB()
    users = db.list_users()
    if not users:
        print("No users tracked.")
        return 0

    fmt = "{:<40} {:<15} {:<12} {}"
    print(fmt.format("UPN", "LICENSE", "STATE", "EXPIRES"))
    print("-" * 80)
    for u in users:
        expires = u["expires_at"] or "never"
        print(fmt.format(u["upn"], u["license_sku"], u["state"], expires))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Show details for a specific user."""
    db = LifecycleDB()
    record = db.get_user(args.upn)
    if not record:
        log.error("User %s not found.", args.upn)
        return 1
    for key, val in record.items():
        print(f"  {key:<20}: {val}")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    """Offboard all users whose expiry has passed."""
    db = LifecycleDB()
    expired = db.get_expired_users()
    if not expired:
        log.info("No expired users found.")
        return 0

    for user in expired:
        upn = user["upn"]
        if args.dry_run:
            log.info("[dry-run] Would offboard %s (expired: %s)", upn, user["expires_at"])
        else:
            log.info("Offboarding expired user %s ...", upn)
            ns = argparse.Namespace(upn=upn)
            cmd_offboard(ns)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="entra-shelf",
        description="Automate M365/Entra ID user lifecycle management.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # onboard
    p_on = sub.add_parser("onboard", help="Provision a new user")
    p_on.add_argument("--upn", required=True, help="User principal name (email)")
    p_on.add_argument("--display-name", required=True, help="Full display name")
    p_on.add_argument("--license", default="E3", help="M365 license SKU (default: E3)")
    p_on.add_argument("--image", default="ubuntu:22.04", help="Docker base image")
    p_on.add_argument("--expires-days", type=int, default=None,
                      help="Auto-offboard after N days")

    # offboard
    p_off = sub.add_parser("offboard", help="Offboard and clean up a user")
    p_off.add_argument("--upn", required=True)

    # list
    sub.add_parser("list", help="List all tracked users")

    # status
    p_st = sub.add_parser("status", help="Show lifecycle details for a user")
    p_st.add_argument("--upn", required=True)

    # cleanup
    p_cl = sub.add_parser("cleanup", help="Offboard all expired users")
    p_cl.add_argument("--dry-run", action="store_true",
                      help="Preview without making changes")

    return parser


COMMAND_MAP = {
    "onboard": cmd_onboard,
    "offboard": cmd_offboard,
    "list": cmd_list,
    "status": cmd_status,
    "cleanup": cmd_cleanup,
}


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    handler = COMMAND_MAP[args.command]
    sys.exit(handler(args))


if __name__ == "__main__":
    main()
