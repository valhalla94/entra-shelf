"""Terraform HCL generation and subprocess orchestration for Entra ID resources."""

import os
import subprocess
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class EntraUserConfig:
    """Configuration for an Entra ID user resource."""

    display_name: str
    user_principal_name: str
    mail_nickname: str
    department: Optional[str] = None
    job_title: Optional[str] = None
    usage_location: str = "US"
    licenses: list[str] = field(default_factory=list)


@dataclass
class EntraGroupConfig:
    """Configuration for an Entra ID group resource."""

    display_name: str
    mail_nickname: str
    description: Optional[str] = None
    member_upns: list[str] = field(default_factory=list)


class HCLBuilder:
    """Builds Terraform HCL content for Entra ID resources."""

    AZUREAD_PROVIDER_BLOCK = (
        'terraform {\n'
        '  required_providers {\n'
        '    azuread = {\n'
        '      source  = "hashicorp/azuread"\n'
        '      version = "~> 2.47"\n'
        '    }\n'
        '  }\n'
        '}\n\n'
        'provider "azuread" {}\n'
    )

    def build_user_resource(self, config: EntraUserConfig) -> str:
        """Generate an azuread_user HCL resource block."""
        resource_name = self._sanitize_resource_name(config.mail_nickname)
        lines = [
            f'resource "azuread_user" "{resource_name}" {{',
            f'  display_name          = "{config.display_name}"',
            f'  user_principal_name   = "{config.user_principal_name}"',
            f'  mail_nickname         = "{config.mail_nickname}"',
            f'  usage_location        = "{config.usage_location}"',
            f'  force_password_change = true',
            f'  password              = "{self._generate_temp_password(config.mail_nickname)}"',
        ]
        if config.department:
            lines.append(f'  department = "{config.department}"')
        if config.job_title:
            lines.append(f'  job_title  = "{config.job_title}"')
        lines.append('}')
        return '\n'.join(lines)

    def build_group_resource(self, config: EntraGroupConfig) -> str:
        """Generate an azuread_group HCL resource block."""
        resource_name = self._sanitize_resource_name(config.mail_nickname)
        lines = [
            f'resource "azuread_group" "{resource_name}" {{',
            f'  display_name     = "{config.display_name}"',
            f'  mail_nickname    = "{config.mail_nickname}"',
            f'  security_enabled = true',
        ]
        if config.description:
            lines.append(f'  description = "{config.description}"')
        if config.member_upns:
            member_ids = ', '.join(
                f'azuread_user.{self._sanitize_resource_name(upn.split("@")[0])}.id'
                for upn in config.member_upns
            )
            lines.append(f'  members = [{member_ids}]')
        lines.append('}')
        return '\n'.join(lines)

    def build_full_config(
        self,
        users: list[EntraUserConfig],
        groups: list[EntraGroupConfig],
    ) -> str:
        """Assemble a complete Terraform configuration from users and groups."""
        sections = [self.AZUREAD_PROVIDER_BLOCK]
        for user in users:
            sections.append(self.build_user_resource(user))
        for group in groups:
            sections.append(self.build_group_resource(group))
        return '\n\n'.join(sections) + '\n'

    @staticmethod
    def _sanitize_resource_name(name: str) -> str:
        """Convert an arbitrary string into a valid Terraform resource identifier."""
        return name.replace('-', '_').replace('.', '_').replace('@', '_').lower()

    @staticmethod
    def _generate_temp_password(seed: str) -> str:
        """Produce a deterministic temporary password from a seed string.

        WARNING: This is intentionally weak and should be rotated immediately
        after first login. Do not use in production without rotation enforcement.
        """
        import hashlib
        digest = hashlib.sha256(seed.encode()).hexdigest()[:8]
        return f'Tmp!{digest}'


class TerraformRunner:
    """Executes Terraform CLI commands against a working directory."""

    def __init__(self, working_dir: Path, timeout: int = 300) -> None:
        self.working_dir = Path(working_dir)
        self.timeout = timeout
        self._hcl_builder = HCLBuilder()

    def write_config(
        self,
        users: list[EntraUserConfig],
        groups: list[EntraGroupConfig],
        filename: str = "main.tf",
    ) -> Path:
        """Write generated HCL to the working directory and return the file path."""
        self.working_dir.mkdir(parents=True, exist_ok=True)
        hcl_content = self._hcl_builder.build_full_config(users, groups)
        target = self.working_dir / filename
        target.write_text(hcl_content, encoding="utf-8")
        logger.debug("Wrote Terraform config to %s (%d bytes)", target, len(hcl_content))
        return target

    def init(self) -> subprocess.CompletedProcess:
        """Run `terraform init` in the working directory."""
        return self._run(["terraform", "init", "-no-color"])

    def plan(self, out_file: str = "tfplan") -> subprocess.CompletedProcess:
        """Run `terraform plan` and save the plan to *out_file*."""
        return self._run(["terraform", "plan", "-no-color", f"-out={out_file}"])

    def apply(self, plan_file: str = "tfplan") -> subprocess.CompletedProcess:
        """Run `terraform apply` using a previously generated plan file."""
        return self._run(["terraform", "apply", "-no-color", "-auto-approve", plan_file])

    def destroy(self) -> subprocess.CompletedProcess:
        """Run `terraform destroy` with auto-approval."""
        return self._run(["terraform", "destroy", "-no-color", "-auto-approve"])

    def _run(self, cmd: list[str]) -> subprocess.CompletedProcess:
        """Execute a subprocess command, streaming output to the logger."""
        logger.info("Running: %s", ' '.join(cmd))
        result = subprocess.run(
            cmd,
            cwd=self.working_dir,
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )
        if result.stdout:
            logger.debug("stdout:\n%s", result.stdout.strip())
        if result.returncode != 0:
            logger.error("Command failed (rc=%d):\n%s", result.returncode, result.stderr.strip())
            result.check_returncode()
        return result
