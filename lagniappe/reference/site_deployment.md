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

Lagniappe uses App Engine automatic scaling only (basic and manual scaling are not offered; legacy saved configurations normalize automatically). Request timeout (`600s`) and App Engine warmup requests are configured automatically; worker counts and idle timeouts are not manually overridden.

### Instance classes

| Class | Memory | Workers & concurrency | 80% memory alert |
| --- | --- | --- | --- |
| **`F2`** *(default)* | 768 MiB | **2** Gunicorn workers × 4 threads (**8** max concurrent requests) | `614.4 MiB` |
| **`F4`** | 1,536 MiB | **4** Gunicorn workers × 4 threads (**16** max concurrent requests) | `1,228.8 MiB` |

Deploying also reconciles the managed **80% App Engine memory alert** automatically.

### Min and Max instances

- Defaults are **Min = `0`** and **Max = `1`** (UI accepts integers **Min `0–20`** and **Max `1–20`**, with `Min ≤ Max`).
- Leaving **Min** at `0` allows App Engine to scale down to zero when idle to save cost (the next visitor may briefly wait for a cold start). Setting **Min ≥ `1`** keeps warm instances running at higher ongoing hosting cost.

Open **Service Providers → App Engine** for live runtime logs and instance metrics, or **Billing** for usage and spend (both require matching Google Cloud access).
