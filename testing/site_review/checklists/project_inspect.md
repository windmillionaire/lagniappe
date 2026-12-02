# Project — Code-First Inspection Checklist

- **Slug:** `project`
- **Routes:** `/projects/<key>`, `/projects/<key>/info/replace`, `/projects/<key>/update`, `/projects/<key>/patch`, `/projects/create`, `/projects/<key>/delete`, `/projects/<key>/create-model`, `/projects/<key>/models/<task_key>/replace`, `/projects/<key>/update-model/<task_key>`, `/projects/<key>/reorder-models`, `/projects/<key>/delete-model/<task_key>`, `/projects/<key>/tasks`, `/projects/<key>/status/<task_key>`, `/filters/<key>/{test,save,get,condition,options,delete}`, `/l/delete/<key>` (`lagniappe/web/routes/projects/main.py`, `lagniappe/web/routes/projects/tasks.py`, `lagniappe/web/routes/filters/main.py`, `lagniappe/web/routes/home/site.py`)
- **Templates:** `projects/project.html`, `projects/info.html`, `projects/document.html`, `projects/model_tasks.html`, `projects/filters.html`, `delete/project.html`, `delete/model.html` (plus shared `layouts/base.html`, `layouts/delete.html`, `menus.html`, `controls.html`, `filters.html`, `table.html`, `cell.html`, `badge.html`, `common.html`)
- **TypeScript Modules:** `src/script/views/project.ts`, `src/script/widgets/projectHeader.ts`, `src/script/widgets/projectInfo.ts`, `src/script/widgets/modelTasks.ts`, `src/script/widgets/filters.ts`, `src/script/widgets/filterBar.ts`, `src/script/widgets/filterResults.ts` (plus shared `src/script/widgets/tables/indexTable.ts`, `src/script/widgets/tables/sorting.ts`, `src/script/widgets/tables/visibility.ts`, `src/script/widgets/tables/visibilityState.ts`, `src/script/elements/entityMenu.ts`, `src/script/elements/sectionToggle.ts`, `src/script/elements/editor/collaborative.ts`, `src/script/elements/editor/toolbar.ts`, `src/script/shared/modal.ts`)
- **Fixture URLs:**
  - `project_review`: `http://127.0.0.1:5050/projects/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIC4_fDUCQw` (`[Review] UI Audit Project`)
  - Linked Model Tasks: `[Review] Model Task — With Form` (attached to `form_task_all_fields`), `[Review] Model Task — Plain`
  - Linked Project Task Keys: `overdue_populated` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDk-8WvCgw`), `due_today_assigned` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEw4KpCww`), `upcoming` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIC4zrqHCww`), `undated_long_name` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEuLGlCww`), `completed` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICknPK0CQw`), `empty_form` (`ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDkh5ixCQw`)
- **Last Updated:** `2026-11-27`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [x] Real-time collaborative document sync / Storage Backups list in `CollaborativeDocument` History dropdown (`src/script/elements/editor/options/documentHistory.ts:L143-175`) requires GCS bucket backups on deployed App Engine. *(Verified live on prod `[Review] Editor` as Owner: `documentHistory.js`, `.../document/history`, and `.../document/history/backups` returned HTTP `200`, switching dropdown to `Back to pinned versions` and showing the empty-backups notice cleanly on Desktop & Mobile without overflow.)*
> - [ ] Deferred AI document text generation (`generateText` in `CollaborativeDocument` toolbar) and live AI project generation (`projects/main.py:L169-204`) require live AI provider credentials and Task Queue / production latency checks.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Document tab hidden when no document exists (`viewer`):** `projects/project.html:L9` sets `render_document = project.get_asset('document') or can_edit_project`; if a project has no document yet, `viewer` does NOT see the Document tab button or `#document`, and `project.ts:L44` defaults to `#tasks` with header title `'Tasks'` (`projects/project.html:L151`).
> - [ ] **Model Task Delete permission mismatch for `editor`:** `projects/model_tasks.html:L89-99` gates `controls.delete()` on `t.allowed(Action.EDIT)` and `projects/tasks.py:L158` checks `Action.EDIT`, **but** `DeleteModal` fetches `GET /l/delete/<key>` (`home/site.py:L199`) which enforces `@permission(requested=Action.DELETE)` — so `editor` (`MODELS=EDIT`) sees the Model Task trashcan icon yet gets `403` when opening the delete modal!
> - [ ] **Mobile table row delete leak (`cell.html:L80-85`):** On the `Tasks` tab (`project-tasks-table`, where `parent.table.embedded` is `False`), `table.html:L125` guards desktop `td[data-column="delete"]` with `e.allowed(Action.DELETE)`, **but** `cell.html:L80-85` renders `<span class="sm:hidden">{{ delete(...) }}</span>` inside `td[data-column="name"]` WITHOUT `entity.allowed(Action.DELETE)` — exposing a dead 403 trashcan button on mobile for `viewer` and `editor`.
> - [ ] **No `#mobile-controls` or `TableEditor` on Project Tasks tab:** Unlike `/tasks/index` and `/categories/<key>`, `projects/filters.html` does NOT render `mobile_toggles()` or an `Edit table` button, and `project.ts` only loads `FilterBar`, `IndexTable`, `TableSorting`, and `TableVisibilityState` (`project.ts:L236-270`). However, `cell.html:L116-127` + `indexTable.ts:L65-157` STILL allow direct completion checkbox toggling on incomplete/completed tasks when `field.editable` is True!
> - [ ] **Mobile header `+` button visibility across tabs:** `projects/project.html:L65-72` puts `button[lp-show="model-tasks:CreateModelTask"]` directly in `[data-nav="mobile"] > [data-role="header"]` gated only on `project.allowed(Action.EDIT)` — verify it looks clean regardless of whether `Model Tasks`, `Document`, or `Tasks` tab is active on mobile.
> - [ ] **Model Task status links behave differently on click vs middle-click:** Clicking `Completed` or `In Progress` (`projects/model_tasks.html:L136-153`) intercepts via `Project._handleModelTaskFilterClick` (`project.ts:L179-202`), switches to `#tasks`, and populates `FilterBar` chips (`projects.status?format=bar`); middle-click/new-tab navigates to `/projects/<key>/status/<task_key>` which renders `tasks/index.html` with `filtered=filter`.
> - [ ] **`projects/info.html` superseded by inline header edits:** `projects/project.html` no longer mounts `#info` (`project.ts:L63` redirects `?tab=info` to `_defaultTabId`); project `name` and `description` are edited inline via `projectHeader.ts` calling `PATCH /projects/<key>/patch`.

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Project header renders `<span data-role="title">` with project name (`projects/project.html:L14`), `[data-nav="view"]` action menu (`menus.title("Project actions")`) containing **only** `Star` / `Unstar` (`menus.star(is_starred(project))` at `projects/project.html:L20`)
- [ ] Project description (`div[data-role="description"]`) renders read-only with `data-editable="false"` and NO `title="Click to edit description"` (`projects/project.html:L131-138`)
- [ ] **MUST NOT appear in Project actions menu:** `Rename` (`data-project-action="rename"`), `Edit description` / `Add description` (`data-project-action="description"`), both gated on `can_edit_project` (`projects/project.html:L16-19`), and `Delete` (`menus.delete("/")`), gated on `project.allowed(Action.DELETE)` (`projects/project.html:L21`)
- [ ] **MUST NOT appear in Model Tasks card:** `+` Add model task buttons (`projects/project.html:L65-72, L102-108`), `CreateModelTask` form (`projects/project.html:L111`), and per-model Move Up/Down (`data-role="move-model"`) & Delete (`controls.delete()`) buttons gated on `t.allowed(Action.EDIT)` (`projects/model_tasks.html:L89-100`)
- [ ] Clicking a Model Task row (`lp-show="<hash>:ModelTaskInfo"`) opens `ModelTaskInfo` in read-only mode (`project.readonly` propagates via `ViewComponent.readonly` / `loader.ts:L154`): Name input is disabled/read-only, `Attached Form` (`SectionToggle.facet`) renders as a read-only link chip (`_initReadonly` at `sectionToggle.ts:L420-435`) or empty if plain, and NO `Update Model Task` submit button is interactive
- [ ] **Document tab (`projects/project.html:L9`):** If project has a document asset (`project.get_asset('document')`), Document tab appears with `CollaborativeDocument` `data-readonly="true"` (`projects/document.html:L16`) and **MUST NOT** render `Toolbar` (`collaborative.ts:L295`); if project has NO document asset, Document tab button (`projects/project.html:L41-48`) and `#document` (`projects/project.html:L171`) **MUST NOT** appear and view defaults to `#tasks` (`project.ts:L44`)
- [ ] **Tasks tab `FilterBar` (`filters.html:L230, L269-274`):** `Filters` (saved filters) and `+ Filter` triggers appear (`Action.VIEW`), `Save filter` button (`data-role="save-filter"`) **MUST NOT** appear (`entity.allowed(Action.EDIT)` is False); inside `saved-popover`, `data-role="saved-delete"` trashcan buttons (`filterBar.ts:L342`) and `"Unavailable saved filter"` rows (`filters/main.py:L185`) **MUST NOT** appear
- [ ] **Tasks tab table (`project-tasks-table`):** For shared project tasks where `viewer` only has `Action.VIEW`, `td[data-column="completed"]` must NOT render an editable checkbox (`field.editable` is False -> `cell.html:L128` renders boolean `check`/`x` icon instead of `<input type="checkbox">` at `cell.html:L116`), and desktop `td[data-column="delete"]` (`table.html:L125`) must be empty
- [ ] **Mobile (`390×844`) — check for `cell.html:L80-85` permission leak:** Inspect `td[data-column="name"] > div > span.sm:hidden` inside `project-tasks-table` rows — verify whether the delete trashcan button leaks at `390×844` despite `e.allowed(Action.DELETE)` being False
- [ ] **Top Navbar (`nav.html`):** AI assistant trigger **MUST NOT** appear (`AI=NONE`); Workspace menu (`nav_menu()` at `nav.html:L127-228`) shows `Home`, `My Page`, `Messages`, `Active Tasks`, `Forms` (since `FORMS=VIEW`), `Users` (only if `USERS.allowed(Action.RESTRICTED)` — verify hidden if `USERS=VIEW`), `Manual`, `Account Settings`, `Sign out`; **MUST NOT** show `Admin` or `Analytics` (`nav.html:L183-200`)

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Two-column layout (`#layout` with `styles.entity.cards`: `#model-tasks` `basis-1/3` on left, `#tabs` `grow-0` primary card on right at `projects/project.html:L141-174`) displays Model Tasks and active tab (`Document` or `Tasks`) cleanly side by side
- [ ] *(Desktop)* Model Task `Completed` and `In Progress` links (`projects/model_tasks.html:L136-153`): clicking switches to `#tasks`, injects filter chips (`Model Task`, `Completed: True/False`) into `FilterBar`, updates match status (`N matches`), and filters `#project-tasks-table` via `/filters/<key>/test?mode=rows` (`project.ts:L277-310`, `filterBar.ts:L372-381`)
- [ ] *(Desktop)* `Tasks` tab header shows `Expand` button (`button[data-role="tasks-expand"]` at `projects/project.html:L152-166`) ONLY when `#tasks` is active (`project.ts:L111`); clicking toggles `data-tasks-expanded="true"`, hides `#model-tasks` (`sm:group-data-[tasks-expanded=true]/view:hidden`), and changes label/icon to `Collapse` / `minimize`
- [ ] *(Desktop)* `FilterBar` `+ Filter` popover (`filterBar.ts:L401-778`): search input filters fields, shows `Fields` + `Model Tasks` + `Forms` groups, selecting a form root (`form_task_all_fields`) adds form chip AND drills into form fields (`All fields` back button); date/number conditions toggle `Value` vs `From`/`To` when `BETWEEN` is selected (`filterBar.ts:L712-729`); removing a form root chip removes all child form chips (`filterBar.ts:L831-840`); `Clear` restores full project tasks (`indexTable.clearFilteredRows`)
- [ ] *(Desktop)* `project-tasks-table` `TableVisibility` (`th[data-column="selector"] button` at `table.html:L66-74`) opens `tr[data-widget="TableVisibility"]` with checkboxes for `Completed`, `Name`, `Status`, `Description`, `Due Date`, `Assigned To`, `Modified` (`TaskTable` at `properties/index.py:L26-35`), persisting selection in `localStorage` (`columns-<hash>`)
- [ ] *(Desktop)* `project-tasks-table` `TableSorting` (`sorting.ts:L84-386`): clicking column header sort buttons opens `tr[data-widget="TableSorting"]` with `All/True/False` (`Completed`), `A → Z / Z → A` (`Name`), `All/With/Without` (`Status`), `Oldest → Newest / Newest → Oldest` (`Due Date`, `Modified`), categorical checkboxes (`Assigned To`); clicking active column filter button clears the sort; state persists in `sessionStorage` (`sorts-<hash>`)
- [ ] *(Desktop)* Empty states: `#project-tasks-table` displays `Loading tasks…` while fetching (`table.html:L92-97`) and `No matching tasks found` / `No tasks created yet` when empty (`table.html:L4-22`); `saved-popover` displays `No saved filters yet` when empty (`filterBar.ts:L311`)
- [ ] *(Mobile)* `#layout` stacks `#tabs` (`data-visible="true"`) while `[data-nav="mobile"]` shows current tab title (`Document`, `Tasks`, or `Model Tasks`), flipper button (`button[data-role="flipper"]`), and tab toggle icons (`Model Tasks`, `Document` if rendered, `Tasks`) when flipped (`projects/project.html:L58-83`, `navigation.css:L46-92`)
- [ ] *(Mobile)* Selecting `Model Tasks` moves `#model-tasks` into `#tabs` (`entity.ts:L305-309`); switching to `Tasks` hides `#model-tasks`, hides `Expand` (`max-sm:hidden` at `projects/project.html:L160`), and renders task rows as stacked mobile cards (`tables.css:L419-488`) with `td[data-column="name"]` as card header
- [ ] *(Mobile)* `FilterBar` `saved-popover` and `add-popover` clamp inside the `390px` viewport without horizontal clipping (`_clampPopover` at `filterBar.ts:L198-225`, `max-w-[calc(100vw-2rem)]` at `styles.py:L599-600`)

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on desktop (`1280×800`) and mobile (`390×844`): `document.documentElement.scrollWidth <= window.innerWidth` across `Model Tasks`, `Document`, and `Tasks` tabs; task table horizontal scroll stays inside `.table-cardFrame` (`styles.table.cardFrame` at `styles.py:L460`)
- [ ] Long task name (`undated_long_name`) wraps cleanly inside `td[data-column="name"]` (`tables.css:L376-386`, `461-474`) without colliding with `Due Date` or `Modified` columns
- [ ] `Star` / `Unstar` in Project actions menu updates icon, `aria-label`, and `[data-role="star-label"]` cleanly (`core.ts:L365-384`)
- [ ] All icon-only buttons (`menu-trigger`, `flipper`, tab icons, column selector, sort/filter icons, close/help) have valid `aria-label` / `title` and touch targets ≥ `36×36px` on mobile (`navigation.css:L12-16`)
- [ ] Zero console errors, uncaught exceptions, or `4xx`/`5xx` network requests

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Newly unlocked Project Header actions (`projects/project.html:L16-19, L131-133`):** `Project actions` menu now includes `Rename` (`data-project-action="rename"`) and `Edit description` / `Add description` (`data-project-action="description"`); description banner gets `data-editable="true"` and click-to-edit focus/hover outline (`navigation.css:L216-222`)
- [ ] **Newly unlocked Model Tasks controls (`projects/project.html:L65-72, L102-111`; `projects/model_tasks.html:L89-101`):** `+` Add model task buttons appear in `#model-tasks` header and `[data-nav="mobile"]` header; `CreateModelTask` form is rendered; each Model Task row shows Move Down, Move Up (`data-role="move-model"`), and Delete (`controls.delete()`) buttons, and `ModelTaskInfo` form is editable (`readonly=false`) with `Attached Form` `FacetsBox` (`Resource.FORMS.allowed(Action.VIEW)` is True)
- [ ] **Newly unlocked Document editing (`projects/project.html:L9`, `projects/document.html:L16`):** Document tab is ALWAYS rendered (`render_document = True`) with `CollaborativeDocument` `data-readonly="false"` and full Tiptap `Toolbar` (`collaborative.ts:L294-303`)
- [ ] **Newly unlocked FilterBar saving/deleting (`filters.html:L269-274`, `filterBar.ts:L342-361`):** `Save filter` button (`data-role="save-filter"`) appears when at least one chip is active; inside `saved-popover`, existing saved filters show `data-role="saved-delete"` trashcan buttons and unavailable filters show `"Unavailable saved filter"`
- [ ] **Newly unlocked Task completion toggles (`cell.html:L116-127`, `indexTable.ts:L70-157`):** On `project-tasks-table`, `td[data-column="completed"][data-editable="true"]` renders interactive completion checkboxes (for both active and completed tasks when `Completed` column is visible)
- [ ] **MUST NOT appear:**
  - `Delete` project (`menus.delete("/")` at `projects/project.html:L21`, gated on `Action.DELETE`)
  - `Add New Form: <name>` quick-create option inside `CreateModelTask` / `ModelTaskInfo` form `FacetsBox` (`search.py:L44-59` requires `Resource.FORMS` `Action.CREATE`)
  - `Generate Text` option inside `CollaborativeDocument` toolbar `Insert` menu (`projects/document.html:L18` `data-ai-create="false"` -> `toolbar.ts:L426` hides `generateText` for `AI=ASK`)
  - Desktop `td[data-column="delete"]` trashcan buttons on `project-tasks-table`? **Verify carefully:** `task.py:L232-235` maps `Action.DELETE` on a `Task` to `page.allowed(Action.EDIT)` — so for `editor`, `task.allowed(Action.DELETE)` IS True on editable project pages! Verify whether desktop `td[data-column="delete"]` renders task delete buttons on `project-tasks-table` (`table.html:L125`) and whether `/l/delete/<task_key>` opens `delete/task.html` (`Action.DELETE` on Task succeeds for `editor` via `task.py:L233`)
  - `Admin` and `Analytics` links in `nav.html` (`nav.html:L183-200`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Inline Project Rename (`projectHeader.ts:L53-132`): clicking `Rename` replaces title + menu with input prefilled and selected; `Enter` or `blur` commits `PATCH /projects/<key>/patch` (`schema_id="name"`) and updates `document.title` + `[data-role="title"]`; `Escape` or empty/unchanged name cancels cleanly without request
- [ ] *(Desktop & Mobile)* Inline Project Description (`projectHeader.ts:L134-265`): clicking `Edit description` / `Add description` or clicking `[data-role="description"][data-editable="true"]` opens auto-sizing textarea with `Cancel`, `Save` (`Cmd/Ctrl+Enter` supported), and `Remove` (when non-empty); saving updates description and toggles menu item text between `Add description` and `Edit description`
- [ ] *(Desktop & Mobile)* `CreateModelTask` (`modelTasks.ts:L43-64`): clicking `+` opens drawer (`Name` required auto-focused, `Add Form` `FacetsBox`, `?` help icon for `model_tasks`, `×` close button); submitting creates model task via `POST /projects/<key>/create-model`, prepends/sorts row into `ModelTaskList`, resets name input, shows `Model Task Created` feedback
- [ ] *(Desktop & Mobile)* `ModelTaskList` reorder (`modelTasks.ts:L130-220`): first row's `Move up` and last row's `Move down` buttons are `disabled` with `disabled:opacity-50`; clicking `Move down`/`Move up` calls `PUT /projects/<key>/reorder-models`, disables move buttons during request (`aria-busy="true"`), reorders DOM cleanly, or displays `[data-role="model-order-error"]` on failure
- [ ] *(Desktop & Mobile)* `ModelTaskInfo` edit (`modelTasks.ts:L66-93`): clicking a model task header expands edit form (`Name`, `Attached Form` with `Open` link + `Clear` button when selected, `Update Model Task` submit); saving via `PUT /projects/<key>/update-model/<task_key>` updates list item title and `data-title`; verify `edited_marker` appears if modified elsewhere
- [ ] *(Desktop & Mobile)* **Known Model Task Delete Modal bug check (`projects/model_tasks.html:L99` vs `site.py:L199`):** Clicking `controls.delete()` on a Model Task row as `editor` attempts `GET /l/delete/<model_task_key>`, which requires `Action.DELETE` and returns `403` (verify actual behavior/error handling and log if triggered)
- [ ] *(Desktop & Mobile)* `CollaborativeDocument` (`collaborative.ts`, `toolbar.ts`): editor initializes out of loading state (`aria-busy` removed), typing updates save status (`Unsaved` → `Saving…` → `Saved` or `Saved offline`), toolbar dropdowns (`Style`, `Headings`, `Lists`, `Table`, `Align`, `Insert`, `History`) open/close cleanly without overlapping sticky header (`sticky top-16 z-40`), `@mention` popover works (`data-public-limited="false"`)
- [ ] *(Desktop & Mobile)* `FilterBar` Save & Delete (`filterBar.ts:L383-399, L911-952`): clicking `Save filter` posts to `/filters/<key>/save`, shows `Saving…` → `✓ Saved`, adds to `savedFilters`; clicking `saved-delete` trashcan inside `saved-popover` deletes via `DELETE /filters/<key>/delete?format=bar` and re-renders list (`No saved filters yet` when last deleted)
- [ ] *(Desktop & Mobile)* Direct `Completed` checkbox toggle on `project-tasks-table` (`indexTable.ts:L70-157`): toggling sends `PATCH /tasks/<key>/patch` (`schema_id="completed"`), sets `data-edit-state="saving"` → `"saved"` (`1.2s`), updates `aria-label`, refreshes `TableSorting`, or rolls back checkbox and displays `[role="alert"]` error on failure

### 2C. Consistency, Visual Polish & A11y
- [ ] `ModelTask` move up/down buttons (`size-5`, `styles.builder.settings.toggle.container`) and delete button align cleanly without clipping model task titles on `390px` mobile
- [ ] `CreateModelTask` and `ModelTaskInfo` `SectionToggle` (`select-form`) `Clear` and `Open` buttons sit cleanly in heading row without wrapping awkwardly
- [ ] Document editor sticky toolbar (`top-16 z-40`) stays cleanly below the fixed `h-16` top navbar and above scrollable content on both desktop and mobile

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Newly unlocked Project Delete (`projects/project.html:L21`):** `Project actions` dropdown (`menus.title("Project actions")`) now includes `Delete` (`menus.delete("/")`) separated by divider rule (`content.css:L73-90`)
- [ ] **Newly unlocked Model Task Delete modal (`home/site.py:L199`):** Clicking `controls.delete()` on a Model Task row now succeeds (`Action.DELETE` allowed) and opens `delete/model.html`
- [ ] **Newly unlocked `Add New Form` quick-create (`projects/model_tasks.html:L26, L124`, `search.py:L44-65`):** Inside `CreateModelTask` (`Add Form`) and `ModelTaskInfo` (`Attached Form`) `FacetsBox`, typing a new form name shows `Add New Form: <name>` (`data-command="create"`)
- [ ] **Newly unlocked AI Document Generation (`projects/document.html:L18`, `toolbar.ts:L426`):** Inside `CollaborativeDocument` toolbar `Insert` menu, `Generate Text` (`command: "generateText"`) appears and opens the text generation form
- [ ] **MUST NOT appear:** `Admin` and `Analytics` items in top navbar `nav_menu()` (`nav.html:L183-200`, gated on `Resource.SITE.allowed(Action.EDIT)`)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* `Add New Form: <name>` inside `CreateModelTask` / `ModelTaskInfo` creates a `task` form inline and selects it cleanly
- [ ] *(Desktop & Mobile)* `Delete Model` modal (`delete/model.html:L1-19`, `layouts/delete.html`): clicking trashcan on a disposable model task opens modal (`role="dialog"`, `aria-modal="true"`), displays warning that existing tasks referencing it are NOT deleted, keeps `Cancel` in header with **initial safe focus** (`modal.ts:L248-251`), `Escape` / backdrop / `Cancel` dismisses cleanly; confirming `Delete <name>` shows spinner (`#spinner[data-visible="true"]`), calls `DELETE /projects/<key>/delete-model/<task_key>`, removes model row, and updates sibling move up/down disabled states (`_observeRows`)
- [ ] *(Desktop & Mobile)* `Delete Project` modal (`delete/project.html:L1-17`, `layouts/delete.html`): clicking `Delete` in `Project actions` opens modal explaining project document and model tasks will be deleted while referencing tasks remain; `Cancel` receives **initial focus**; confirming (test on a throwaway created project, NOT `project_review`!) redirects to `return_url="/"` (`modal.ts:L290-294`)
- [ ] *(Desktop & Mobile)* `CollaborativeDocument` `Insert → Generate Text` opens inline toolbar form, accepts prompt, and inserts/handles response cleanly without layout overlap *(Note: `Escape` does not dismiss open form, see `[PROJ-CREATOR-01]`; AI generation server failure tracked in `[AI-EDITOR-01]`.)*
- [ ] *(Desktop & Mobile)* `CollaborativeDocument` `History` dropdown (`documentHistory.ts:L57-141`): opens version list (`Pin Version`, `Storage backups`, pinned/unpinned versions), and `Clear Unpinned Versions` opens `delete/document_history.html` modal with `Cancel` focused first

### 3C. Consistency, Visual Polish & A11y
- [ ] Delete confirmation modals (`delete/project.html`, `delete/model.html`) handle long project/model names in the destructive submit button (`text-overflow: ellipsis` via `buttons.css:L33-41`) and keep `Cancel` cleanly aligned in sticky header
- [ ] Focus moves back cleanly or settles safely after modal dismissal (`Escape` / `Cancel`) and after deleting a model task

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] All `creator` capabilities appear (Project Rename/Description/Delete, Model Task Create/Edit/Reorder/Delete, `Add New Form`, Collaborative Document + `Generate Text`, `FilterBar` Save/Delete)
- [ ] **Admin visibility bypass (`entity.py:L452-458`):** Restricted task forms, restricted tasks on `project-tasks-table`, and restricted saved filters / `FilterBar` fields are all visible to `admin`
- [ ] **Admin navbar chrome (`nav.html:L183-200`):** `Admin` and `Analytics` (if `CONFIG.ANALYTICS` or `CONFIG.AI_OBSERVABILITY`) appear in workspace `nav_menu()`
- [ ] **Owner-only controls MUST NOT appear:** No owner-exclusive site-administration actions exist on `/projects/<key>` itself; verify `nav.html` / shared chrome does not expose owner-only configuration links when navigating from Project

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Full Project workflow (Model Task creation with `form_task_all_fields`, reordering, `FilterBar` compound filter + save + reload, `TableSorting` + `TableVisibility` + `Tasks` Expand) functions with zero permission errors *(`FilterBar` duplicate-save UX bug logged in `[PROJ-ADMIN-01]`.)*
- [ ] *(Mobile)* Verify restricted items + admin chrome render cleanly at `390×844` with zero horizontal overflow

### 4C. Consistency, Visual Polish & A11y
- [ ] All surfaces match `REVIEW_GUIDE.md` styling, contrast, icon placement, and empty-state conventions

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Full `admin` + `owner` privileges active across `/projects/<key>` and shared navbar chrome (`nav.html`); no owner-specific controls are omitted or duplicated on Project views

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify full end-to-end Project smoke test on `project_review`: header actions menu, description, Model Tasks CRUD + reorder + status filtering, Collaborative Document toolbar + history, `FilterBar` save/apply/delete, `project-tasks-table` sorting/columns/completion checkbox, and `Expand` toggle
- [ ] *(Mobile)* Repeat mobile smoke test at `390×844`: `[data-nav="mobile"]` tab flipping across `Model Tasks`, `Document`, `Tasks`, `FilterBar` popovers clamping, and mobile task cards

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero console errors, zero failed fetches, single `<main>` landmark, clean focus management
