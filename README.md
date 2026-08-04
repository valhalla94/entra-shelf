# entra-shelf

[![CI Quality Checks](https://github.com/valhalla94/entra-shelf/actions/workflows/ci.yml/badge.svg)](https://github.com/valhalla94/entra-shelf/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9+-3776AB.svg?logo=python)](https://www.python.org/)
[![Terraform](https://img.shields.io/badge/Terraform->=1.0-623CE4.svg?logo=terraform)](https://www.terraform.io/)
[![Docker](https://img.shields.io/badge/Docker-20.10+-2496ED.svg?logo=docker)](https://www.docker.com/)



A Python tool that automates Microsoft 365 and Entra ID lifecycle management through Terraform-backed Docker containers on Linux/Windows.

## Overview

`entra-shelf` streamlines the provisioning and offboarding of M365 users by combining:

- **Terraform HCL generation** — auto-creates Entra ID users and groups via the AzureAD/AzureRM provider
- **Docker container provisioning** — spins up per-user containers pre-configured with M365 CLI credentials and role-scoped access tokens
- **SQLite lifecycle registry** — tracks every user's state and triggers offboarding cleanup on a schedule or manual trigger

---

## Architecture

```
entra-shelf/
├── entra_shelf/
│   ├── __init__.py        # Package version and exports
│   ├── cli.py             # Click-based CLI entry point
│   ├── terraform.py       # HCL generation + subprocess orchestration
│   ├── registry.py        # SQLite lifecycle state tracker
│   └── docker_manager.py  # Docker container provisioning (Linux/Windows)
├── terraform/             # Generated .tf files (gitignored)
├── requirements.txt
└── README.md
```

### Data Flow

```
CLI Command
    │
    ▼
registry.py  ──── records state ────►  SQLite DB (shelf.db)
    │
    ▼
terraform.py ──── generates HCL ────►  terraform/<user>/main.tf
    │               applies via
    │               subprocess
    ▼
Azure Tenant  (Entra ID user + group created)
    │
    ▼
docker_manager.py ── provisions ────►  Docker container
                      container         (M365 CLI + tokens)
```

---

## Prerequisites

- Python 3.9+
- [Terraform](https://developer.hashicorp.com/terraform/downloads) >= 1.3
- [Docker](https://docs.docker.com/get-docker/) (Linux or Windows containers)
- Azure credentials with sufficient permissions:
  - `User.ReadWrite.All`
  - `Group.ReadWrite.All`
  - `Directory.ReadWrite.All`

### Environment Variables

| Variable | Description |
|---|---|
| `ARM_CLIENT_ID` | Azure service principal client ID |
| `ARM_CLIENT_SECRET` | Azure service principal secret |
| `ARM_TENANT_ID` | Azure AD tenant ID |
| `ARM_SUBSCRIPTION_ID` | Azure subscription ID |
| `ENTRA_SHELF_DB` | Path to SQLite DB (default: `./shelf.db`) |
| `ENTRA_SHELF_TF_DIR` | Directory for generated Terraform files (default: `./terraform`) |

---

## Installation

```bash
# Clone the repository
git clone https://github.com/your-org/entra-shelf.git
cd entra-shelf

# Install dependencies
pip install -r requirements.txt

# Install in editable mode
pip install -e .
```

---

## Usage

### Provision a new user

Creates an Entra ID user, assigns them to a group, and spins up a Docker container.

```bash
entra-shelf provision \
  --display-name "Jane Doe" \
  --upn "jane.doe@contoso.onmicrosoft.com" \
  --group "Engineering" \
  --role "Contributor" \
  --platform linux
```

**Options:**

| Flag | Description | Default |
|---|---|---|
| `--display-name` | Full display name | required |
| `--upn` | User Principal Name (email) | required |
| `--group` | Entra ID group to assign | required |
| `--role` | Azure RBAC role for the container token | `Reader` |
| `--platform` | Container OS: `linux` or `windows` | `linux` |
| `--dry-run` | Generate HCL without applying | `False` |

### List all managed users

```bash
entra-shelf list
```

Example output:

```
ID    UPN                              Status      Created              Container
----  -------------------------------  ----------  -------------------  ---------------
1     jane.doe@contoso.onmicrosoft.com active      2024-01-15 09:32:11  entra-jane-doe
2     john.smith@contoso.onmicrosoft.com offboarded 2024-01-10 14:20:05  (destroyed)
```

### Offboard a user

Revokes licenses, disables the Entra ID account, destroys the Docker container, and runs `terraform destroy`.

```bash
# Offboard by UPN
entra-shelf offboard --upn jane.doe@contoso.onmicrosoft.com

# Offboard by internal registry ID
entra-shelf offboard --id 1

# Force offboard without confirmation prompt
entra-shelf offboard --upn jane.doe@contoso.onmicrosoft.com --force
```

### Trigger scheduled offboarding

Scans the registry for users whose offboarding date has passed and processes them automatically.

```bash
entra-shelf sweep
```

This is designed to be run as a cron job or scheduled task:

```bash
# Run every day at midnight
0 0 * * * /usr/local/bin/entra-shelf sweep >> /var/log/entra-shelf-sweep.log 2>&1
```

### Show user details

```bash
entra-shelf show --upn jane.doe@contoso.onmicrosoft.com
```

Example output:

```
User: Jane Doe
UPN:          jane.doe@contoso.onmicrosoft.com
Object ID:    xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
Status:       active
Group:        Engineering
Role:         Contributor
Platform:     linux
Container:    entra-jane-doe
TF Workspace: ./terraform/jane-doe-contoso-onmicrosoft-com/
Created:      2024-01-15 09:32:11
Offboard At:  2024-07-15 00:00:00
```

---

## Terraform Integration

`entra-shelf` generates a self-contained Terraform workspace per user under `ENTRA_SHELF_TF_DIR`.

### Generated file structure

```
terraform/
└── jane-doe-contoso-onmicrosoft-com/
    ├── main.tf          # User + group + role assignment resources
    ├── variables.tf     # Input variables
    ├── outputs.tf       # Object IDs exported back to registry
    └── terraform.tfvars # Auto-populated values
```

### Example generated `main.tf`

```hcl
terraform {
  required_providers {
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 2.47"
    }
  }
}

provider "azuread" {}

resource "azuread_user" "user" {
  display_name        = "Jane Doe"
  user_principal_name = "jane.doe@contoso.onmicrosoft.com"
  password            = var.initial_password
  force_password_change = true
}

resource "azuread_group_member" "membership" {
  group_object_id  = data.azuread_group.target.object_id
  member_object_id = azuread_user.user.object_id
}
```

---

## Docker Container Details

Each provisioned user receives a dedicated Docker container:

| Property | Linux | Windows |
|---|---|---|
| Base image | `mcr.microsoft.com/azure-cli:latest` | `mcr.microsoft.com/windows/servercore:ltsc2022` |
| M365 CLI | Pre-installed | Pre-installed |
| Credentials | Mounted as env vars | Mounted as env vars |
| Network | Bridge (default) | NAT |
| Naming | `entra-{sanitized-upn}` | `entra-{sanitized-upn}` |

Containers are started with scoped access tokens using the role specified at provision time.

---

## Registry Schema

The SQLite database (`shelf.db`) tracks all managed identities:

```sql
CREATE TABLE users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    upn            TEXT UNIQUE NOT NULL,
    display_name   TEXT NOT NULL,
    object_id      TEXT,
    group_name     TEXT,
    role           TEXT,
    platform       TEXT DEFAULT 'linux',
    container_name TEXT,
    tf_workspace   TEXT,
    status         TEXT DEFAULT 'pending',
    created_at     DATETIME DEFAULT CURRENT_TIMESTAMP,
    offboard_at    DATETIME,
    offboarded_at  DATETIME
);
```

**Status values:**

| Status | Description |
|---|---|
| `pending` | Terraform apply in progress |
| `active` | Fully provisioned and running |
| `offboarding` | Offboard process initiated |
| `offboarded` | Fully cleaned up |
| `error` | Provisioning or offboarding failed |

---

## Development

```bash
# Run tests
pytest tests/ -v

# Lint
flake8 entra_shelf/

# Format
black entra_shelf/
```

---

## License

MIT License. See [LICENSE](LICENSE) for details.