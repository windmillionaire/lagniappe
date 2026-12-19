---
title: Tables and Inline Editing
category: pages_and_forms
keywords:
  - table
  - tables
  - index table
  - inline edit
  - edit table inline
  - edit table
  - columns
  - choose visible columns
  - table controls
  - sort
  - column filter
  - pagination
  - export csv
  - expand table
  - summary row
  - aggregation
  - sum average median
  - signature thumbnail
  - checkbox
related:
  - quick_tasks
  - filters
  - task_history
  - create_category
  - create_project
  - search
---
Browse pages, tasks, forms, users, and task history in index tables with column sorting and filtering, customizable visible columns, opt-in summary rows, live completion checkboxes, pagination, and inline cell editing.

Index tables appear across **Categories** (pages), **Projects → Tasks** (tasks), **Active Tasks** (`/tasks/index`), **Forms** (`/forms/`), **Users** (`/users/`), and **Task History** (both inline and the full **Expanded Task History** view). See [Search & Filters](/manual/search#tables) for combining tables with live filtering, and [Inline Table Editing](/help/quick_tasks) for keyboard controls and which exact fields can be edited inline.

## Sorting, column filters, and cell display

### Column sort and filter bar

Clicking the sort/filter icon on a sortable column header opens a column control bar (with an explicit **`×`** close button so it stays open while you inspect rows) offering type-specific options:

| Control type | Options |
| --- | --- |
| **Reordering sorts** | `A → Z` / `Z → A` (text, **Link**, **Location**, **Email**, **Phone Number**), `Low → High` / `High → Low` (numbers), `Oldest → Newest` / `Newest → Oldest` (dates), or `Earliest → Latest` / `Latest → Earliest` (times). |
| **Boolean / presence filters** | `All` / `True` / `False` or `All` / `With` / `Without`. |
| **Categorical checkbox filters** | Multi-select checkboxes for **Select**, **Radio Group**, **Form**, **Model Task**, and **Groups** columns. |

### Behavior and rich columns

- **How sorting behaves**: Sorting runs client-side; if the table still has unloaded server pages, opening a sort control automatically loads all remaining rows first. Only **one** reordering sort is active at a time, while multiple categorical and boolean column filters stack together. Inline cell edits update sort values immediately without reloading. Column sort/filter choices persist in your browser's `sessionStorage` per view.
- **Rich column coverage**: Task tables can display **Page**, **Assigned By**, **Completed On**, **Completed By**, and **Created** alongside **Completed**, **Name**, **Status**, **Description**, **Due Date**, **Assigned To**, and **Modified**. **Signature** columns render compact thumbnails directly in cells.

## Opt-in Summary row (`Σ`)

Toggle the **`Σ`** (**Summary row**) header button on **Categories**, **`Σ Summary`** on **Projects → Tasks**, or **`Σ`** on **Expanded Task History** (where it opens by default and calculates across the entire active filtered window).

### Per-column calculations

Click **Calculate** in any column footer cell to choose an aggregation appropriate to that column's type (persisted per view in `localStorage`, recalculating live on inline edits, sorts, and filters, with a **Clear all summaries** shortcut when multiple columns are active):

| Column type | Aggregations |
| --- | --- |
| **All columns** | **Count all**, **Count values**, **Count empty**, **Percent empty**, **Percent not empty** (plus **Count unique** on text, categorical, and numeric columns) |
| **Numbers** | **Sum**, **Average**, **Median**, **Min**, **Max**, **Range** |
| **Checkboxes** | **Checked**, **Unchecked**, **Percent checked**, **Percent unchecked** |
| **Dates & Times** | **Earliest**, **Latest**, **Date range** / **Time range** (`Span`) |

> [!NOTE]
> **Partial-load scope**: On paginated Category and Project tables where more rows remain unloaded on the server, a **`N loaded`** badge notes that calculations cover currently loaded rows until you click **Load all**.

## Visible columns, pagination, and table controls

- **Column visibility**: Use **Choose visible columns** on desktop or **Table controls** on mobile in Categories, Active Tasks, Forms, Users, and Expanded Task History — or the **Columns** button on **Projects → Tasks** and inline **Task History**. Visible-column choices persist per view in your browser's `localStorage`. Non-default form columns become available in the picker whenever that form is selected in a filter or categorical column filter.
- **Pagination and layout**: Categories load **25** rows initially and fetch **100** rows per batch via **Load more** / **Load all**. Active Tasks and Projects paginate in batches of **25** (due-dated tasks first, then undated tasks). Standalone index tables also offer desktop **Expand to full width**, **Back to top**, and per-row **Delete** buttons (when permitted).
- **Exporting CSV**: Categories (**Category actions → Export CSV**), Projects (**Project actions → Export tasks CSV** and per-Model Task **Export tasks CSV**), and any active **Filter bar** (**Export CSV**) export table rows to CSV (Active Tasks does not have CSV export).

## Live checkboxes and inline editing

Task **Completed** checkboxes work immediately at all times (even outside inline edit mode) when you can edit the task, and remain clickable on completed tasks to reopen them. Live table checkboxes require a live connection.

### Where inline editing is available

| Surface | How to start |
| --- | --- |
| **Categories** | **Category actions → Edit table inline** (desktop `sm+`) |
| **Projects → Tasks** | **Edit** (`Edit table`) toolbar button next to **Columns** (desktop `sm+`) |
| **Active Tasks** (`/tasks/index`) | **Edit table** header button |

See [Inline Table Editing](/help/quick_tasks) for exact editable vs. non-editable column types, `Enter` / `Tab` / `Shift+Tab` / `Escape` navigation, conflicts, and offline limits.
