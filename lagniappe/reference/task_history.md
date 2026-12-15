---
title: Task Completion and History
category: tasks_and_collaboration
keywords:
  - task history
  - history
  - completion
  - undo
  - uncomplete
  - reopen
  - reopening
  - use last
  - view original submission
  - load the archived version
  - archived form
  - fill from latest history
  - fresh submission
  - attachments
  - files
related:
  - tasks
  - task_scheduling
  - form_element_changes
---
Task history keeps an immutable audit trail of completed submissions whenever a task is reopened, auto-reopened on schedule, or combined, preserving answers, form generation, timestamps, who completed it, and attachments.

Even if a Task Form is later edited or deleted, historical completions remain faithful to how the task was actually answered at the time. Completed tasks cannot be edited in place — reopen them first. See [Tasks](/manual/tasks#history).

## Completing, archived forms, and original submissions

- **When history rows are recorded**: Completing a one-time task (or a scheduled task whose next due date is more than 7 days away) locks the original submission on the task itself without creating a separate `TaskHistory` row yet. A `TaskHistory` snapshot is recorded upon **reopening**, immediately when completing a scheduled task due again within 7 days, or via **Combine with Task**.
- **Deleted forms**: If a completed task's live form was later deleted, a banner states *"This submission's form has been deleted."* and offers **Load the archived version** (or displays the preserved raw JSON answers if an archived definition is unavailable).
- **Modified forms (`View Original Submission`)**: If a Task Form undergoes field conversions after a task is completed, the live completed submission updates while preserving the pre-change completion snapshot. Editors see **View Original Submission** to inspect the exact original answers read-only (inspecting an original or archived view never saves changes).

## Reopening a task and reusing previous answers (`Use last`)

- **What reopening clears and keeps**: Reopening archives the finished run and prepares a **fresh submission** by clearing form answers, checklist items, submission assets (such as signatures, copied into the history snapshot), and **live task `File` attachments** (moved into the history snapshot while keeping file links viewable from history). The task retains its form, assignee, schedule, and page/project links. **Manual reopening** also clears `due_date`, whereas automatic schedule-driven reopening sets the next scheduled due date.
- **Choosing which version to archive on manual reopen**: When a completed task's form was converted after completion, the **When Reopened** radio options (**Archive original submission** vs. **Archive modified submission**) stay hidden until an editor clicks **View Original Submission** (which reveals them with **Archive original submission** selected). Reopening without viewing the original — or reopening from an index table — archives the modified submission. Automatic schedule-driven reopening always archives the **original** completion submission.
- **Reusing earlier answers (`Use last`)**: Earlier answers never prefill automatically on a reopened run. On any **empty** editable field inside an open task form (not inline table cells), click **`Use last`** (tooltip: *Fill from latest history*) to copy that field's value from the **single latest** `TaskHistory` entry on the **same form**, then review and save or complete as usual.
  - **Exclusions and behavior**: **Document** (`html`), **Signature**, and **Status** fields do not support `Use last`; **Todo List** fields restore previous checklist items with all checkboxes reset to **unchecked**; fields that underwent incompatible or AI-only conversions report an error cleanly without altering history.

## Viewing the History panel

- Once a task has at least one archived completion, a **History** chip appears on the task.
- History displays **10 completions per page** (newest-first), grouped into separate tables per **Form generation** with a **Columns** (`Choose visible columns`) control on each table.
- Individual history entries are **immutable** and cannot be deleted or pruned in the UI; they are removed only if the parent Task or Page is deleted.
