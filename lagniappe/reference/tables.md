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
  - checkbox
related:
  - quick_tasks
  - filters
  - create_category
  - create_project
  - search
---
Browse pages, tasks, forms, users, and task history in index tables with column sorting and filtering, customizable visible columns, live completion checkboxes, pagination, and inline cell editing.

Index tables appear across **Categories** (pages), **Projects → Tasks** (tasks), **Active Tasks** (`/tasks/index`), **Forms** (`/forms/`), **Users** (`/users/`), and **Task History**. See [Search & Filters](/manual/search#tables) for combining tables with live filtering, and [Inline Table Editing](/help/quick_tasks) for keyboard controls and which exact fields can be edited inline.

## Sorting and column filters

- **Column sort and filter bar**: Clicking the sort/filter icon on a sortable column header opens a column control bar offering type-specific options:
  - **Reordering sorts**: `A → Z` / `Z → A` (text), `Low → High` / `High → Low` (numbers), `Oldest → Newest` / `Newest → Oldest` (dates), or `Earliest → Latest` / `Latest → Earliest` (times).
  - **Boolean / presence filters**: `All` / `True` / `False` or `All` / `With` / `Without`.
  - **Categorical checkbox filters**: Multi-select checkboxes for **Select**, **Radio Group**, **Form**, **Model Task**, and **Groups** columns.
- **How sorting behaves**: Sorting runs client-side; if the table still has unloaded server pages, opening a sort control automatically loads all remaining rows first. Only **one** reordering sort is active at a time, while multiple categorical and boolean column filters stack together. Column sort/filter choices persist in your browser's `sessionStorage` per view.

## Visible columns, pagination, and table controls

- **Column visibility**: Use **Choose visible columns** on desktop or **Table controls** on mobile in Categories, Active Tasks, Forms, and Users — or the **Columns** button on **Projects → Tasks** and **Task History**. Visible-column choices persist per view in your browser's `localStorage`. Non-default form columns become available in the picker whenever that form is selected in a filter or categorical column filter.
- **Pagination and layout**: Categories load **25** rows initially and fetch **100** rows per batch via **Load more** / **Load all**. Active Tasks and Projects paginate in batches of **25** (due-dated tasks first, then undated tasks). Standalone index tables also offer desktop **Expand to full width**, **Back to top**, and per-row **Delete** buttons (when permitted).
- **Exporting CSV**: Categories (**Category actions → Export CSV**), Projects (**Project actions → Export tasks CSV** and per-Model Task **Export tasks CSV**), and any active **Filter bar** (**Export CSV**) export table rows to CSV (Active Tasks does not have CSV export).

## Live checkboxes and inline editing

- **Live completion checkboxes**: Task **Completed** checkboxes work immediately at all times (even outside inline edit mode) when you can edit the task, and remain clickable on completed tasks to reopen them. Live table checkboxes require a live connection.
- **Where inline editing is available**:
  - **Categories**: **Category actions → Edit table inline** (desktop `sm+`).
  - **Projects → Tasks**: **Edit** (`Edit table`) toolbar button next to **Columns** (desktop `sm+`).
  - **Active Tasks** (`/tasks/index`): **Edit table** header button.
- See [Inline Table Editing](/help/quick_tasks) for exact editable vs. non-editable column types, `Enter` / `Tab` / `Shift+Tab` / `Escape` navigation, conflicts, and offline limits.
