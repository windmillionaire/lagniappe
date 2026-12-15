---
title: Category and Project Filters
category: pages_and_forms
keywords:
  - filters
  - filter bar
  - save filter
  - saved filter
  - share filter
  - conditions
  - comparator
  - clear filter
  - export csv
  - completed tasks
  - between
  - structured query
related:
  - search
  - tables
  - create_category
  - create_project
  - form_settings
---
Slice pages in a Category or tasks in a Project using live structured conditions that update results automatically as you build them.

Use the filter bar inside a Category or Project when you want exact answers — such as open or completed tasks assigned to someone, due dates in a range, or records matching non-text form values like numbers, selects, checkboxes, and dates that are not indexed in global Search. See [Search & Filters](/manual/search#filters) for a guided overview.

## Building, saving, sharing, and exporting filters

1. Open the Category or Project and click **+ Filter** (or select a saved preset from the **Filters** dropdown).
2. Pick a record field or form field, choose a comparator, and enter or pick a value. Each condition appears as a removable chip, and matching rows and the match count update automatically.
3. Combine as many chips as needed, remove individual chips, click **Clear** to reset, click **Export CSV** (appears whenever at least one filter chip is active) to download only the matching rows, or click **Save filter** to save the filter set for reuse (the button reads **Saved** when active chips match an existing preset).
- **Saved filter visibility and sharing**: Saved filters are **shared across the Category or Project** (not personal). All viewers see saved filters they have permission to run; saving or deleting saved filters requires **Edit** permission on the Category or Project. Every saved filter has a direct shareable URL (`/filters/FILTER_ID` → `?filter=FILTER_ID`), while unsaved ad-hoc chips are not encoded into the URL bar.

## Boolean logic and exact comparators

- **How chips combine**: Separate filter chips **always combine with logical AND** (even when two chips target the same field). Within a single multi-value list, Select, or entity-picker chip, selected options match with **OR** (match any). String comparisons are **case-insensitive**.
- **Comparators by field type**:
  - **Text / String**: `contains`, `matches` (exact match, case-insensitive).
  - **Date**: before, on or before (`≤`), on (`=`), after, on or after (`≥`), and inclusive **`Between`** (evaluated across full-day bounds in your timezone).
  - **Time**: before, at (`=`), after, and inclusive **`Between`**.
  - **Number**: less than, less than or equal (`≤`), equal (`=`), greater than, greater than or equal (`≥`), and inclusive **`Between`**.
  - **Boolean**: `completed` / `in progress`, `document` / `no document`, `image` / `no image`, `public` / `not public`, `signed` / `not signed`, `status` / `no status`, and `checked` / `not checked`.
  - **Select / Radio / Entity pickers**: Pick one or more options or records (matches any selected choice).

## Filterable fields, columns, and permissions

- **Category metadata fields**: **Name**, **Description**, **Categories**, **Document**, **Image**, **Public**, and **Modified**, plus fields from the category's default form and related Page Forms (adding a form chip unlocks its fields; removing the form chip automatically clears its dependent field chips).
- **Project metadata fields**: **Name**, **Categories** (the task's owning page categories), **Assigned To**, **Due Date**, **Completed**, **Signature**, and **Status**, plus each **Model Task** and its attached **Task Form**. **Important**: Unlike the unfiltered Project Tasks table (which shows only incomplete tasks), Project filters search **both open and completed tasks**.
- **Columns and permissions**: Hiding a column never removes a filter rule, and filtering on a non-default form or Model Task dynamically adds that form's columns to the column picker. Results only include records you are permitted to view (newly saved edits can take a moment to appear in cached filters), and AI tools can run equivalent read-only structured queries within your permissions.
