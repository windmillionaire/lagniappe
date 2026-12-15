---
title: Deployment
category: site_administration
keywords:
  - deployment
  - deployment settings
  - app engine
  - scaling
  - automatic scaling
  - instance class
  - workers
  - min instances
  - max instances
  - setup.sh update
  - setup.cmd
related:
  - site_settings
  - site_maintenance
  - offline
  - site_service_providers
  - backups_archives
---
Choose your App Engine instance class and automatic scaling bounds under **Admin → Site Settings → Deployment**.

Click **Save Deployment Settings**, then run `./setup.sh update` (Windows: `.\setup.cmd update`) from your installation checkout and accept deployment when prompted to apply the changes. See [Installation](/manual/installation) and [Personalization](/manual/personalization#site-changes).

## Scaling, instance classes, and workers

- **Automatic scaling only**: Lagniappe uses App Engine automatic scaling (basic and manual scaling are not offered; legacy saved configurations normalize automatically).
- **Instance classes**:
  - **`F2` (default, 768 MiB memory)**: Runs **2** Gunicorn workers × 4 threads (**8** max concurrent requests).
  - **`F4` (1,536 MiB memory)**: Runs **4** Gunicorn workers × 4 threads (**16** max concurrent requests).
  - Request timeout (`600s`) and App Engine warmup requests are configured automatically; worker counts and idle timeouts are not manually overridden.
- **Min and Max instances**:
  - Defaults are **Min = `0`** and **Max = `1`** (UI accepts integers **Min `0–20`** and **Max `1–20`**, with `Min ≤ Max`).
  - Leaving **Min** at `0` allows App Engine to scale down to zero when idle to save cost (the next visitor may briefly wait for a cold start). Setting **Min ≥ `1`** keeps warm instances running at higher ongoing hosting cost.
- **Memory alerts**: Deploying also reconciles the managed **80% App Engine memory alert** (`614.4 MiB` for `F2`, `1,228.8 MiB` for `F4`).

Open **Service Providers → App Engine** for live runtime logs and instance metrics, or **Billing** for usage and spend (both require matching Google Cloud access).
