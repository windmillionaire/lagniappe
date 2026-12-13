---
title: Deployment Settings
category: site_administration
keywords:
  - deployment settings
  - app engine
  - scaling
  - automatic scaling
  - instance class
  - workers
  - min instances
  - setup.sh update
related:
  - site_settings
  - site_maintenance
  - offline
  - site_service_providers
  - backups_archives
---
Choose App Engine instance class and automatic scaling instance counts in **Admin → Site Settings → Deployment Settings**.

Save your changes, then run `./setup.sh update` and deploy from your checkout to apply them.

## Scaling and instance options

- **Automatic scaling** offers F2 (default) and F4. Set **Min** and **Max**. By default **Min** is 0, which lets App Engine scale down to zero when idle (so the next visitor may wait for an instance to start). A positive minimum keeps that many instances running to reduce cold starts, usually at a higher cost.
- Lagniappe sets the number of request workers for the instance class you choose.

Check **Service Provider Links → App Engine** for live runtime logs and instance metrics, or **Billing** for usage and spend (both require matching Google Cloud access). See the [Installation manual](/manual/installation) for full deployment details.
