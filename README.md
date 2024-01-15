# entra-shelf

A Python CLI tool that automates Microsoft 365 and Entra ID lifecycle management through Terraform-backed Docker containers on Linux/Windows.

## Features

- **Auto-generates Terraform HCL** for Entra ID user/group creation and applies configs against Azure tenants
- **Per-user Docker containers** pre-configured with M365 CLI credentials and role-scoped access tokens
- **SQLite lifecycle registry** tracks state and triggers offboarding cleanup on schedule or manual trigger

## Requirements

- Python 3.10+
- Terraform >= 1.5
- Docker Engine
- Azure tenant with app registration (client credentials)

## Installation

```bash
git clone https://github.com/your-org/entra-shelf.git
cd entra-shelf
pip install -e .
```

Or install dependencies directly:

```bash
pip install -r requirements.txt
```

## Configuration

Copy and edit the environment config:

```bash
cp .env.example .env
# Set AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, AZURE_SUBSCRIPTION_ID
```

## Usage

```bash
# Onboard a new user (generates Terraform, provisions Entra ID account, spins up Docker workspace)
entra-shelf onboard --upn jane.doe@contoso.com --display-name "Jane Doe" --license E3

# Offboard a user (revokes licenses, disables account, destroys Terraform resources)
entra-shelf offboard --upn jane.doe@contoso.com

# List all tracked users and their lifecycle state
entra-shelf list

# Run scheduled offboarding cleanup for expired accounts
entra-shelf cleanup --dry-run

# Show details for a specific user
entra-shelf status --upn jane.doe@contoso.com
```
