---
title: Service Providers
category: site_administration
keywords:
  - service providers
  - service provider links
  - google cloud console
  - app engine
  - identity platform
  - cloud tasks
  - document ai
  - oauth credentials
  - iam
  - cloud storage
  - billing
  - google cloud apis
  - redis
  - cloudflare
  - dns
  - cloud dashboards
related:
  - site_settings
  - site_deployment
  - site_installation_access
  - backups_archives
---
Jump straight to the external cloud and service provider dashboards powering this Lagniappe instance from **Admin → Site Settings → Service Providers**.

Opening a provider link opens in a new tab (Google Cloud links open pre-scoped to your `GOOGLE_CLOUD_PROJECT`) and never alters settings inside Lagniappe or grants access to those provider consoles — each service checks its own sign-in and cloud permissions. See [Under the Hood](/manual/under-the-hood#services) for how these services fit together.

## Links included in Service Providers

### Always shown (11 links)

| Provider | What you manage there |
| --- | --- |
| **Google Cloud Console** | Project overview and access to services without dedicated cards (such as Secret Manager and Firestore/Datastore). |
| **App Engine** | Application versions, runtime logs, traffic, and instance metrics. |
| **Identity Platform** | Configured sign-in providers and authentication accounts. |
| **Cloud Tasks** | Background task queues (auto-reopening, deferred AI jobs, imports, email notifications). |
| **Document AI** | OCR processor used for PDF and image text extraction. |
| **OAuth Credentials** | Google OAuth client credentials used for sign-in. |
| **IAM & Service Accounts** | Project IAM roles and runtime service account permissions. |
| **Cloud Storage** | Managed storage buckets for uploaded files, backups, and public assets. |
| **Billing** | Project usage, budgets, and hosting spend. |
| **Google Cloud APIs** | Enabled APIs, quotas, and error rates. |
| **Redis Cloud** | Managed Redis search and cache dashboard. |

### Conditional and external links

- **Cloudflare DNS**: Appears only when both `CLOUDFLARE_ACCOUNT_ID` and `CUSTOM_DOMAIN` are configured.
- **Services opened outside this panel**: Non-Cloudflare DNS registrars, SMTP / Resend email dashboards, Secret Manager, Firestore/Datastore, and Sentry do not have dedicated cards here — open them via **Google Cloud Console** or the provider's own site.

## Applying external changes and cloud IAM boundaries

Changes in external consoles (such as credentials, domains, quotas, or provider keys) can affect sign-in, file processing, and email immediately, while infrastructure configuration changes also require `./setup.sh update` (Windows: `.\setup.cmd update`) and a deploy. Application Administrator status inside Lagniappe does **not** grant Google Cloud IAM roles — ask the Owner or cloud operator if a console rejects your sign-in, and use [Installation Access and Handoff](/help/site_installation_access) for coordinated ownership transfers.
