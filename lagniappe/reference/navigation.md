---
title: Home and Navigation
category: getting_started
keywords:
  - navigation
  - home
  - menu
  - navbar
  - header
  - starred
  - my page
  - account settings
  - plans and reports
  - automations
  - help topics
  - notifications
  - offline status
  - offline and sync
  - quick jump
  - keyboard shortcuts
  - manual
  - starter workspace
related:
  - page_info
  - search
  - personal_task
  - notes
  - ai_tools
  - automations
  - tables
  - messages_notifications
  - user_settings
  - offline
---
Home brings together your personal workspace, starred records, upcoming tasks, notes, projects, categories, saved AI plans, and automations, while the top bar keeps navigation, search, and notifications one click away.

What appears in the Navigation menu and on Home depends on your account type, workspace permissions, and site features. For a guided tour, see [Overview](/manual/overview) and [Quickstart](/manual/quickstart).

## Navigation menu and header controls

When signed in, clicking the brand logo and menu chevron (top left) opens the **Navigation menu** (keyboard navigation supports `ArrowUp`, `ArrowDown`, `Home`, and `End`). On signed-out public pages, clicking the logo links directly back to the homepage.

### Menu sections and visibility

| Item | Visibility | Notes |
| --- | --- | --- |
| **Home**, **My Page** | Signed-in users | **My Page** appears when your account has an attached personal page. |
| **Messages** | Managed accounts | Shows an unread indicator dot when new messages are waiting; hidden for public accounts and demo guests. |
| **Active Tasks** (`/tasks/index`) | Signed-in users | Lists all active tasks across accessible pages. |
| **Forms** | Users with Forms **View** | Opens the Forms directory. |
| **Users** | Users with Users access | Opens the Users directory. |
| **Analytics** | Administrators & Owner | Shown when Site Activity or AI Observability is enabled. |
| **Admin** | Administrators & Owner | Opens Site Settings, Imports, Backups, and Admin tools. |
| **Help** (`/help/`) & **Manual** | Signed-in users | Opens the reference directory or the guided User Manual. |
| **Account Settings** & **Sign out** | Signed-in users | **Account Settings** opens **My Page → Settings** (hidden for demo guests). |

### Header utilities (top right)

- **Search & Quick-Jump (`Ctrl/Cmd+K` or `/`)**: Focuses **Search...** from anywhere outside open dialogs and text inputs (including the Form Builder). Opening an empty search box shows **Recently viewed** items (up to 10) and permission-filtered **Go to** destinations; typing 1 character filters locally, and 2+ characters search accessible records and Help articles while keeping matching **Go to** destinations available (click **×** to clear; press `Escape` twice to close and blur; see [Searching Lagniappe](/help/search)).
- **Offline status**: Appears whenever you are disconnected, pending offline changes are waiting to sync, or a sync conflict needs attention (with a count badge for pending items or conflicts). Click it to open the **Offline & Sync** modal with per-item **Retry**, **Discard**, and **Open page** controls.
- **Notifications**: Shows your unread count badge, links to unread direct messages (`N new message(s)`), offers **Message a user** (when permitted) and **Clear all notifications** (clears ordinary notifications only, not unread messages), shows relative timestamps, dismisses ordinary notifications when you open them, supports deleting individual items, paginates with **Load older notifications**, and includes a **Notification email settings** footer shortcut.

## Home panels and shortcuts

Home organizes **My Page**, **Starred**, **Pages**, **Notes**, **Tasks**, **Projects**, and **Categories**, alongside **Manual**, **Plans & Reports** (for managed accounts with AI access), and **Automations** (for managed accounts with **Ask** or **Create** AI access). On a brand-new site, the Owner also sees a dismissible **Your Starter Workspace** welcome banner. Home lists support step-by-step **Previous** / **Next** pagination.

### Counts, expanding, and quick creation

- **Expand & create**: Section headers expand and collapse their lists, and an adjacent **+** button opens creation controls where permitted. Clicking an empty **Pages**, **Tasks**, **Projects**, or **Categories** panel automatically opens its creation form when you have permission.
- **My Page & Tasks**: **My Page** displays a count of all open personal and assigned tasks. **Tasks** offers **Overdue**, **Due Soon** (today through the next 7 days), and **No Due Date** tabs (10 tasks per page with **Previous** / **Next** paging and a `10+` badge when more pages exist), an **All Active Tasks →** link to `/tasks/index`, and **Undo** toasts after completing non-recurring tasks or snoozing.
- **Notes & Starred**: **Notes** shows the note count plus a **New note** unread dot, inline editing, and one-click promotion of text notes to a **Task**, **Page**, or **AI Plan**. **Starred** shows your total pinned count.

### Starred, Plans & Reports, and Automations

- **Starred shortcuts**: Star frequently visited pages, categories, projects, or files to pin them under **Home → Starred** (10 items per page). Deleted or newly inaccessible items stay visible as placeholders so you can still unstar them.
- **Plans & Reports**: Offers **+** (**Create a Plan** for **Create** tier, or **Ask AI** for **Ask** tier), **Active** (also surfacing Automation runs waiting for review), **Executed**, and **Answers** tabs with tab-wide **Delete all**, and **`Ctrl/Cmd+Enter`** submission.
- **Automations**: Launch saved AI prompts with their Play button, delete an automation directly from its card, or create new ones with **+**.

## Tabs, tables, and finding Help

- **Tabbed views**: Page, project, file, and admin views group panels into tabs and keep the active tab synced to `?tab=` in the URL bar. On narrow/mobile screens, use the **Toggle tabs** header button to switch tabs and **Table controls** for column visibility and sorting.
- **Index tables**: Tables support sorting, column filters, **Choose visible columns**, opt-in **Summary (`Σ`)** rows on Categories, Projects, and Expanded Task History, desktop **Expand to full width**, and inline cell editing (**Category actions → Edit table inline**, **Project → Tasks → Edit**, and **Active Tasks → Edit table**). See [Tables and Inline Editing](/help/tables) and [Inline Table Editing](/help/quick_tasks).
- **Finding Help Topics**: Open the full reference directory anytime from **Navigation menu → Help** (`/help/`), from **All help topics** inside any `?` help modal, or from the **Help Topics** breadcrumb on any Help article found via Search.
- **Saving and offline status**: Collaborative documents save automatically; forms and task metadata use explicit save controls. **Queued Sync** and **Pending sync** indicate changes stored safely in your browser until you reconnect, while a disabled **Server Offline** button means that action requires a live connection — see [Working Offline and Reconnecting](/help/offline).
