---
title: Public Page
category: pages_and_forms
keywords:
  - publishing
  - public page
  - document settings
  - alias
  - public url
  - directory
  - index in public search
  - summarize
  - make public
related:
  - documents
  - site_public_pages
  - permissions
  - page_info
---
Publishing shares a single Page Document cleanly at a public link—or through your site's public directory—without requiring sign-in or exposing private page records.

Open a page's **Document** tab (or a file's **Preview** tab) and select **Publishing** to configure public sharing, homepage visibility, search indexing, and sharing preview metadata, then save.

## What visitors can see

- **Included content**: Public pages display the document body, its embedded images, the public title and description, and an optional preview image selected from images already used inside the document. Longer public documents with three or more `H2`/`H3` headings automatically include a Table of Contents. Non-image public files and interactive HTML artifacts can also pick a social sharing preview image from their owning page's images or upload a custom preview image directly onto the file.
- **Excluded private records**: Internal form fields, tasks, files, notes, and private page metadata stay private automatically.
- **Directory category label**: If the page appears on the public homepage (`/public/`), you may pick one attached category label to show publicly (that category's name becomes visible; your page's other category links remain private).

## Discovery, links, and revocation

- **Shareable link, custom URL, homepage listing, and search indexing**: Making a page or file public creates its direct shareable link, and you can optionally set a readable custom URL under `/public/your-slug` (the default public ID link redirects to it automatically; slugs stay reserved if toggled Private and are released when cleared or when the page/file is deleted). **Show on the public homepage** controls whether it appears in `/public/` (along with its category and order), while **Allow to appear in search results** independently controls `sitemap.xml` inclusion and search crawler indexing when site-wide discovery is enabled.
- **Revoking access**: Switching back to private immediately closes access through the public URL; unchecking homepage visibility hides it from `/public/` while keeping the direct URL live, and turning off search indexing tells search engines not to list it. Note that search engines or people who previously opened the page may retain cached copies. See [Site Public Pages](/help/site_public_pages) and [Permissions](/help/permissions).
