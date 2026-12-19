---
title: Public Pages and Search Discovery
category: site_administration
keywords:
  - site public pages
  - public directory
  - public homepage
  - atom feed
  - rss feed
  - search discovery
  - sitemap
  - robots.txt
  - public manual
  - published pages and files
  - unpublish
  - allow this page to appear in search results
related:
  - document_settings
  - site_settings
  - site_image
  - analytics
  - search
---
Control whether published pages and files can appear on the site's public homepage (`/public/`), in an optional Atom feed (`/public/feed.xml`), and in search-engine discovery (`robots.txt` and `sitemap.xml`), and audit or unpublish every live public item in one place.

Published pages and files always have shareable direct links when switched to Public — site-wide controls under **Admin → Site Settings → Public Pages** (**Save Public Page Settings**, all off by default, take effect immediately) govern the public directory and search crawling independently. See [Personalization](/manual/personalization#public-home) and [Notes & Documents](/manual/documents#publishing).

## Site-wide Public Pages controls and limits

### Public homepage (`/public/`) and Atom feed

**Enable public homepage (`/public/`)** exposes the public catalog of opted-in published pages and files (showing only explicitly published titles, descriptions, preview images, and chosen directory category labels — private records and unrelated categories stay hidden). Enabling it reveals:

- **Public homepage intro (optional)**: Plain text up to **500 characters** (also used as `/public/` social link preview description).
- **Homepage & footer links (optional, up to 4)**: Shown on `/public/` and in public page footers. Each link takes a label (up to **40 characters**) and URL (up to **300 characters**, accepting `https://`, `mailto:`, or relative `/path` only — no `http://`).
- **Enable Atom/RSS feed (`/public/feed.xml`)**: Off by default. Serves an RFC 4287 **Atom 1.0** feed (`max-age=900` + ETag, newest-first; returns `404` unless both the public homepage and feed are enabled). Because feed readers poll periodically and can wake scale-to-zero App Engine instances, this fits always-warm or CDN-fronted deployments best.

### Search indexing, inventory, and public manual

- **Allow search indexing of public pages**: Independently controls `Allow: /sitemap.xml` and `Sitemap:` in `robots.txt`, serves `/sitemap.xml` (returns **`404`** when off; caps at **50,000 URLs**), and sends `index, follow` (rather than `noindex, follow`) via both the HTTP `X-Robots-Tag` header and the HTML robots meta tag on eligible public pages and files. Turning it off never revokes direct public links or hides `/public/`.
- **Quick links**: The panel provides direct links to **Open `/public/`**, **Open `robots.txt`**, **Open `sitemap.xml`**, (when enabled) **Open `feed.xml`**, **Public Analytics** (when Analytics is enabled), and **Public Permissions** (`/users/index?group=public`).
- **Published Pages & Files inventory**: Opening **Public Pages** loads a live list of every published page and file (including unlisted direct-link items), with a **Refresh** button, workspace and live `/public/` links, status badges (**Listed**, **Unlisted**, or **Blocked by restriction**), and a one-click **Unpublish** button (with confirmation modal) to revoke public access immediately.
- **Public Manual and empty homepage**: When deployment config enables `PUBLIC_MANUAL`, `/public/` shows a collapsed **Manual** section even if the public homepage toggle is off, and manual chapters are included in `sitemap.xml` when search indexing is on. When `/public/` has no published items, intro, links, or public manual, anonymous visitors are redirected to Sign in.

## Per-item Publishing controls vs. workspace Search

- On an individual unrestricted page (**Document → Publishing**) or publishable file/artifact (**Preview → Publishing**), **Publishing** shows the direct link (**Copy link**), optional `/public/your-slug` custom URL, sharing preview image choices, automatic internal-link rewriting to `/public/` URLs (with warnings for links to private items), **Show this page/file on the public homepage** (checked by default), and **Allow this page/file to appear in search results** (checked by default). Restricted pages and files cannot be published — see [Publishing Pages and Files](/help/document_settings).
- Search engines and social link previews may keep cached snapshots after changes. Private workspace search remains completely separate — signed-in teammates search permitted records and Help from the top-right Search box ([Searching Lagniappe](/help/search)).
