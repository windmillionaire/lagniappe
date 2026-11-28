# Task Index — Code-First Inspection Checklist

- **Slug:** `task-index`
- **Routes:** `/tasks/index` (`tasks.task_index`), `/tasks/rows`, `/tasks/<key>`, `/tasks/<key>/patch`, `/tasks/<key>/delete`, `/tasks/<key>/history`, `/tasks/<key>/completion-details`, `/tasks/<key>/update`, `/projects/<key>/status/<task_key>`, `/filters/<key>`, `/l/delete/<key>` (`lagniappe/web/routes/tasks/main.py`, `lagniappe/web/routes/tasks/attachments.py`, `lagniappe/web/routes/projects/tasks.py`, `lagniappe/web/routes/filters/main.py`, `lagniappe/web/routes/home/site.py`)
- **Templates:** `tasks/index.html`, `tasks/history.html`, `delete/task.html` (plus shared `layouts/base.html`, `layouts/delete.html`, `table.html`, `cell.html`, `filters.html`, `controls.html`, `badge.html`, `common.html`)
- **TypeScript Modules:** `src/script/widgets/taskHistory.ts`, `src/script/widgets/taskForm.ts`, `src/script/widgets/taskSettings.ts`, `src/script/widgets/taskChips.ts` (and runtime index table/filter scripts `src/script/views/base/index.ts`, `src/script/widgets/tables/{indexTable,editor,sorting,visibility,visibilityState,mobileControls}.ts`, `src/script/shared/modal.ts`)
- **Fixture URLs:**
  - `task_index` (`fixtures.json`): `http://127.0.0.1:5050/tasks` (**Note:** Flask `tasks.task_index` is mounted at `http://127.0.0.1:5050/tasks/index` via `blueprints.py:L45` + `tasks/main.py:L68`; `/tasks` without `/index` does not match a route!)
  - Filtered task-index views (render `tasks/index.html` with `filtered=filter`): `/projects/<project_review_key>/status/<model_task_key>?completed=false` (e.g., from `project_review` `In Progress` / `Completed` middle-click) and `/filters/<project_filter_key>`
  - Task fixtures (`fixtures.json`):
    - `overdue_populated` (assigned to `editor`): `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDk-8WvCgw`
    - `due_today_assigned` (assigned to `creator`): `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEw4KpCww`
    - `upcoming`: `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIC4zrqHCww`
    - `undated_long_name`: `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEuLGlCww`
    - `completed` (assigned to `editor`, `completed=True`): `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICknPK0CQw`
    - `empty_form`: `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDkh5ixCQw`
    - `personal_editor` (on `editor` user page, unassigned): `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEkdaMCAw`
    - `disposable`: `http://127.0.0.1:5050/tasks/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE34-uCQw`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Deferred task form autofill / AI schedule execution when drilling into linked tasks (`/tasks/<key>`) and GCS direct upload (`tasks/<key>/upload-file/direct-upload`) require Task Queue / AI provider / GCS in production.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Route path mismatch (`/tasks` vs `/tasks/index`):** `fixtures.json` & `manifest.json` list `/tasks`, whereas `tasks/main.py:L68` + `blueprints.py:L45` register `@tasks.route("/index")` -> `/tasks/index` (used by `nav.html:L158` and `home/directory.html:L15`). Verify `/tasks/index` (and note if `/tasks` returns 404).
