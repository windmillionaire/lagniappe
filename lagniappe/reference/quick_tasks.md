---
title: Inline Table Editing
category: tasks_and_collaboration
keywords:
  - quick tasks
  - edit table
  - edit table inline
  - done editing table
  - inline edit
  - keyboard navigation
  - shift+tab
  - active tasks
  - project
  - categories
  - checkbox
  - offline
  - enter tab escape
related:
  - tasks
  - tables
  - form_settings
  - offline
---
Inline table editing lets you update supported task and page cells directly inside Category, Project, and Active Tasks index tables without opening every record individually.

See [Tables and Inline Editing](/help/tables) for sorting, column filters, pagination, and column visibility controls.

## Where inline editing is available

- **Categories** (pages): Open **Category actions → Edit table inline** (desktop `sm+`, requires Category **Edit**).
- **Projects → Tasks** (tasks): Click the **Edit** (`Edit table`) toolbar button next to **Columns** (desktop `sm+`, requires Task **Edit**).
- **Active Tasks** (`/tasks/index`): Click the **Edit table** header button (available on desktop and mobile).
- While active, an **Editable** pill appears and the trigger switches to **Done** (**Done editing table** in Categories). On task tables, activating inline edit temporarily reveals the **Completed** column if hidden. Closing edit mode discards any uncommitted active cell edit while allowing already-submitted saves to finish.

## Keyboard controls and live checkboxes

- **Navigating and saving**: Click any editable cell to open it. Press **`Enter`** to save, **`Tab`** to save and advance forward, **`Shift+Tab`** to save and move backward across editable cells, or **`Escape`** to cancel and restore the previous value. Clicking another cell also attempts to save the active cell.
- **Single-click controls**: **Checkbox** form cells turn into immediate live checkboxes while edit mode is active; single-select **Select** and **Radio Group** cells save immediately upon choosing a value. Task **Completed** checkboxes work live at all times — even outside inline edit mode and on completed tasks (allowing you to uncheck and reopen them inline).
- **Feedback**: Successful edits close the cell, briefly flash a green confirmation checkmark (~1.2 seconds), update the column's sort value immediately, and recalculate any open **Summary (`Σ`)** row live. If validation or permissions reject an edit, the cell stays open with an error message below it.

## Exact editable vs. non-editable columns

### Editable inline

- **Built-in fields**: **Name** (empty page names are rejected), task **Due Date** (overwrites `due_date` directly without preserving `postponed_from`), and task **Completed**.
- **Form fields**: **Input** (all 6 subtypes: `Text`, `Phone Number`, `Number`, `Email`, `Date`, `Time`), **Checkbox**, **Select** (single and multi-select), and **Radio Group**.

### Not editable inline (open the full page or task instead)

- **Built-in fields**: `Description`, `Assigned To`, `Assigned By`, `Completed On`, `Completed By`, `Schedule`, `Page`, `Project`, `Model Task`, `Categories`, `Form`, `Files`, `Linked Pages`, `Status`, `Created`, `Modified`, and `Image`.
- **Form fields**: **Text** (`Textarea`), **Table**, **Link** (External and Internal), **Bookmark**, **Location**, **Signature**, **Document** (`html`), **Status**, and **Todo List**.

## Limits, conflicts, and offline behavior

- **Online only**: Inline cell edits and live table completion checkboxes **do not queue offline** — both require a live connection and return an error if disconnected (see [Working Offline and Reconnecting](/help/offline)).
- **Row locks and conflicts**: Read-only records, data cells on completed tasks (other than the `Completed` checkbox), and records paused during an active background form migration (`409`) cannot be edited inline. If the underlying form schema changed after the table loaded, Lagniappe rejects the edit and prompts you to reload the table first.
