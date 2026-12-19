---
title: Backups and Archives
category: site_administration
keywords:
  - backup
  - backups
  - backup prepare
  - backup list
  - archive
  - archives
  - zip
  - unencrypted
  - restore
  - dry run
  - refresh cache
  - pitr
  - automatic backups
  - manual backups
  - portable archive
  - setup.sh
  - setup.cmd
  - validate
related:
  - site_settings
  - site_configuration
  - import_data
  - site_deployment
  - site_maintenance
---
Check Google Cloud data protection status, prepare and create manual backups, generate and validate portable archives, and restore data from the CLI.

Open **Navigation menu → Admin → Backups & Archives** to view backup status and copy exact CLI commands for your installation. **Backups & Archives** is a status view and command reference — creating backups, building archives, and restoring data run via `./setup.sh` (Windows PowerShell/CMD: `.\setup.cmd`; every command also supports `--agent` with an AI assistant) from your installation checkout, not in-browser buttons. See [Data & Backups](/manual/data#backups) and [Portable Archives](/manual/data#archives).

## Data protection and automatic backups

- **Point-in-Time Recovery (PITR)**: Reports Google Cloud PITR status (**7-day** recovery window on `(default)`) and the **Earliest recoverable point**.
- **Automatic backups**: Managed and expired by Google Cloud on schedules configured by setup — **Daily** (**14-day** retention) and **Weekly (Sunday)** (**98-day** retention). Automatic backups protect the database; before restoring one together with its matching files, prepare it as a manual backup with `./setup.sh backup prepare BACKUP_ID` (shown in the panel).

## Manual backups and in-place restores

### Creating, listing, and deleting manual backups

| Command | Action |
| --- | --- |
| `./setup.sh backup create` | Captures one consistent database snapshot plus copies of every referenced Cloud Storage file version. |
| `./setup.sh backup list` | Lists available backups and their IDs. |
| `./setup.sh backup delete BACKUP_ID` | Permanently deletes a manual backup (requires typing **`DELETE`** to confirm). |

### Restoring (`--dry-run` first)

- **Preflight then restore**: Run `./setup.sh restore BACKUP_ID --dry-run` first to verify preflight checks, then `./setup.sh restore BACKUP_ID` (requires typing **`RESTORE`** to confirm).
- **In-place merge semantics**: Restore merges the snapshot into `(default)` — it **overwrites** keys present in the snapshot and **restores** missing keys from the snapshot, while **preserving live-only keys** created after the backup (it is not a blank-slate wipe).
- **Maintenance downtime and mandatory cache refresh**: Restore places the site into **maintenance mode** (pausing Cloud Scheduler and Cloud Tasks, draining requests ~65s, creating a temporary safety clone, importing the database and exact file generations, clearing Redis, and restoring traffic). Immediately afterward, sign in as the **Owner** and run **Admin → Site Settings → Maintenance → Refresh Cache** to rebuild search and filter indexes.

## Portable archives (offline reading and exit)

- **Creating an archive**: Run `./setup.sh archive BACKUP_ID` (or `./setup.sh archive` without an ID to create a fresh manual backup first; accepts `--output PATH` and `--zip`, defaulting to `archives/BACKUP_ID` or `archives/BACKUP_ID.zip`).
- **What an archive contains**: An offline, zero-outbound-link HTML viewer (`site/index.html` + `site/search-index.js`), canonical JSON entity shards and HTML documents (`data/`), content-addressed saved files (`assets/sha256/`), SHA-256 `manifest.json`, and `README.md` (documenting intentionally omitted operational records such as analytics, notifications, site config, and document revision history).
- **Offline validation**: Validate any directory or `.zip` archive completely offline (without Google Cloud access) using `./setup.sh archive validate "ARCHIVE_PATH"`.
- **Not a restore source**: Portable archives are for offline inspection and data portability — they are **not** used by `./setup.sh restore` (keep [Configuration and Recovery Settings](/help/site_configuration) backed up separately as well). For importing spreadsheets or migrating from another app, see [Importing Data](/help/import_data).

> [!WARNING]
> **Portable archives are unencrypted** and contain private owner-visible workspace data — store them privately.
