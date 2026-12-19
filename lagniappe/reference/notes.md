---
title: Notes
category: getting_started
keywords:
  - notes
  - note
  - add note
  - edit note
  - promote note
  - write a note
  - photo note
  - private note
  - shared note
  - home notes
  - page note
  - delete note
  - discard pending note
  - pending sync
  - plain text
  - visibility
  - ai+note
related:
  - create_page
  - page_info
  - documents
  - navigation
  - search
  - permissions
  - offline
  - ai_email
---
Capture lightweight plain-text and photo notes on Home or pinned directly beneath a page title without opening a full document editor.

Notes have no separate title field — just a short composer (**Write a note...**, submits with **`Ctrl/Cmd+Enter`**), an optional photo attachment, and a visibility choice. See [Notes & Documents](/manual/documents#notes) for choosing between quick notes, documents, and files.

## Adding, editing, promoting, and deleting a note

- **On Home**: Open the **Notes** panel and click **+** to open **New Note** (`Add Note`). Any signed-in user (except a read-only demo guest) can add private Home notes. Home notes are listed newest-first and stay on Home (they never appear on pages). When new notes arrive while the panel is collapsed, a **New note** unread dot appears. When AI Email is enabled, managed users can also email **`ai+note@`** (with optional single image attachment) to save a private Home note directly without running AI — see [AI Email](/help/ai_email).
- **On a Page**: Open **Page actions → Add note** (requires **Edit** permission on that page). Page notes live beneath that page's title and never appear on Home.
- **Attaching a photo**: Click **Add photo** to attach up to **one** image per note (`image/*`, up to **100 MB**). You can submit text alone, a photo alone, or both (`Remove` clears a chosen image before submitting).
- **Plain text and inline editing**: Notes store plain text only (HTML tags are stripped; rich formatting and `@` mentions are not supported). Anyone with **Edit** permission on a synced note can click its **Edit note** icon to update the text and visibility inline (**`Save`** or **`Ctrl/Cmd+Enter`**; **`Cancel`** or `Escape`; requires a live connection; photo-only notes may keep empty text).
- **Promoting a Home text note**: Non-demo users see non-destructive promote chips below Home notes that contain text: **Task** (opens Home's new personal task form), **Page** (shown when you can edit at least one category), and **AI Plan** (shown for managed users with **Ask** or **Create** AI access). Multi-line notes split the first line (up to 120 characters) into the title and the rest into the description; promoting leaves the original note untouched.
- **Deleting a note**: The note's author, application Administrators, and the Site Owner can delete a note using its trash (**Delete note**) button. Confirming **Delete Note** permanently deletes both the note and its attached photo (requires a live connection for synced notes).

## Who can see a note

Every note asks **Who can see this?** and defaults to **Only I can see this**:

- **Only I can see this** (**Private**): Visible only to you, application Administrators, and the Site Owner (in AI and MCP tools, private notes remain readable strictly to their author — never to other users, including Administrators).
- **Show for everyone** (**Everyone**): On a page, visible to anyone who can view that page. On Home, this option appears only when you hold Site **Edit** permission (Administrators/Owner) and makes the note visible to every signed-in user on the site (including signed-in public accounts).

## Offline support, Search, and AI

- **Home and Page notes both queue offline**: Submitting either a **Home** note or a **Page** note while offline queues its text and optional attached photo in your browser (**Pending sync · Private** or **Pending sync · Everyone**), with a **Discard pending note** (`×`) button if you change your mind before reconnecting. Editing or deleting already-synced notes requires a live connection — see [Working Offline and Reconnecting](/help/offline).
- **Not indexed in Search (accessible to AI tools)**: Notes are never indexed in workspace [Searching Lagniappe](/help/search) and cannot be published publicly, though on-site AI Plans and connected MCP/REST assistants can read permitted notes (`get_notes`, `get_page_details`) and propose `update_note` or `delete_note` (review-gated) actions. Use [Documents, Saving, and Collaboration](/help/documents) or [Pages and Page Information](/help/page_info) for searchable or long-lived content.
