---
title: Configuration and Recovery Settings
category: site_administration
keywords:
  - configuration
  - recovery settings
  - lagniappe_settings.yaml
  - secret manager
  - secrets
  - download settings file
  - secrets backend
  - local_yaml
related:
  - site_settings
  - site_maintenance
  - site_installation_access
  - account_security
  - backups_archives
---
Configuration gives the primary Owner a redacted on-screen preview and full recovery download (`Download Settings File`) of installation settings before upgrades, recovery, or machine moves.

General Help and Search never contain live credentials. Open **Admin → Site Settings → Maintenance → Configuration** as the **Owner** to inspect redacted settings or download `lagniappe_settings.yaml` (any Administrator can still view redacted settings at `/reference/environment-variables`, while the **Configuration** modal and `/reference/download-settings` are strictly Owner-only). Note that `lagniappe_settings.yaml` backs up **site configuration only** — no workspace records or uploaded files. See [Installation](/manual/installation#settings), [Installation Recovery](/manual/installation#recovery), and [Data & Backups](/manual/data#backups).

## Secret Manager vs. `local_yaml` installations

- **`secret_manager` backend (recommended)**: When `SECRETS_BACKEND` is `secret_manager`, runtime credentials and API keys (`SECRET_KEY`, `GIBBERISH`, `AGENT_ACCESS_CODE`, `REDIS_PASSWORD`, `SENTRY_DSN`, `AUTH_EMAIL_CONFIG.password`, and `AI_EMAIL_CONFIG.resend` keys) live in Google Cloud Secret Manager (`SECRETS_SECRET_NAME`, defaulting to `lagniappe-runtime-secrets`, version alias `current`) rather than inside the downloaded file. The downloaded YAML is still sufficient to recover a checkout inside the **same** Google Cloud project because setup reads runtime secrets directly from Secret Manager.
- **Exporting raw secrets across projects**: To view, rotate, or export raw secret values when moving to a *different* Google Cloud project or account, open **Google Cloud Console → Security → Secret Manager** for the `current` version of `SECRETS_SECRET_NAME`, or run `gcloud secrets versions access current --secret=lagniappe-runtime-secrets --project=YOUR_PROJECT_ID` (substituting your `SECRETS_SECRET_NAME` and `GOOGLE_CLOUD_PROJECT`).
- **`local_yaml` installations**: **Download Settings File** (`lagniappe_settings.yaml`) includes plaintext credentials and keys needed by setup — store it privately, never commit it, and never attach it to ordinary help requests or screenshots (a redacted preview cannot replace a full recovery file). Migrate a `local_yaml` install to Secret Manager anytime via `./setup.sh secrets migrate` (Windows: `.\setup.cmd secrets migrate`).

## How recovery downloads are assembled

- **Live merge and fail-closed `503`**: **Download Settings File** dynamically merges live Datastore **Deployment**, **AI**, and **Public Pages** settings (plus `REDIS_CA_PEM` when Redis TLS is enabled) into a canonical recovery snapshot (excluding transient fields such as `BUILD_ID` and `FIREBASE_CONFIG`). If any live dependency or certificate cannot be read or validated, the download fails closed with HTTP `503` rather than producing an incomplete file.
- **Cloud identities still required**: Recovering a live server also requires matching cloud and provider accounts — holding `lagniappe_settings.yaml` alone does not grant Google Cloud IAM roles or transfer billing, DNS, auth email, or external accounts.
