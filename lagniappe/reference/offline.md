---
title: Working Offline and Reconnecting
category: getting_started
keywords:
  - offline
  - offline and sync
  - reconnect
  - queued sync
  - pending sync
  - server offline
  - conflict
  - retry
  - discard
  - review values
  - review versions
  - choose form values
  - indexeddb
  - browser cache
  - service worker
  - page not available
  - discard pending note
  - pwa
  - install app
  - home screen
related:
  - documents
  - navigation
  - personal_task
  - page_info
  - tasks
  - quick_tasks
  - notes
---
Keep editing open collaborative documents and queuing supported form updates, personal tasks, and notes when your connection drops, then sync cleanly once you reconnect.

Lagniappe detects connectivity from both browser network events and `/l/ping` checks. The top-right **Offline status** indicator appears whenever you are disconnected, pending offline changes are syncing, or a conflict needs attention (with a count badge). Click it anytime to open the **Offline & Sync** modal. See [Collaboration](/manual/collaboration) for conflict resolution and [Under the Hood](/manual/under-the-hood#browser) for what stays in your browser.

## What works offline vs. requires a live connection

### Works offline (stored in browser IndexedDB)

| Surface | Offline behavior |
| --- | --- |
| **Collaborative documents** (Pages & Projects) | Keep typing as usual — the toolbar shows **Queued**, and text edits plus `@` mentions merge automatically when you reconnect (inline image uploads and AI writing tools require a connection). |
| **Page Info updates** | Clicking **Update Page** on an existing page's **Info** tab queues changes (**Queued Sync**). |
| **Existing Page Task form updates** | Clicking **Update** on an existing task's attached form queues changes (**Queued Sync**). |
| **Home → Tasks** | **Create Personal Task** queues offline (**Pending sync** when matching your active scope; checking off a pending task cancels its creation), and checking off existing tasks directly in **Home → Tasks** queues completion offline. |
| **Home and Page Notes** | Adding a note on **Home** or on a **Page** queues both text and an optional attached photo offline (**Pending sync**, with **Discard pending note** `×`). |

### Requires a live connection (shows disabled `Server Offline` or online error)

- **Creating & deleting**: Creating pages, categories, projects, forms, or users; uploading files or cover images; deleting synced records.
- **Task, note, and table controls**: Adding, editing chips on, or completing tasks on a Page's **Tasks** tab; editing or deleting already-synced notes; switching Home task filter tabs, snoozing (**Change due date**), or undoing Home task actions; **inline table editing** and live table checkboxes.
- **Workspace & AI tools**: **Search**, **Notifications**, **Messages**, starring, **Form Builder**, **Restrictions**, **Publishing**, **User Settings**, and all **AI Plans**, **Automations**, and **Autofill** tools.

> [!NOTE]
> Typing into a form without clicking its submit button never queues changes — leaving the page with unsaved edits prompts a browser confirmation warning until you save or queue them.

## Reconnecting, conflict isolation, and the Offline & Sync modal

- **Per-entity conflict isolation**: When connectivity returns, queued documents and mutations replay in order. If one record hits a conflict (`Needs review`), background lock (`Busy`), or permanent validation error (`Failed`), only that entity pauses while unrelated queued edits continue syncing.
- **Automatic handling**: Redundant duplicate submissions are silently skipped, and changes that only touch unrelated metadata or a compatible form update auto-rebase and replay without interrupting you. If a task you completed offline on Home changed on the server first, that queued completion is safely cancelled with a warning so you can inspect the current task.
- **Offline & Sync modal & cross-page warnings**: When a conflict occurs while you are on a different screen, a toast alert offers **Review** to open **Offline & Sync**. Inside **Offline & Sync**, inspect every **Queued change** and **Pending document edit** with **Retry all**, **Sync now** (for document drafts), and per-item **Open page**, **Retry**, and **Discard** controls.

### Manual form conflict resolution

Opening a conflicted page or task shows a resolution banner with two options depending on what changed:

- **Review values**: Opens **Choose form values**, comparing **Queued value** vs. **Latest saved value** per field (**Use selected values**).
- **Review versions**: Opens **Choose form version** for whole-form mismatches (showing a side-by-side **Description** preview when changed; choose **Retry queued version** vs. **Use saved version**).

## Browser storage, cached pages, and installing

> [!WARNING]
> **Per-account storage**: Queued edits are stored in IndexedDB scoped to your signed-in account. Reconnect in the **same browser and account**, and **do not clear browser storage** before queued items finish sending (signing in as a different account prevents replaying the previous account's queue).

- **Cached views**: Recently visited pages and viewed media remain readable offline and refresh online. Responses marked `no-store` (such as Search, Notifications, Task History, and document exports) are never cached; navigating to an uncached URL while offline displays **Page Not Available** (**Go to Home**). Caches clear automatically when permissions change or you sign out.
- **Install as an app**: Where supported by your browser, you can install Lagniappe to your home screen or desktop as a standalone Progressive Web App (PWA) for quick launch.