> - [ ] **Active Tasks scope (`index.py:L115`, `database/get.py:L482-535`):** `/tasks/index` ONLY queries **incomplete** (`completed=False`) tasks where `assigned_to == current_user.page`. Thus `viewer`, `admin`, and `owner` see the empty state unless tasks are assigned to them; `editor` sees `overdue_populated`; `creator` sees `due_today_assigned` (`completed` and unassigned `personal_editor` do not appear on `/tasks/index`). To inspect all states (`upcoming`, `undated_long_name`, `completed`, `empty_form`) inside `tasks/index.html`, also test `/projects/<key>/status/<model_task_key>?completed=false` (and `completed=true`) or a saved Project `/filters/<key>`!
> - [ ] **Assignee `EDIT` vs `DELETE` asymmetry for `viewer` (`task.py:L232-241`):** If a shared task is assigned to `viewer`, `task.allowed(Action.EDIT)` returns `True` (so `Completed` checkbox IS editable via `PATCH /tasks/<key>/patch` at `cell.html:L116`), while `task.allowed(Action.DELETE)` returns `False` (desktop `td[data-column="delete"]` is empty at `table.html:L125`), **AND** `tasks/index.html:L25` hides the desktop `Edit table` button because `Resource.TASKS.allowed(Action.EDIT)` is False for `viewer`.
> - [ ] **Mobile row delete leak (`cell.html:L80-85`):** Inside `td[data-column="name"]`, `cell.html:L80-85` renders `<span class="sm:hidden">{{ delete(...) }}</span>` WITHOUT `entity.allowed(Action.DELETE)` — exposing a dead `403` trashcan button on mobile cards for `viewer` on any shared task row (both `/tasks/index` when assigned and filtered `/projects/<key>/status/<task_key>` views).
> - [ ] **Two-stream pagination (`index.py:L94-186`):** `TaskIndex` paginates due-dated tasks first (`order("due_date")`), then switches via `tr[lp-load][data-route*="undated=1"]` (`index.ts:L93-102`) to undated tasks (`order("-modified")`).
> - [ ] **Temporary `completed` column reveal (`editor.ts:L784-787`):** When `TableEditor` turns ON in `task` tables, `_syncCompletedColumn(true)` temporarily unhides the `Completed` column via `TableVisibilityState.setTemporaryVisible("completed", true)` even if hidden in `localStorage`.
> - [ ] **Note on mapped Task widgets (`taskHistory.ts`, `taskForm.ts`, `taskSettings.ts`, `taskChips.ts`, `tasks/history.html`):** These are rendered inside the Page view when clicking through a task row (`/tasks/<key>` -> `pages/page.html` with `focus_task=task`), rather than inline inside `tasks/index.html`.

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] `/tasks/index` is accessible (`@logged_in` at `tasks/main.py:L69`), showing `Active Tasks` header (`tasks/index.html:L16`) and `Table controls` mobile button (`tasks/index.html:L19-24`)
- [ ] **MUST NOT appear in header `[data-role="actions"]` (`tasks/index.html:L25-32`):** Desktop `Edit table` button (`button[lp-show="table:TableEditor"]`), gated on `Resource.TASKS.allowed(Action.EDIT)` (`MODELS=VIEW` is False)
- [ ] **Filtered view gate (`/projects/<project_review_key>/status/<model_task_key>?completed=false`):** `tasks/index.html:L10-17` shows Project name link (`href="/projects/<key>?tab=filters"`) and `filtered_conditions` badges (`tasks/index.html:L61`); **MUST NOT** show `Edit table` button; `td[data-column="completed"]` renders read-only `boolean_icon` (`cell.html:L128`) rather than `<input type="checkbox">` (`cell.html:L116`), `td[data-editable="true"]` MUST NOT appear on any cell, and desktop `td[data-column="delete"]` (`table.html:L125`) MUST be empty
- [ ] **Assigned shared task vs unassigned (if a shared task is assigned to `viewer`):** `task.allowed(Action.EDIT)` is True (`task.py:L236-241`) so `Completed` checkbox is interactive, while `task.allowed(Action.DELETE)` is False so desktop `td[data-column="delete"]` stays empty; **watch for `cell.html:L80-85` mobile delete leak** on `390×844`!
- [ ] **Top Navbar (`nav.html`):** AI trigger **MUST NOT** appear (`AI=NONE`); `Admin` and `Analytics` **MUST NOT** appear in workspace `nav_menu()` (`nav.html:L183-200`)

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop & Mobile)* Empty `/tasks/index` state (when no incomplete tasks are assigned to `viewer`): `EntityIndex._scheduleTableLoading` clears loading row and shows `"No tasks created yet"` (`table.html:L14-22`, `indexTable.ts:L225-242`)
- [ ] *(Desktop)* On populated task table (filtered view `/projects/<key>/status/<task_key>?completed=false` & `completed=true`):
  - Default columns (`Completed`, `Name`, `Due Date`, `Modified` per `TaskTable` at `properties/index.py:L26-40`) display cleanly with parent page name `/` task name formatting (`common.html:L51-64`)
  - Due date color coding (`cell.html:L99-106`): overdue dates (`overdue_populated`) render in `text-delete-default`, due today (`due_today_assigned`) in `text-note-default`, future (`upcoming`) in `text-saved-default`, undated (`undated_long_name`) empty
  - `TableVisibility` (`th[data-column="selector"] button`): toggles `Completed`, `Name`, `Status`, `Description`, `Due Date`, `Assigned To`, `Modified` (and any attached form `ColumnMixin` fields in `FilterTable`!), persisting in `localStorage` (`columns-<hash>`)
  - `TableSorting` (`sorting.ts:L84-386`): `Completed` (`All/True/False`), `Name` (`A → Z`/`Z → A`), `Status` (`All/With/Without`), `Due Date` (`Oldest → Newest`/`Newest → Oldest`), `Assigned To` (categorical user checkboxes, disabled if no rows have assignee), `Modified` (`Oldest → Newest`/`Newest → Oldest`); clicking active sort filter icon clears sort; persists in `sessionStorage` (`sorts-<hash>`)
