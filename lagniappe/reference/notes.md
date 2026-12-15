---
title: Notes
category: getting_started
keywords:
  - notes
  - note
  - add note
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
related:
  - create_page
  - page_info
  - documents
  - navigation
  - search
  - permissions
  - offline
---
Capture lightweight plain-text and photo notes on Home or pinned directly beneath a page title without opening a full document editor.

Notes have no separate title field — just a short composer (**Write a note...**), an optional photo attachment, and a visibility choice. See [Notes & Documents](/manual/documents#notes) for choosing between quick notes, documents, and files.

## Adding and deleting a note

- **On Home**: Open the **Notes** panel and click **+** to open **New Note** (`Add Note`). Any signed-in user (except a read-only demo guest) can add private Home notes. Home notes are listed newest-first and stay on Home (they never appear on pages). When new notes arrive while the panel is collapsed, a **New note** unread dot appears.
- **On a Page**: Open **Page actions → Add note** (requires **Edit** permission on that page). Page notes live beneath that page's title and never appear on Home.
- **Attaching a photo**: Click **Add photo** to attach up to **one** image per note (`image/*`, up to **100 MB**). You can submit text alone, a photo alone, or both (`Remove` clears a chosen image before submitting).
- **Plain text and create-only**: Notes store plain text only (HTML tags are stripped; rich formatting and `@` mentions are not supported) and cannot be edited after posting.
- **Deleting a note**: The note's author, application Administrators, and the Site Owner can delete a note using its trash (**Delete note**) button. Confirming **Delete Note** permanently deletes both the note and its attached photo (requires a live connection for synced notes).

## Who can see a note

Every note asks **Who can see this?** and defaults to **Only I can see this**:

- **Only I can see this** (**Private**): Visible only to you, application Administrators, and the Site Owner.
- **Show for everyone** (**Everyone**): On a page, visible to anyone who can view that page. On Home, this option appears only when you hold Site **Edit** permission (Administrators/Owner) and makes the note visible to every signed-in user on the site (including signed-in public accounts).

## Offline support and Search

- **Home notes work offline; Page notes do not**: Submitting a **Home** note while offline queues both its text and attached photo in your browser (**Pending sync · Private** or **Pending sync · Everyone**), with a **Discard pending note** (`×`) button if you change your mind before reconnecting. **Page** notes require a live connection and show a disabled **Server Offline** button when disconnected — see [Working Offline and Reconnecting](/help/offline).
- **Not indexed in Search**: Notes are never indexed in workspace [Searching Lagniappe](/help/search) and cannot be published publicly. Use [Documents, Saving, and Collaboration](/help/documents) or [Pages and Page Information](/help/page_info) for searchable or long-lived content.
