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
  - expanded task history
  - charts
  - trendline
  - moving average
  - compare
  - correlation
  - scatter
  - lag
  - shade by
  - goal line
  - streaks
  - summary row
  - attachments
  - files
related:
  - tasks
  - task_scheduling
  - tables
  - form_element_changes
---
Task history keeps an immutable audit trail of completed submissions whenever a task is reopened, auto-reopened on schedule, or combined — with an inline History panel plus a full-page Expanded Task History view with summary calculations and interactive SVG charts.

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

## Viewing the History panel and Expanded Task History

- **Inline History panel**: Once a task has at least one archived completion (or an active completion ready to inspect), a **History** chip appears on the task. The inline panel displays **10 completions per page** (newest-first), grouped per **Form generation** with a **Columns** control on each table, and offers an **`Expand (N)`** button to open the dedicated full-page **Expanded Task History** view (`/tasks/TASK_ID/history/view`).
- **Expanded Task History view**: Loads up to **2,000** recent completions (including an active live completion labeled **`Current`**) into one unified, filterable table:
  - **Unified columns across form versions**: Compatible fields that keep the same type across form generations merge into one column (using the latest label), while incompatible type conversions remain separate with `(vN)` generation suffixes. Built-in columns include **Completed**, **Completed By**, **Name**, **Description**, and **Files**; column selections persist per task in `localStorage`.
  - **Filtering, paging, and inspection**: Filter with **`30d`**, **`90d`**, **`1y`**, or **`All`** presets, custom **From date** / **To date** pickers, live **`Filter completions…`** search, and per-column sorting/filtering. Page through **`50`**, **`100`**, or **`250`** rows per page, use **Expand to full width**, and click any row to open a read-only **Completion** detail modal showing full metadata, attachments, and form answers.
  - **Summary row (`Σ`)**: Open by default on Expanded Task History and always calculated across the **entire active filtered window** (even when paginated) — see [Tables and Inline Editing](/help/tables).
- **History Charts & Trendlines (`Charts`)**: Click **Charts** in the Expanded Task History header to open interactive, zero-dependency SVG charts that stay synced to your active date range, search, and column filters (preferences persist per task):
  - **Numeric** & **Time-of-Day** line charts: Group as **`Raw`**, **`Weekly`**, or **`Monthly`** (**`Avg`** or **`Sum`** for numbers), toggle linear **`Trendline`** (with `R²`), **`7d avg`**, and **`30d avg`** calendar moving averages (Raw mode), set a per-metric **`Goal`** reference line (on numeric fields), view subtle form-generation dividers when a form evolved across versions, scrub or keyboard-navigate points, and click any raw point to open that completion's detail modal.
  - **Compare & Correlations (`Compare`)**: On numeric or time-of-day charts, pick a second field to render **Stacked** synced panels sharing one time axis and linked crosshair (or switch to an X-vs-Y **Scatter** plot with OLS **Best fit** line when both fields are numeric/time). Toggle entry alignment (**`B leads`**, **`Same`**, **`A leads`**) for ±1 entry/bucket lag, with adaptive KPIs showing Pearson **`r`** (numeric/time pairs), **True vs. False** averages and delta (boolean), or **Highest / Lowest** group averages (categorical).
  - **Shade by (`Shade by`)**: Overlay a categorical, boolean, author, or form-version dimension as background phase **`Bands`**, colored & shaped **`Points`** (Raw mode), or split **`Lines`** on solo charts, as synchronized background phase bands behind **Stacked** panels, as category-colored dots on **Scatter** plots, or as stacked bars on **Completion cadence**. Click any category in the legend to solo it without altering table filters.
  - **Boolean** rate & streaks: **`Auto`**, **`Weekly`**, or **`Monthly`** completion-rate bars with **Current Streak**, **Longest Streak**, and overall average line.
  - **Categorical** distribution: Switch between **`Total`** horizontal frequency bars (top 9 categories plus **Other**) and **`Weekly`** or **`Monthly`** stacked bars over time with click-to-solo legends.
  - **Completion cadence**: **`Auto`**, **`Weekly`**, or **`Monthly`** completion count bars (optionally stacked via **Shade by**) with average, peak, and active span KPIs.
- **Immutability**: Individual history entries are **immutable** and cannot be deleted or pruned in the UI; they are removed only if the parent Task or Page is deleted.
