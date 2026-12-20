---
title: Personal Tasks
category: getting_started
keywords:
  - personal task
  - create personal task
  - new task
  - my page
  - view on my page
  - change due date
  - snooze
  - postpone
  - home tasks
  - due soon
  - undo
  - overdue
  - due within week
  - unscheduled
  - no due date
  - pending sync
  - offline
  - reminder
related:
  - tasks
  - quick_tasks
  - task_scheduling
  - task_history
  - notes
  - offline
  - page_info
  - navigation
  - permissions
---
Capture personal reminders directly on Home so they live on your personal My Page without cluttering shared workspace pages.

Tasks created from **Home → Tasks (+)** (or promoted from a Home text note via its **Task** chip) belong to **My Page**. Each one is an ordinary Lagniappe task — you can set a description and schedule right when creating it, or open it later to attach a form, files, or project links and view completion history. See [Tasks](/manual/tasks) for an introduction to tasks and recurrence.

## Creating and viewing tasks on Home

- **New Task composer**: Open **Home → Tasks (+)** to enter a **Name**, optional **Description**, and optional **Schedule** (one-time due date or repeating rule), then click **Create Personal Task**.
- **Tasks outside the active tab**: Creating a task that falls outside your currently selected tab (for example, an undated, overdue, or far-future task while viewing **Due Soon**, or a dated task while viewing **No Due Date**) shows a confirmation banner with a **View on My Page** link.
- **Two different Home badges**: The **Tasks** card badge reflects the active Home Tasks tab (showing `10+` when more than one page exists); the **My Page** row badge counts **all** incomplete tasks owned by or assigned to your user page (including undated and far-future tasks).

### Scope tabs in Home Tasks

Switch between three paginated views (10 tasks per page with **Previous** / **Next** controls; your selected tab is remembered per account in your browser and requires a live connection to switch). Use **All Active Tasks →** at the bottom of the panel to open the full `/tasks/index` table:

| Tab | What it shows |
| --- | --- |
| **Overdue** | Incomplete tasks you can view or are assigned to with a due date before today, oldest first, grouped under date headers (`Yesterday` or date). |
| **Due Soon** *(default)* | Incomplete tasks you can view or are assigned to due **today through the next 7 days**, grouped under date headers (`Today`, `Tomorrow`, or date) — including shared workspace tasks (`Page / Task Name`). |
| **No Due Date** | Incomplete tasks with no due date yet, most recently updated first. |

## Snoozing, completing, Undo, and working offline

- **Change due date (Home only)**: Use the snooze (**Change due date**) menu on any Home task to move it to **Tomorrow**, **This Week…** (remaining days through Sunday; hidden on Sunday), **Next Week…** (Monday–Friday), or **No Due Date** (clears the due date without deleting the task). Snoozing preserves the underlying recurrence anchor so repeating tasks stay on cadence — see [Task Due Dates and Schedules](/help/task_scheduling).
- **Undo toasts**: Completing a **non-recurring** task or changing/removing a due date on Home shows a temporary toast notification with an **Undo** button that reopens the task or restores its exact prior due date and snooze anchor (requires a live connection).
- **Skipped recurrences**: Repeating tasks with missed past occurrences display `(skipped once)`, `(skipped twice)`, or `(skipped N times)`.
- **Offline behavior**: **Create Personal Task** and Home task **completion checkboxes** both queue offline in your browser (**Pending sync** appears when the task matches your active scope, and checking off a pending offline task cancels its creation; if a synced task changed on the server before you reconnect, the queued completion is cancelled with a warning). Switching scope tabs, **Change due date**, and **Undo** require a live connection. Demo guests cannot create, complete, or postpone tasks.

## Shared work and My Page visibility

- Work tied to a shared subject belongs on that subject's own page so teammates with access see it in context; being assigned a task on a shared page surfaces it in your work without moving it onto **My Page**.
- **My Page visibility**: Your **My Page** is editable by you, but it is **not automatically hidden from everyone else** — application Administrators, the Site Owner, and anyone granted **Users** or matching group/category view access can view a user page unless an Administrator restricts it under **User settings → Restrict Access** (your own page shows **Settings** in place of the standard **Restrictions** button). See [Page and Form Restrictions](/help/restrictions).