- [ ] *(Desktop & Mobile)* Clicking a task row (`lp-link` at `core.ts:L770-777`) navigates to `/tasks/<key>` (landing on the parent Page with that task focused/expanded; note `tasks/main.py:L115-118` falls back to assignee's own user page if parent page is inaccessible)
- [ ] *(Mobile)* `Table controls` button (`button[lp-show="table:MobileTableControls"]`) toggles `#mobile-controls` (`table.html:L134-163`) with `COLUMN | SORT | SHOW` header, active sort pill (`[data-role="sort-status"]`), inline sort panels (`div.table-sort-panel`), and column visibility toggles; rows stack into mobile task cards (`tables.css:L419-488`) with `td[data-column="name"]` as header

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Long task name (`undated_long_name`: `[Review] Task — Undated Active & Very Long Name to Test Active Tasks Table Wrapping Across Desktop and Mobile`) wraps cleanly inside `td[data-column="name"]` (`tables.css:L364-373, 461-474`) without colliding with `Due Date` or `Modified` on desktop (`1280×800`) or overflowing mobile cards (`390×844`)
- [ ] Zero horizontal overflow on mobile (`390×844`); `#mobile-controls .action-icon-button` touch targets are `36×36px` (`buttons.css:L160-163`)
- [ ] `Completed` boolean icons (`check` / `x`) and `TableVisibility` / `#mobile-controls` checkboxes have crisp contrast and `aria-label`s
- [ ] Zero console errors or failed network requests

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Populated `/tasks/index`:** `overdue_populated` (`assigned_to=editor_page`) loads on `/tasks/index` (`completed` is excluded because `completed=True`; `personal_editor` is excluded because `assigned_to=None`)
- [ ] **Newly unlocked `Edit table` button (`tasks/index.html:L25-32`):** Desktop header `[data-role="actions"]` displays `button[lp-show="table:TableEditor"]` (`styles.nav.desktopButton`, hidden `<640px` via `navigation.css:L192-194`)
- [ ] **Newly unlocked inline editable cells (`column.py:L61-66`, `task_dates.py:L53, 85, 149`):** On incomplete tasks, `Completed`, `Name`, and `Due Date` carry `data-editable="true"`; on completed tasks (inspect via `/projects/<key>/status/<model_task_key>?completed=true`), ONLY `Completed` carries `data-editable="true"` (`ColumnMixin.editable` disables `Name` and `Due Date` when `_entity_is_completed` is True!)
- [ ] **Task Delete button (`table.html:L125`, `task.py:L232-235`):** Verify that because `task.py:L233` maps `Action.DELETE` on a `Task` to `page.allowed(Action.EDIT)`, `editor` sees the delete trashcan on `overdue_populated` (and on filtered project tasks where `editor` can edit the parent page) and `/l/delete/<task_key>` opens `delete/task.html`
- [ ] **MUST NOT appear:**
  - `TableEditor` button on mobile (`390×844` — `navigation.css:L192-194` hides `.desktop` <=640px)
  - `Admin` and `Analytics` in `nav.html` (`nav.html:L183-200`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Direct `Completed` checkbox toggle (`cell.html:L116-127`, `indexTable.ts:L70-157`): clicking checkbox on `overdue_populated` (or an incomplete filtered task) sends `PATCH /tasks/<key>/patch` (`schema_id="completed"`), shows `saving` (`bg-note-bg`, `aria-busy="true"`, disabled) → `saved` (`bg-project-bg` for 1.2s), updates `aria-label` (`Mark ... incomplete` / `complete`), and refreshes `TableSorting`; unchecking/checking handles errors cleanly with rollback + `[role="alert"]`
- [ ] *(Desktop)* `TableEditor` inline editing (`editor.ts`):
  - Clicking `Edit table` transforms button to `✓ Done` (`data-editing="true"`, `tables.css:L121-146`), inserts `<span data-role="table-edit-status">Editable</span>` before it, reveals `Completed` column temporarily if hidden (`editor.ts:L784-787`), and dims non-editable cells (`Status`, `Description`, `Assigned To`, `Modified` at `opacity: 0.55`)
  - Clicking `Name` cell (`td[data-column="name"][data-editable="true"]`) opens inline text input; `Enter` or `Tab` saves via `PATCH /tasks/<key>/patch`, updates cell with green checkmark flash (`1200ms`), and `Tab`/`Shift+Tab` moves to next/previous editable cell (`Due Date`); `Escape` cancels cleanly without saving
  - Clicking `Due Date` cell (`td[data-column="due_date"][data-editable="true"]`) opens Lagniappe date input; updating date refreshes due-date color (`text-delete-default` vs `text-note-default` vs `text-saved-default`)
  - Clicking `Done` exits edit mode, restores original `Edit table` icon, removes `Editable` pill, and re-hides `Completed` if it was temporarily revealed
- [ ] *(Desktop & Mobile)* Clicking through `overdue_populated` to `/tasks/<key>` (landing on `page_all_fields_populated` with task expanded) verifies `TaskForm` (`taskForm.ts`), `TaskChips` (`taskChips.ts`), `TaskSettings` (`taskSettings.ts`), and `TaskHistory` (`tasks/history.html`, `taskHistory.ts` on recurring/completed tasks) work cleanly at `EDIT` tier

### 2C. Consistency, Visual Polish & A11y
- [ ] `TableEditor` inline inputs (`Name`, `Due Date`) align cleanly inside table cells without row height jumps or clipping of parent-page `/` task-name prefix on save
- [ ] Completed task row checkbox remains crisp and accessible; disabled non-editable cells on completed tasks clearly appear dimmed in `TableEditor` mode (`opacity: 0.55`)

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Populated `/tasks/index`:** `due_today_assigned` (`assigned_to=creator_page`) loads on `/tasks/index` with `Today` date formatted in `text-note-default` (`cell.html:L104-105`) *(Displayed `Nov 26` in amber `text-note-default` on 2026-11-27 UTC.)*
- [ ] All `editor` capabilities appear (`Edit table` desktop toggle, inline `Name` / `Due Date` editing, direct `Completed` checkbox, row delete trashcan)
- [ ] **MUST NOT appear:** `Admin` and `Analytics` in top navbar `nav_menu()` (`nav.html:L183-200`)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* `Delete Task` modal (`delete/task.html:L1-15`, `layouts/delete.html`):
  - Trigger on a disposable task (e.g., assign `disposable` task to `creator` or test from `/projects/<key>/status/<task_key>` / filtered view)
  - Opens modal (`role="dialog"`, `aria-modal="true"`) warning `"Are you sure you want to delete this task? This will also delete all attached files."`
  - Verify neutral `Cancel` button in sticky header receives **initial safe focus** (`modal.ts:L248-251`)
  - Pressing `Escape` / clicking `Cancel` / clicking backdrop closes modal without deleting
  - Confirming `Delete <name>` shows spinner, calls `DELETE /tasks/<key>/delete`, removes row from `#table` (`reconcileChange`), and shows empty row `"No tasks created yet"` if last row removed (`indexTable.ts:L225-242`)

### 3C. Consistency, Visual Polish & A11y
- [ ] `Delete Task` modal handles long task names (`undated_long_name`) cleanly via button text truncation (`buttons.css:L33-41`) without widening modal past `max-w-sm` on `390px` mobile

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] All `creator` capabilities appear (`Edit table`, inline `Name`/`Due Date`/`Completed`, Task delete)
- [ ] **Admin restriction bypass (`entity.py:L452-458`):** Restricted tasks and tasks attached to restricted forms (`form_task_all_fields` if restricted) appear cleanly on `/tasks/index` (when assigned) and filtered task-index routes (`/projects/<key>/status/<task_key>`, `/filters/<key>`)
- [ ] **Admin navbar chrome (`nav.html:L183-200`):** `Admin` and `Analytics` appear in workspace `nav_menu()`
- [ ] **Owner-only controls MUST NOT appear:** No owner-exclusive controls exist on `/tasks/index`

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Test `/tasks/index` (empty state if unassigned, or assign a task to `admin` to verify live polling/refresh) and `/projects/<project_review_key>/status/<model_task_key>?completed=false` (showing all 5 active project task fixtures + `TableEditor` + `TableSorting` + `TableVisibility`) *(`/tasks/index` 51 rows + `TableEditor` verified for admin.)*
- [ ] *(Mobile)* Verify `#mobile-controls` sort/visibility, stacked task cards, long-name wrapping (`undated_long_name`), and zero horizontal overflow at `390×844`

### 4C. Consistency, Visual Polish & A11y
- [ ] All empty states, badge colors, due-date colors, and focus outlines conform to `REVIEW_GUIDE.md`

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Full `admin` + `owner` privileges active across `/tasks/index`, filtered task-index views, and shared navbar chrome (`nav.html`)

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Full end-to-end smoke test across `/tasks/index` and `/projects/<project_review_key>/status/<model_task_key>?completed=false` & `completed=true`: `TableVisibility`, `TableSorting` (`Completed`, `Name`, `Status`, `Due Date`, `Assigned To`, `Modified`), `TableEditor` (`Editable`, `Done`, temporary `Completed` column reveal, inline `Name`/`Due Date` save & `Escape` cancel), direct completion checkbox, and `Delete Task` modal on `disposable`
- [ ] *(Mobile)* Repeat mobile smoke test at `390×844`: `Table controls` (`#mobile-controls`), sort status pills, stacked cards, long-name wrapping, and mobile `Delete Task` modal

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero console errors, zero failed fetches, single `<main>` landmark
