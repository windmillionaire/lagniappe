---
title: Installation Access and Handoff
category: site_administration
keywords:
  - installation access
  - handoff
  - setup.sh handoff
  - setup.cmd
  - deployer
  - installer
  - google cloud iam
  - ownership transfer
related:
  - site_settings
  - site_administrators
  - site_configuration
  - site_service_providers
---
Installation Access separates Lagniappe's in-app Owner and Administrator roles from Google Cloud IAM and outside service accounts on delegated installations.

This section appears under **Admin → Site Settings → Installation Access** **only for the Owner on delegated installations** (where `INSTALLER_EMAIL` is set and differs from `ADMIN_EMAIL`; owner-managed sites never see this section). When a delegated installer helped spin up the site, completing a formal handoff ensures your permanent deployer holds control and automatic installer bootstrap is closed. See [Installation](/manual/installation#delegated) and [Security](/manual/security#owner).

## What the panel displays

- **Handoff status banner**: Shows **Delegated handoff pending** (warns **not** to remove the installer's Google Cloud IAM access before running handoff, or transfer and deployment will fail) or **Application handoff configured** (confirms deployed settings identify the permanent deployer and block future installer auto-bootstrap, though it cannot prove every outside cloud IAM binding or copied settings backup was removed).
- **Identity and dependency cards**: Lists **Project**, **Permanent Owner**, **Historical Installer**, **Current Deployer**, **Bootstrap Administrator** (`None` once closed), and **Runtime Service Account**, plus **What setup handoff manages** vs. **What it cannot prove or remove**, a **Review project IAM** shortcut, and an **Authentication email dependency** card.
- **Installer mailbox warning (`Keep the installer mailbox active`)**: If the installer's address is still configured as the authentication email sender or SMTP login, a red warning appears — run `./setup.sh email` (Windows: `.\setup.cmd email`) and deploy a replacement sender before suspending or deleting the installer's mailbox.

## Completing a clean handoff

- **Prerequisite**: The Permanent Owner must **already hold `roles/owner`** on the Google Cloud project.
- **Step 1 (Owner, in-app)**: Sign in and remove the installer's temporary Administrator role under **Admin → Site Settings → Administrators**.
- **Step 2 (Installer or Permanent Owner, CLI)**: Run `./setup.sh handoff` (Windows: `.\setup.cmd handoff`) from the installation checkout (or recover a checkout using your private recovery YAML first). Setup transfers managed bucket, runtime service-account, and MCP roles, deploys with the Owner as deployer and clears `BOOTSTRAP_ADMIN_EMAIL`, and removes the installer's direct project IAM bindings last, since the web app itself never administers Google Cloud IAM.
- **Transfer external dependencies first**: Move authentication email (`./setup.sh email`), billing, DNS, Redis, Resend, and any copied exports or `lagniappe_settings.yaml` backups before suspending an installer account.
