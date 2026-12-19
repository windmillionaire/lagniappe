---
title: Documents, Saving, and Collaboration
category: pages_and_forms
keywords:
  - documents
  - collaborative editor
  - auto save
  - autosave
  - named versions
  - pin version
  - history
  - storage backups
  - mention
  - edit highlights
  - toggle focus
  - slash commands
  - find and replace
  - outline
  - download document
  - conflict
related:
  - offline
  - document_settings
  - messages_notifications
  - html_artifacts
  - form_builder
---
Page and Project documents provide a collaborative rich-text editor whose edits save automatically, unlike structured forms which require clicking Save or Update.

Open the **Document** tab on any Page or Project (on Projects, the Document tab appears when a document exists or you hold Project **Edit**). See [Notes & Documents](/manual/documents#documents) and [Collaboration](/manual/collaboration) for walkthroughs.

## Autosave, live collaboration, and `@` mentions

- **Automatic saving (CRDT)**: Edits save automatically after **2 seconds** of idle typing, immediately when the editor loses focus, and immediately when switching away from the document tab or view. The toolbar displays live save status (**Saving…**, **Saved**, or **Queued** while offline). Offline edits stay in your browser and merge cleanly when you reconnect — see [Working Offline and Reconnecting](/help/offline).
- **Live teammate highlights**: When teammates edit the same document simultaneously, their changes briefly highlight in one of eight author colors with an `Edited by` author label for about 2 seconds.
- **`@` mentions**: Type **@** to mention an eligible managed teammate (disabled for public and demo accounts; you cannot mention yourself; Administrators and the Site Owner appear in autocomplete only when their inbound opt-in is enabled and you type characters matching their name). Mentioning someone notifies them on save/reconnect with a deep link to `?tab=document` (see [Messages and Notifications](/help/messages_notifications)), but **never grants access** — if they cannot view a private page or project, no notification is sent.
- **Structured form conflicts (contrast)**: Structured Page and Task forms do not merge automatically; if someone saves while you are editing, Lagniappe asks you to review conflicting values before saving.

## Editor tools, read-only toolbar, slash commands, and exporting

- **Formatting and toolbar**: Includes **Bold** (`Ctrl/Cmd+B`), **Italic** (`Ctrl/Cmd+I`), **Undo** / **Redo**, **Style** (Serif/Sans/Mono font family, 10 text colors, Underline `Ctrl/Cmd+U`, Strikethrough, Inline Code, Superscript, Subscript, Clear Format), **Headings** (`H1`–`H3`, Paragraph), **Lists** (Bullet, Ordered, nested Task List), **Table** (insert 3×3, header row/column, add/delete rows & columns, merge/split cells, resizable columns on desktop), and **Align** (Left/Center/Right/Justify).
- **Read-only document utility toolbar**: Users with **View-only** access still get a reading toolbar with **Document Outline** (when headings exist), **Find in document** (`Ctrl/Cmd+F`, search-only without Replace), **Toggle Focus**, and word count / reading time below the document.
- **Insert menu, `/` slash commands, and AI editing**: Type `/` (18 commands) or open **Insert** to add **Link** (`Ctrl/Cmd+K`), **Image** (upload, drag-and-drop, or paste — resized to fit 2560×4096 — plus AI image generation for **Create** AI users; hidden for public users), **YouTube Video** (privacy-enhanced nocookie embed), AI **Generate Text** (**Create** AI users, with workspace read tools on both Page and Project documents), **Horizontal Rule**, syntax-highlighted **Code Block**, **Blockquote**, **Callout** (Note, Tip, Warning), and collapsible **Toggle**. On-site Plans and connected MCP/REST assistants can also initialize, append to, or replace both **Page** and **Project** documents.
- **Navigation, focus, and paste**: **Document Outline** appears automatically when headings exist; **Find & Replace** (`Ctrl/Cmd+F` / `Ctrl/Cmd+H`) searches and replaces inline; **Toggle Focus** widens any Page or Project document to full-screen (`Escape` exits); word count appears below the editor (with ~225 wpm reading time at 100+ words); pasting Markdown offers **Convert** / **Keep as text**.
- **Exporting**: Open **Page actions** or **Project actions** (`⋯`) to **Download document (.md)** (sanitizes `@` mentions and preserves owned image URLs and captions) or **Download document (.html)** (standalone HTML with sanitized `@` mentions, callout/code/caption styling, and inline embedded raster images up to 10 MB per export).

## Version history, storage backups, and publishing

- **Pin Version (named snapshots)**: Open **History → Pin Version** in the toolbar to save a named snapshot (up to **100 characters**, requires non-empty document content). Preview any version read-only (**Back to current** or **Restore this version**).
- **Restoring safely**: Restoring requires a live connection and automatically pins the current document as **Before document restore**. If another editor has unsaved local edits when a restoration arrives, Lagniappe auto-pins them as **Recovered local edits**.
- **Cleaning up snapshots and storage backups**: Individual pinned versions are kept intact; **Clear Unpinned Versions** removes automatic unpinned snapshots (such as those created before AI document edits). **History → Storage backups** also retains up to **50** Cloud Storage object versions per page for preview or restore.
- **Public publishing**: On an unrestricted Page, the **Publishing** tab button shares that page's document publicly while keeping form fields, tasks, notes, and files private (Project documents are always private) — see [Publishing Pages and Files](/help/document_settings).
