---
title: Public Pages and Search Discovery
category: site_administration
keywords:
  - site public pages
  - public directory
  - search discovery
  - sitemap
  - robots.txt
  - update public page
  - allow this page to appear in search results
related:
  - document_settings
  - site_settings
  - search
---
Control whether published pages and files on this site can appear on the public homepage (`/public/`), in an optional Atom/RSS feed (`/public/feed.xml`), and in search engine discovery (`robots.txt` and `sitemap.xml`).

Published pages and files always have shareable direct links when toggled public—site-wide controls manage the public homepage and search crawling independently.

## Site settings vs. per-page settings

- **Public homepage (`/public/`)**: Enable under **Admin → Site Settings → Public Pages** to expose the public directory along with an optional short intro (also used for `/public/` link previews) and up to four links (shown on `/public/` and in public page footers). Only explicitly published metadata and selected display category labels appear in the catalog; private records and unrelated category memberships stay hidden.
- **Optional Atom/RSS feed (`/public/feed.xml`)**: Off by default inside the public homepage settings. Enable when you want feed readers to follow new homepage entries (note that RSS readers poll periodically and will wake scale-to-zero App Engine instances, so this fits always-warm or CDN-fronted deployments best).
- **Search indexing**: Independently controls `sitemap.xml` advertisement in `robots.txt` and `index, follow` headers on eligible public pages and files. Turning it off never revokes direct public links or hides `/public/`.
- On an individual page or publishable file, **Publishing** displays its public link with a quick **Copy link** button, a **Show on the public homepage** toggle (with directory category and order), and an independent **Allow to appear in search results** checkbox. Note that search engines and link previews may keep cached snapshots until refreshed.
- Private workspace search remains completely separate: signed-in teammates search permitted workspace records and general Help from the header Search box ([Searching Lagniappe](/help/search)).
