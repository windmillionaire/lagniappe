---
title: Deployment Settings
category: site_administration
keywords:
  - deployment settings
  - app engine
  - scaling
  - basic scaling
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
Choose App Engine scaling, instance class, and instance counts in **Admin → Site Settings → Deployment Settings**.

Save your changes, then run `./setup.sh update` and deploy from your checkout to apply them.

## Scaling and instance options

- **Basic scaling** offers B2, B4, and B8. Set the maximum number of instances. All instances can stop when idle, so the next visitor may wait for one to start.
- **Automatic scaling** offers F2 and F4. Set **Min** and **Max**. A positive minimum keeps that many instances running to reduce cold starts, usually at a higher cost. Zero allows the app to idle down.
- Lagniappe sets the number of request workers for the instance class you choose.

Check **Service Provider Links → App Engine** for live runtime logs and instance metrics, or **Billing** for usage and spend (both require matching Google Cloud access). See the [Installation manual](/manual/installation) for full deployment details.
