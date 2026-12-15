---
title: Publishing Pages and Files
category: pages_and_forms
keywords:
  - publishing
  - public page
  - public file
  - document settings
  - alias
  - custom url
  - slug
  - public url
  - directory
  - index in public search
  - preview image
  - html artifact
  - make public
related:
  - documents
  - upload_file
  - html_artifacts
  - site_public_pages
  - permissions
  - restrictions
  - page_info
---
Publishing shares a single Page Document, previewable File, or Interactive HTML Artifact at a public link — and optionally in your site's public directory and search indexing — without requiring sign-in or exposing private workspace records.

Open a page's **Document** tab (or a publishable file's **Preview** tab) and select **Publishing** (**Public Page** or **Public File**), configure visibility and metadata, and click **Update Public Page** or **Update Public File**. Publishing requires **Publish** permission on the page or owning record (signed-in public accounts cannot publish files). See [Notes & Documents](/manual/documents#publishing) for a visual overview.

## What can be published and what stays private

- **Page Documents**: Displays the document body, its embedded images, your public title and description, and an optional social sharing preview image. Longer documents with **three or more** top-level `H1`/`H2`/`H3` headings (excluding headings inside collapsible toggles, and excluding a sole opening `H1` when lower-level headings form the outline) automatically display a **Table of Contents**.
- **Publishable Files and HTML Artifacts**: Only attached files that are either [Interactive HTML Artifacts](/help/html_artifacts) (max **512 KiB**, rendered in a sandboxed iframe with raw download disabled) or a **native-preview MIME type** — images (`JPEG`, `PNG`, `GIF`, `WebP`, `BMP`), **PDF**, video (`MP4`, `WebM`, `OGG`), and audio (`MP3`/`MPEG`, `MP4`, `WAV`, `WebM`, `OGG`) — can be published (regular previewable files include a **Download** link). Non-previewable formats (such as `.docx`, `.xlsx`, `.txt`, or `.zip`) cannot be published.
- **Always private**: Structured form fields, tasks, notes, sibling page files, and Project documents remain private automatically.
- **Restricted records blocked**: Pages with access restrictions — and files owned by a restricted page or task — **cannot be published** until those restrictions are removed. Conversely, adding restrictions to a public page (or a page with public files) is blocked until made private, and restricting a Form stops pages/files using that form from being publicly served.

## Public links, metadata, and preview images

- **Direct link and custom URL (`/public/your-slug`)**: Switching visibility to **Public** generates a direct shareable link (with a **Copy link** button). Optionally set a custom slug (**3–64** lowercase letters, digits, and single hyphens; **39 reserved paths** such as `admin`, `api`, `feed`, `help`, `login`, `manual`, `public`, `robots`, and `sitemap` are blocked). The default `/pages/public/ID` or `/files/public/ID` link redirects (`302`) to `/public/your-slug` automatically. Slugs stay reserved if switched to **Private** and are released when cleared or when the page/file is deleted.
- **Title, description, category, and order**:
  - **Public title (optional)**: Up to **120 characters** (defaults to the page or file name).
  - **Public description (optional)**: Up to **300 characters** (defaults to the opening document text or file summary).
  - **Public directory category**: Shown on `/public/` — pick one attached category label (other category links stay private), or leave blank for **`Public Pages`** / **`Public Files`**.
  - **Order (optional)**: Whole number **`1`–`9999`** (`1` shows first; blank sorts alphabetically).
- **Sharing preview image**: Pages choose between the **Site image** (default) or images embedded in the document. Image files automatically use themselves. Non-image publishable files (PDF, audio, video, HTML artifacts) can pick the **Site image**, owning-page document images, unrestricted sibling images (up to **24** choices), or **Upload custom preview image (optional)** (`PNG`, `JPEG`, `GIF`, or `WebP` up to **10 MB**, EXIF-stripped and resized to max 1600px, with a **Remove uploaded preview image on save** option).

## Homepage listing, search indexing, and revocation

- Under **Homepage and search discovery**, both checkboxes default to checked on newly published items:
  - **Show this page on the public homepage** / **Show this file on the public homepage**: Controls inclusion on `/public/` (and `/public/feed.xml` when enabled).
  - **Allow this page to appear in search results** / **Allow this file to appear in search results**: Independently controls `sitemap.xml` inclusion and `index, follow` headers when site-wide search indexing is enabled.
- **Revoking access**: Switching to **Private** immediately closes the public URL; unchecking homepage visibility hides it from `/public/` while keeping the direct link live; unchecking search results sends `noindex, follow` and drops it from `sitemap.xml` (search engines and prior visitors may retain cached copies). See [Public Pages and Search Discovery](/help/site_public_pages) and [Permissions](/help/permissions).
