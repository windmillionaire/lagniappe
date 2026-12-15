---
title: Working Offline and Reconnecting
category: getting_started
keywords:
  - offline
  - reconnect
  - queued sync
  - pending sync
  - server offline
  - conflict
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
Keep editing open collaborative documents and queuing supported form updates, personal tasks, and Home notes when your connection drops, then sync cleanly once you reconnect.

Lagniappe detects connectivity from both browser network events and `/l/ping` checks. While disconnected or unreachable, the **Offline status** icon appears in the top-right header (click it for a quick local-capabilities summary). See [Collaboration](/manual/collaboration) for conflict resolution and [Under the Hood](/manual/under-the-hood#browser) for what stays in your browser.

## What works offline vs. requires a live connection

- **Works offline (stored in browser IndexedDB)**:
  - **Collaborative documents** (Pages & Projects): Keep typing as usual — the toolbar shows **Queued**, and text edits plus `@` mentions merge automatically when you reconnect (inline image uploads and AI writing tools require a connection).
  - **Page Info updates**: Clicking **Update Page** on an existing page's **Info** tab queues changes (**Queued Sync**).
  - **Existing Page Task form updates**: Clicking **Update** on an existing task's attached form queues changes (**Queued Sync**).
  - **Home → Tasks**: **Create Personal Task** queues offline (**Pending sync** for tasks due today through +7 days; checking off a pending task cancels its creation), and checking off existing tasks directly in **Home → Tasks** queues completion offline.
  - **Home → Notes**: **Add Note** queues both text and an attached photo offline (**Pending sync**, with **Discard pending note** `×`).
- **Requires a live connection (shows disabled `Server Offline` or online error)**:
  - Creating pages, categories, projects, forms, or users; adding, editing chips on, or completing tasks on a Page's **Tasks** tab; **Page notes**; snoozing (**Change due date**) on Home tasks; **inline table editing** and table checkboxes; uploading files or cover images; deleting synced records; **Search**, **Notifications**, **Messages**, starring, **Form Builder**, **Restrictions**, **Publishing**, **User Settings**, and all **AI Plans**, **Automations**, and **Autofill** tools.
- Typing into a form without clicking its submit button never queues changes.

## Reconnecting and resolving conflicts

- When connectivity returns, queued documents and mutations replay in order.
- **Automatic handling**: Redundant duplicate submissions are silently skipped, and changes that only touch unrelated metadata or a compatible form update auto-rebase and replay without interrupting you. If a task you completed offline on Home changed on the server first, that queued completion is safely cancelled with a warning so you can inspect the current task.
- **Manual conflict resolution**: When a queued form edit clashes with newer saved values or an incompatible field change, replay pauses and shows a banner:
  - **Review values** opens **Choose form values**, comparing **Queued value** vs. **Latest saved value** per field (**Use selected values**).
  - **Review versions** opens **Choose form version** for whole-form mismatches (**Retry queued version** vs. **Use saved version**).
  - Later queued items wait until the conflict is resolved. If you reconnect on a different screen, open the conflicted page or task to finish resolving it.

## Browser storage, cached pages, and installing

- **Per-account storage**: Queued edits are stored in IndexedDB scoped to your signed-in account. Reconnect in the **same browser and account**, and **do not clear browser storage** before queued items finish sending (signing in as a different account prevents replaying the previous account's queue).
- **Cached views**: Recently visited pages and viewed media remain readable offline and refresh online. Responses marked `no-store` (such as Search, Notifications, Task History, and document exports) are never cached; navigating to an uncached URL while offline displays **Page Not Available** (**Go to Home**). Caches clear automatically when permissions change or you sign out.
- **Install as an app**: Where supported by your browser, you can install Lagniappe to your home screen or desktop as a standalone Progressive Web App (PWA) for quick launch.
