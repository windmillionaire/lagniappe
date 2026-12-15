---
title: Interactive HTML Artifacts
category: pages_and_forms
keywords:
  - html artifact
  - interactive artifact
  - artifact
  - sandbox
  - preview
  - csp
  - charts
  - calculator
  - dashboard
  - update artifact
  - publish artifact
related:
  - ai_tools
  - external_ai
  - upload_file
  - document_settings
  - documents
---
Interactive HTML artifacts are self-contained HTML files — such as charts, calculators, visual timelines, or interactive summaries — drafted by AI and stored on a Page's Files tab.

Artifacts run inside a locked-down preview frame right in your browser and can be updated in place or published on their own public link without exposing the rest of the page. See [Notes & Documents](/manual/documents#files) for how artifacts compare to quick notes, documents, and regular files.

## Creating and updating artifacts

- **Creating an artifact**: Ask Lagniappe's on-site planner ([Create a Plan](/help/ai_tools)) or a connected external assistant ([External AI Connections](/help/external_ai)) to build an interactive artifact on a specific page. Creating an artifact requires **Create** AI access (for on-site plans) and **Edit** permission on the target page.
- **Updating in place**: AI plans can revise an existing artifact in place — either replacing the full HTML or applying up to **50** targeted edits — while keeping the same File record, owner page, and public URL.
- **Size and naming limits**: Each artifact can contain up to **512 KiB** of UTF-8 HTML (with a **750 KiB** total proposal size guard across actions in a plan), and display names can be up to **160 characters**.
- **Automatic execution pause**: Even when automatic plan execution is enabled, updating an artifact that is already **publicly published** pauses the plan for browser review before any live public content changes.

## Viewing, sandboxing, and privacy

- **Preview tab and fullscreen**: Opening an artifact displays its **Preview** tab by default. Use **Expand** to view it fullscreen (`Exit` or `Escape` returns to the normal layout), or open **File Info** to rename it, update its description, or move it to another page.
- **Browser color scheme**: Artifact previews respect your browser's light or dark color scheme when the artifact uses color-scheme-aware styling.
- **Isolated sandbox**: Artifacts render inside a restricted iframe (`sandbox="allow-scripts allow-forms allow-downloads"`, `referrerpolicy="no-referrer"`) with a strict Content Security Policy. Inline scripts, inline styles, and embedded `data:` / `blob:` media work inside the frame, while external network requests, session cookies, and workspace DOM access are blocked.
- **Downloading and moving**: Signed-in viewers can download the raw `.html` source from the file header's **Download** button. Like any file, an artifact belongs to one owning page (moving a published artifact to a restricted page is blocked until you make it private first).

## Publishing an artifact

- Open the artifact's **Preview** tab and select **Publishing** (requires **Publish** permission on the owning page, and the owning page must have no access restrictions).
- You can assign a custom `/public/your-slug` URL, public title and description, homepage directory category and order, search indexing preference, and a social sharing preview image (from the site image, the owning page's document or sibling images, or a custom uploaded preview image).
- Public visitors interact with the artifact in the same isolated sandbox, and raw file download is disabled on public artifact links. See [Publishing Pages and Files](/help/document_settings) and [Public Pages and Search Discovery](/help/site_public_pages) for full publishing rules.
