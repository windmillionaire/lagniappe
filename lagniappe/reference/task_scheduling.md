---
title: Task Due Dates and Schedules
category: tasks_and_collaboration
keywords:
  - due date
  - schedule
  - recurrence
  - repeating task
  - none
  - completion
  - periodic
  - skipped
  - timezone
  - postpone
  - snooze
  - change due date
  - midnight
  - calendar rule
  - ai
related:
  - tasks
  - personal_task
  - task_history
---
Set one-time due dates or repeating schedules on any task — all dates, skipped-occurrence checks, and reopenings follow your browser-detected timezone.

Open a task's **Schedule** detail chip (or the **Schedule** control inside Home's **New Task** composer) to set a **Due Date** using the date picker or the **Today**, **Tomorrow**, **Next week** (+7 days), and **Clear** shortcuts, configure **Repeat**, and click **Save Schedule**. Lagniappe automatically detects your browser's timezone (`Intl.DateTimeFormat`, falling back to `UTC` if unsynced — there is no manual timezone picker in User Settings). See [Tasks](/manual/tasks#scheduling).

## Repeating schedule modes (`Repeat`)

- **None**: One-time due date with no automatic reopening.
- **Completion**: Repeats a chosen **Every** interval (minimum `1`) of **Days**, **Weeks**, **Months**, or **Years** after the date you complete the task. Uses interval clamping at month ends (for example, Jan 31 + 1 month becomes Feb 28/29).
- **Schedule**: Repeats on fixed calendar dates.
    - **Daily** and **Weekly** (choose specific `Mon`–`Sun` days) work on every installation without AI.
    - **Monthly** (**When each month?**) and **Yearly** (**When each year?**) interpret natural-language phrases with AI when you save and require site AI enabled plus **Create** AI access (hidden otherwise).
    - Calendar rules follow real calendar dates: the 31st skips shorter months, and Feb 29 waits for a leap year.
- **Periodic** *(requires site AI enabled + **Create** AI access; hidden otherwise)*: Enter a **Start Date** and describe **How often does it repeat?** in plain English. Sets the task's initial due date to **Start Date**, anchors all future intervals to **Start Date** (not completion date), and uses end-of-month clamping.

## Saved chips, skipped runs, and automatic reopening

- **How saved schedules display**: Saved tasks display two separate chips — a **due date** chip (with `(skipped once)`, `(skipped twice)`, or `(skipped N times)` if overdue on a **Schedule** or **Periodic** rule, since overdue completions skip past missed dates) and a **schedule** chip (showing the interval after completion, `daily`, `weekly`, or your saved phrase).
- **Clearing or manually reopening**: Clearing a schedule cancels any pending midnight auto-reopen. Manually reopening a completed task also cancels pending auto-reopen and **clears its due date** (unlike automatic reopening, which sets the next scheduled due date).

### When automatic reopening happens

| Next due date | Reopening behavior |
| --- | --- |
| **Within 7 days** | Completing the task **reopens it immediately** with the next due date set and archives the finished run in [Task Completion and History](/help/task_history). |
| **More than 7 days away** | The task stays marked complete until an automatic background reopen runs at **next local midnight (`00:00` tomorrow)** in your timezone. |

## Postponing vs. changing due dates

- **Home `Change due date` (snooze)**: Available **only on Home** (requires a live connection) with **Tomorrow**, **This Week…** (remaining days through Sunday; hidden on Sunday), **Next Week…** (Monday–Friday), and **No Due Date**. Snoozing preserves the original due date internally (`postponed_from`) so **Schedule** and **Periodic** tasks stay on their original cadence when completed, and shows a temporary **Undo** toast to restore the prior due date and anchor if needed.
- **Direct due-date edits**: Editing **Due Date** inside a task's **Schedule** chip or via inline table editing on **Active Tasks** or **Projects** overwrites `due_date` directly *without* `postponed_from`, which shifts the recurrence anchor for **Schedule** and **Periodic** tasks.
