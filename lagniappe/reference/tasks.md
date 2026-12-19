---
title: Tasks
category: tasks_and_collaboration
keywords:
  - tasks
  - add task
  - active tasks
  - checklist
  - assign task
  - assignee
  - complete task
  - completed tasks
  - change form
  - detach form
  - rename
  - move to page
  - combine with task
  - delete task
  - task actions
  - reopen task
  - attachments
related:
  - task_scheduling
  - task_history
  - model_tasks
  - quick_tasks
  - permissions
  - personal_task
  - user_settings
---
Track actionable work on any Page — complete with descriptions, due dates, repeating schedules, Task Forms, assignees, file attachments, Project links, and completion history.

Create tasks directly on the page they belong to (or capture personal reminders on **Home** for **My Page**), and view all open tasks across your workspace under **Navigation menu → Active Tasks** (`/tasks/index`). See [Tasks](/manual/tasks) for a walkthrough.

## Adding tasks and saving metadata vs. forms

- **Quick add and detail chips**: On a page's **Tasks** tab, type into **add a task...** and click **Add** (requires a live connection). Click a task without a form to toggle its **+** (**Add task details**) chip tray for **Description**, **Schedule**, **Form** (requires Forms **View**), **Project** (managed users with Projects access — picking a Model Task automatically attaches its Task Form), **Assignee** (when eligible recipients exist), and **File** (managed users only). Finished work moves into the collapsible **Completed Tasks** section below.
- **How task form edits save**: The **Saved** / **Save** / **Saving…** pill and **Update** button apply **only to attached Task Form fields** (and queue offline as **Queued Sync**).
- **How metadata chips save**: Chips save independently inside their own drawers — **Project**, **Form**, **Assignee**, and **File** save **immediately** upon selection or upload; **Description** uses **Save Description** (`Ctrl/Cmd+Enter`); **Schedule** uses **Save Schedule**; and **Rename** uses inline renaming (via **Task actions → Rename** or double-clicking the task title).

## Completing, reopening, and Task actions

- **Completing**: Click the completion checkbox on the page task list or in an index table (**Completed** column). If the task's **TaskForm** is currently open, open form edits save first before completing; if closed, only completion toggles; **any open metadata chip drawer closes without saving**. Only **visible** required fields block completion (along with active form migrations or mismatched form generations).
- **Reopening**: Completed tasks cannot be edited in place — uncheck the checkbox to reopen (or use the AI `reopen_task` plan action). Reopening archives the submission to history, clears answers and live file attachments, and prepares a fresh run; see [Task Completion and History](/help/task_history) for the inline History panel, **Expanded Task History**, and **Charts**. On Home, completing a non-recurring task or changing a due date shows an **Undo** toast — see [Personal Tasks](/help/personal_task).
- **Task actions (`⋯` next to the task title)**:
  - **Rename**: Rename an open editable task.
  - **Share via Message**: Open the message composer with a verified link to this task pre-checked (for eligible managed teammates).
  - **Change Form** *(shown only when a form is already attached, the task is open, and you have Forms **View**)*: Opens the Form chip with a **Detach** option. Changing or detaching does not immediately erase prior answers (stale answers can block completion until resaved), and switching to a restricted form that the current assignee cannot access is rejected.
  - **Move to Page**: Moves the task to another page where you also hold **Edit** permission (can quick-create a destination page when permitted), updating page restrictions and task-owned file ancestry.
  - **Combine with Task** *(requires **Delete** permission)*: Merges two or more tasks owned by the **same page** with the **same Model Task** (or both unlinked). The most recently completed task (or most recently modified, if none are completed) survives; the other tasks and all their history become `TaskHistory` records under the survivor, and their files reassign to the survivor for history viewing without becoming current attachments.
  - **Delete** *(requires **Delete** permission)*: Permanently deletes the task, all its `TaskHistory` entries, and all task-owned attached files.

## Permissions and assignments

- Anyone holding **Edit** permission on the originating page gets both **Edit** and **Delete** on its tasks (subject to page and form [Page and Form Restrictions](/help/restrictions)).
- **Assigning a task**: Managed users can always assign tasks to themselves and to eligible teammates (public accounts and demo guests cannot assign or be assigned; assigning a user who fails the task's page/form restrictions is rejected). An assignee without Page **Edit** gets **View** and **Edit** (not **Delete** or Combine) on the task, and opening the task renders it inside their own **My Page** so unrelated content on the origin page stays hidden. When an assignee completes an assigned task, the user who assigned it receives a task completion notification. Application Administrators and the Site Owner must enable **Assign tasks to me** under [User Settings](/help/user_settings) before managed users can assign tasks to them.
