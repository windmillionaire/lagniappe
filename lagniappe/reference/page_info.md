---
title: Pages and Page Information
category: getting_started
keywords:
  - page info
  - page actions
  - rename page
  - description
  - my page
  - categories
  - attached form
  - autofill
  - photo
  - image
  - show image
  - edit image
  - paste image
  - generate image
  - download document
  - export markdown
  - export html
  - update page
  - uncategorized pages
  - referenced by
  - backlinks
  - from tasks
  - who has access
  - share via message
  - ask ai
  - star
related:
  - create_page
  - documents
  - tasks
  - upload_file
  - document_settings
  - restrictions
  - notes
  - user_settings
  - filters
  - offline
  - ai_tools
  - messages_notifications
---
A page brings together structured details, backlinks, tasks, files, notes, a cover photo, and a collaborative document for one person, item, or topic.

Open your own personal page anytime via **Navigation menu → My Page** or the **My Page** shortcut on Home. For walkthroughs, see [Quickstart](/manual/quickstart), [Notes & Documents](/manual/documents), [Forms](/manual/forms), and [Personalization](/manual/personalization#images).

## Page header, actions, and tabs

- **Breadcrumb and title**: The breadcrumb above the title links to the page's first category (or **Users** on a user page when permitted). Click the `⋯` **Page actions** menu next to the title to:
  - **Rename** the page (only the Site Owner can rename an Administrator's user page).
  - **Ask AI / Create Plan** (or **Ask AI** for Ask-tier users) to launch a scoped AI request pre-focused on this page.
  - **Share via Message** to open the message composer with a verified link to this page pre-checked (or **Message ...** on a teammate's user page).
  - **Download document (.md)** or **Download document (.html)** whenever the page has a document.
  - **Star** / **Unstar** the page to pin or unpin it on **Home → Starred** (unavailable to demo guests).
  - **Add note** to post a plain-text or photo note beneath the title (requires Page **Edit**; queues offline).
  - **Delete** the page (when permitted). If a page belongs to multiple categories and you only have **Edit** permission on some of them, deleting removes it only from your editable categories instead of deleting the page.
- **Tabs**: Switch between **Document**, **Info**, **Tasks**, and **Files** (the active tab stays synced to `?tab=` in the URL bar). On **Files**, any viewable files attached to the page's tasks also appear under a collapsible **From tasks** section with links back to each task. On narrow/mobile screens, an **Image** tab also appears whenever a cover photo exists or you have permission to add one (hidden on a public user's own page, which also hides **Files**).
- **Tab header shortcuts**: Available on both desktop and mobile (icon-only on narrow screens): **Restrictions** on ordinary pages (or **Settings** / **User settings** on user pages), **Publishing** on the **Document** tab (requires **Publish**), and **Upload** on **Files** (requires **Edit**, hidden for public accounts).

## Info tab, backlinks, Attached Form, and AI Autofill

- **Description, Categories, and Access**: Edit the page's **Description** directly on the **Info** tab (unless the attached form defines its own description field) and add or remove **Categories** (a page can belong to multiple categories; removing all categories places it in **Uncategorized Pages**). A read-only **Who has access** summary card displays whether the page is public or restricted (privacy-filtered to groups you belong to unless you are an Administrator).
- **Referenced by (backlinks)**: Whenever other active pages link to this page through an internal **Link** field or an internal **Link** column inside a **Table** field, a permission-filtered **Referenced by** section appears on **Info** with clickable links back to each referencing page.
- **Switching or detaching Attached Form**: Picking another form in **Attached Form** previews its fields first and does not save until you click **Update Page**. Only answers whose field IDs match carry over — clicking **Update Page** **permanently discards** answers from fields not present on the new form (and clears all form answers if detached). Attaching a form registers it with the page's categories (other than Uncategorized Pages) so its columns and filters become available there.
- **AI Autofill**: Available to users with **Create** AI access on pages with an attached form. Optionally attach an image or PDF (up to **30 MB**) and instructions; Autofill runs in the background and stages suggestions under **Review values** rather than overwriting saved answers directly. If you switch the page's form, click **Update Page** before running Autofill.
- **Saving and offline support**: Clicking **Update Page** and posting **Page notes** both queue offline (**Queued Sync** / **Pending sync**). Cover images, Rename, Delete, Restrictions, Publishing, and Autofill all require a live connection — see [Working Offline and Reconnecting](/help/offline).

## Cover images

- **Desktop (Info tab)**: Under **Page Image**, click **Upload** or **Generate** (requires **Create** AI access; includes a **Use page info** toggle, checked by default, plus an optional prompt) when no photo is set. Once a photo exists, use **Hide** / **Show** (remembered per page in your browser) and the **Edit** (**Image actions**) menu to **Replace**, **Paste**, **Generate**, or **Remove** the image.
- **Mobile (Image tab)**: Info photo controls are hidden on mobile — open the dedicated **Image** tab to upload, paste, or generate a new cover photo, and use the mobile **Image actions** header icon to replace, paste, generate, or remove an existing photo.
- **Upload rules**: Selected, dropped, or pasted photos upload immediately (up to **100 MB**; raster images larger than **2560×4096** are automatically downscaled in the browser while preserving animated GIFs and SVGs). Signed-in public accounts cannot manage cover photos.

## Restrictions vs. Publishing

- Page and form [Page and Form Restrictions](/help/restrictions) apply to ordinary users wherever a page appears, and **Restrictions** and **Publishing** are mutually exclusive: a restricted page cannot be published publicly until restrictions are removed, and a public page (or one with public files) cannot have restrictions added until made private.
- Publishing shares only the page's document and embedded images — form answers, tasks, files, and notes stay private. See [Publishing Pages and Files](/help/document_settings).
