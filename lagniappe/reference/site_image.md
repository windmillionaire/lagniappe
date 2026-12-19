---
title: Site Image
category: site_administration
keywords:
  - site image
  - favicon
  - app icon
  - pwa icon
  - splash screen
  - branding
  - home screen icon
related:
  - site_settings
  - site_deployment
  - site_public_pages
---
Site Image generates the icons used across browser tabs, home-screen shortcuts, PWA manifests, and iOS splash screens from one uploaded graphic.

Open **Admin → Site Settings → Site Image**, pick, drag-and-drop, or paste a square image with a clear central symbol and clean margins so tiny sizes stay legible, and click **Update Site Image**. See [Personalization](/manual/personalization#images).

## Image requirements and generated assets

- **Accepted formats and limits**: Raster images (`image/*`, such as PNG, JPEG, WebP, or GIF) up to **100 MB**, at least **192×192 px**, with a near-square aspect ratio between **0.8 and 1.25**.
- **Automatic background removal**: If the uploaded graphic has **0% transparent pixels**, Lagniappe automatically runs corner flood-fill background removal (tolerance `30`). Upload a transparent PNG or WebP if you want to preserve your exact background.

### 17 generated assets

- **9 icons** previewed in the panel: `favicon.ico` (16/32/48px), `favicon-16x16.png`, `favicon-32x32.png`, `apple-touch-icon.png` (180×180), `logo-72x72.png`, `logo-96x96.png`, `logo-144x144.png`, `logo-192x192.png`, and **`logo-512x512.png`** (maskable icon with 20% safe-area padding, also used as the fallback social preview image for `/public/` and public pages/files).
- **8 iOS splash screens** (`splash-*.png`, 828×1792 through 2048×2732).

## Publishing updated icons and privacy warning

> [!WARNING]
> **Uploaded publicly right away**: Clicking **Update Site Image** immediately writes the generated icon files to your site's **public Google Cloud Storage bucket** and saves their metadata — never upload private workspace imagery here, even before deploying.

- **Serving updated icons**: Run `./setup.sh update` (Windows: `.\setup.cmd update`) and accept deployment to download the updated assets into served static files. Browsers and installed PWAs aggressively cache favicons and home-screen icons — hard-refresh your browser or re-add home-screen shortcuts if an old icon lingers. Changing a page's cover photo never alters site branding icons.
