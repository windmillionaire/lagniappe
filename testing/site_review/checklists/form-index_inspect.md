# Form Index — Code-First Inspection Checklist

- **Slug:** `form-index`
- **Routes:** `/forms/index` (`forms.form_index` via blueprint prefix `/forms` in `lagniappe/web/start/blueprints.py:L42`), `/forms/rows` (`forms.rows`), `/forms/create` (`forms.create`), `/forms/<key>/delete` (`forms.delete`), `/l/delete/<key>` (`internal.delete`) — defined in `lagniappe/web/routes/forms/main.py` and `lagniappe/web/routes/home/site.py` *(Note: `manifest.json` and `fixtures.json` list `/forms`, whereas Flask registers `form_index` at `/forms/index`)*
- **Templates:** `lagniappe/web/templates/forms/index.html`, `lagniappe/web/templates/forms/tools.html`, `lagniappe/web/templates/table.html`, `lagniappe/web/templates/cell.html`, `lagniappe/web/templates/controls.html`, `lagniappe/web/templates/common.html`, `lagniappe/web/templates/nav.html`, `lagniappe/web/templates/layouts/delete.html`, `lagniappe/web/templates/delete/form.html`
- **TypeScript Modules:** `src/script/views/base/index.ts`, `src/script/widgets/form.ts`, `src/script/widgets/tables/indexTable.ts`, `src/script/widgets/tables/sorting.ts`, `src/script/widgets/tables/visibility.ts`, `src/script/widgets/tables/visibilityState.ts`, `src/script/widgets/tables/mobileControls.ts`, `src/script/shared/modal.ts`
- **Fixture URLs:**
  - `form_index`: `http://127.0.0.1:5050/forms` *(verify whether `/forms` redirects/404s vs actual Flask route `http://127.0.0.1:5050/forms/index`)*
  - `form_page_all_fields`: `http://127.0.0.1:5050/forms/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgICkrfH3CQw`
  - `form_task_all_fields`: `http://127.0.0.1:5050/forms/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIDEuNudCAw`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] None — Form Index rendering, async `GET /forms/rows` pagination, sorting/visibility persistence, `CreateForm` creation, and `DeleteModal` confirmation are all testable against the local dev server and Datastore emulator. (Multi-page cursor continuation at scale can be stress-tested only if the dataset exceeds the page limit so `parent.append` renders `<tr lp-load>` per `index.py:L366-367` and `table.html:L105-107`.)

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Fixture/Route path mismatch (`/forms` vs `/forms/index`):** `fixtures.json:L37` and `manifest.json:L397` reference `http://127.0.0.1:5050/forms`, whereas `blueprints.py:L42` (`/forms`) + `forms/main.py:L95` (`@forms.route("/index")`) expose the Form Index at `/forms/index` (matching `nav.html:L166` `url_for('forms.form_index')`). Visiting `/forms` directly may 404.
> - [ ] **Mobile Name-Cell Delete Permission Leak (`cell.html:L80-85`):** Desktop `table.html:L125` guards `<td data-column="delete">` with `{% if e.allowed(Action.DELETE) %}`, but `cell.html:L80-85` unconditionally renders `<span class="sm:hidden">{{ delete(...) }}</span>` inside `td[data-column="name"]` whenever `not parent.table.embedded`. On mobile (`< 640px`), `viewer` (`FORMS=VIEW`) and `editor` (`FORMS=EDIT`) see a dead trashcan button whose click calls `GET /l/delete/<key>` (`site.py:L198-200`, `@permission(requested=Action.DELETE)`) and fails with `403`.
> - [ ] **Form Restriction Blankout (`index.py:L327-331`):** `FormIndex.forms` checks `hashes = self._viewer.properties.restrictions.form`; if `not Restriction.is_unrestricted(hashes)`, it short-circuits to `[]` (`"No forms created yet"`), while `admin`/`owner` (`is_admin=True`) bypasses restrictions. Also verify `f.categories` visibility (`index.py:L352-354`): `(e.form and e.form.key == f.key) or f.key in e.properties.forms.keys and e.allowed(Action.VIEW, user=self.user)` has `and` binding tighter than `or`, so a category whose primary `e.form.key == f.key` skips the `e.allowed(Action.VIEW)` guard!
> - [ ] **Async Prefetch & Deferred Loading Row (`forms/index.html:L65`, `table.html:L27,L88`, `index.ts:L89-91,L430-495`):** `responses.index("forms", form_index)` (`responses.py:L175-201`) does not pass `forms`, so `forms` is `undefined` on SSR; `<table lp-prefetch>` and `<tbody lp-prefetch data-route="/forms/rows">` stay hidden (`data-visible="false"`) until `EntityIndex.prefetch()` fetches `/forms/rows`, inserting `"Loading…"` only if fetch exceeds `INDEX_LOADING_DELAY_MS = 200` ms (`index.ts:L14`).
> - [ ] **Form Type Icon & Name `data-editable` Attribute (`cell.html:L39-43,L78`, `common_entity.py:L60`):** `cell.html:L78` passes `icon=value.form_type` (`page` vs `task`) inside `td[data-column="name"]`; simultaneously `Name._editable = True` causes `cell.html:L39-41` to emit `data-editable="true"` on `td[data-column="name"]`, though `forms/index.html` mounts neither `TableEditor` nor `FilterBar`.
> - [ ] **Empty Categories/Projects on Mobile Cards (`related.py:L62-63`, `cell.html:L38`, `tables.css:L443-458`):** `Categories.sort_value` and `Projects.sort_value` return `{}` (not `None`), so `cell.html:L38` writes `data-sort-value='{}'` even when empty, causing mobile card CSS (`td[data-sort-value]:not([data-column="name"])`) to render empty `CATEGORIES` / `PROJECTS` subheaders instead of hiding empty cells (`:not([data-sort-value])`).
> - [ ] **Mobile `#tools` Nav Bar Hidden (`index.ts:L59-65`, `forms/index.html:L40-44`):** On mobile (`< 640px`), `EntityIndex.init()` sets `nav[data-nav='tools'].style.display = "none"`. Because `forms/index.html` puts `controls.page_controls()` (help `?` + close `×`) inside `div[data-nav="tools"]`, opening `CreateForm` on mobile via `+` hides its help `?` and close `×` buttons.

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Direct route access: `GET /forms/index` (`forms/main.py:L95-96` `@permission(Resource.FORMS, Action.VIEW)`) and async `GET /forms/rows` (`forms/main.py:L103-104`) return `200` for `review-viewer` (`FORMS=VIEW`). Also confirm whether `/forms` (`fixtures.json:L37`) redirects or 404s vs `/forms/index`
- [ ] Navigation drawer (`nav.html:L165-173`): `Forms` menu link (`url_for('forms.form_index')` -> `/forms/index`) **MUST** appear when `Resource.FORMS.allowed(Action.VIEW)`; `Analytics` (`nav.html:L183`, `Resource.SITE`) and `Admin` (`nav.html:L192`, `Resource.SITE`) **MUST NOT** appear
- [ ] Header `New Form` button (`forms/index.html:L19-28`): `+` button (`lp-show="tools:CreateForm"`) **MUST NOT** render because `Resource.FORMS.allowed(Action.CREATE)` is `False` at `VIEW`
- [ ] Tools drawer (`forms/index.html:L64`): `#tools` (`tools_section()` containing `create_form`) **MUST NOT** exist in the DOM when `Resource.FORMS.allowed(Action.CREATE)` is `False`
- [ ] Desktop Delete column (`table.html:L123-129`): `<td data-column="delete">` renders an empty cell because `e.allowed(Action.DELETE)` (`entity.py:L452-458`, `permissions.py:L29,L31,L111-112`) is `False` for `review-viewer` — verify NO trashcan icon appears in any desktop row
- [ ] Mobile card Delete button permission leak check (`cell.html:L80-85`): verify whether `<span class="sm:hidden">` inside `td[data-column="name"]` leaks a trashcan delete button on mobile (`390×844`) since `cell.html:L80-85` lacks an `entity.allowed(Action.DELETE)` check (clicking it calls `GET /l/delete/<key>` -> `403` from `site.py:L198-200`)
- [ ] Restricted & reserved forms (`index.py:L327-343`): reserved forms (`e.db.get("reserved")`) and forms where `not e.allowed(Action.VIEW)` are excluded; if user has any form restriction (`not Restriction.is_unrestricted(hashes)`), `FormIndex.forms` returns `[]` and shows `"No forms created yet"` (`table.html:L14-21,L101-102`)
- [ ] Related Categories & Projects permission filtering (`index.py:L349-364`, `related.py:L72-76`): form rows only list `Project` links where `p.allowed(Action.VIEW)` is `True`; check whether any `Category` whose primary `e.form.key == f.key` leaks despite `e.allowed(Action.VIEW)` being `False` (`index.py:L352-354` `or` vs `and` operator precedence)
- [ ] No `TableEditor` or `FilterBar` rendered (`forms/index.html:L51-67`): verify no inline-edit button (`lp-show="table:TableEditor"`) or filter bar (`#filter-bar`) exists on Form Index, and clicking a form row navigates (`lp-link`, `table.html:L118`) rather than entering inline cell edit mode
- [ ] Blocked mutation endpoints: `POST /forms/create` (`forms/main.py:L170-171`), `DELETE /forms/<key>/delete` (`forms/main.py:L208-209`), and `GET /l/delete/<key>` (`site.py:L198-200`) enforce `Action.CREATE` / `Action.DELETE` and return `403` for `review-viewer`

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Async initial load (`forms/index.html:L65`, `table.html:L27,L88`, `index.ts:L78-102,L430-495`): `#table` renders with `data-visible="false"` initially, fetches `GET /forms/rows` (showing `Loading…` row if > `200ms`), populates all visible fixture forms including `[Review] Form — Page (All Fields)` (`form_page_all_fields`) and `[Review] Form — Task (All Fields)` (`form_task_all_fields`), sets `loaded=""`, and reveals `table[data-visible="true"]`
- [ ] *(Desktop)* Table columns & default visibility (`properties/index.py:L90-100`): all 5 columns (`Name`, `Form Type`, `Categories`, `Projects`, `Modified`) have `field.selected = True` and appear by default in `thead > tr[data-role="column-header"]` alongside the column selector header `<th data-column="selector">` (`table.html:L62-76`); verify each `Name` cell renders the `page` vs `task` icon (`cell.html:L78`, `common.html:L39-47`) before the form title link (`url_for('forms.view', key=...)`)
- [ ] *(Desktop)* Column visibility picker (`table.html:L66-74`, `visibility.ts:L105-136`, `visibilityState.ts:L46-58,L132-159`): clicking `th[data-column="selector"] button` toggles `tr[data-widget="TableVisibility"]` displaying checkboxes for all 5 columns (`Name`, `Form Type`, `Categories`, `Projects`, `Modified`), toggles column display via CSSOM `adoptedStyleSheets` immediately, and persists `localStorage["columns-<hash>"]` across reload
- [ ] *(Desktop)* `TableSorting` on `Name`, `Form Type`, `Modified`, `Categories`, `Projects` (`sorting.ts:L84-110,L581-588,L608-705,L880-1013`):
  - `Name` (`Ordering.LEXICAL`, `common_entity.py:L58,L84`): strips leading `"The "`, shows radio options `None`, `A → Z`, `Z → A`, reorders rows and updates `button[data-toggle='filter']` `title`/`aria-label` (`Sorted: ... (click to clear)`)
  - `Form Type` (`Ordering.CATEGORICAL`, `properties/form.py:L42-46`): shows `CheckboxSort` pills (`Page`, `Task`), filters visible rows by matching type(s), and hides toggle (`data-visible="false"`) if no loaded rows have values
  - `Categories` & `Projects` (`Ordering.CATEGORICAL` via `RelatedEntityListMixin._ordering`, `related.py:L51,L62-63`): shows `CheckboxSort` pills when loaded forms are linked to viewable categories/projects, or hides filter toggle (`data-visible="false"`) if no loaded forms have any links (`sorting.ts:L557-559,L909-937`)
  - `Modified` (`Ordering.DATE`, `common_entity.py:L283`): shows date-aware radio options `None`, `Oldest → Newest`, `Newest → Oldest`
  - Clearing active sort via active header filter icon (`sorting.ts:L377-380`) restores rows and resets `sessionStore["sorts-<hash>"]`
- [ ] *(Desktop)* Row navigation (`table.html:L118-119`, `common.html:L27,L60-63`): clicking a form row or title navigates to `/forms/<key>`, and clicking a linked category/project chip inside `Categories`/`Projects` navigates to `/categories/<key>` or `/projects/<key>`
- [ ] *(Desktop & Mobile)* Empty state (`table.html:L14-21,L101-102`, `indexTable.ts:L225-241`): when `FormIndex.forms` is empty, `tr[data-role="empty"]` displays `"No forms created yet"` cleanly (desktop `data-visible="true"`, mobile `display: block`)
- [ ] *(Mobile)* Viewport `390×844` layout (`tables.css:L390-488`): `thead` and desktop `td[data-column="delete"]` are hidden; each form row renders as a stacked vertical card (`border-2 border-kind-default`) with `td[data-column="name"]` promoted (`order: -1`) as the styled card header (`bg-kind-bg`), uppercase field labels via `td::before`, and check whether empty `Categories` / `Projects` cells render empty label rows due to `data-sort-value='{}'` (`related.py:L62-63`, `cell.html:L38`, `tables.css:L443-458`)
- [ ] *(Mobile)* `#mobile-controls` drawer (`forms/index.html:L11-18,L62`, `table.html:L134-162`, `mobileControls.ts:L11-90`): tapping `Table controls` (`lp-show="table:MobileTableControls"`, visible only on mobile via `styles.nav.mobileButton`) opens `#mobile-controls` showing the `COLUMN | SORT | SHOW` header and per-column rows; toggling `Show` syncs `aria-pressed` & `data-active` with `TableVisibilityState`, and tapping `Sort` expands the inline `panel` (`sorting.ts:L123-145,L499-507`) and displays the active `[data-role="sort-status"]` pill (`sorting.ts:L336-344`)
- [ ] *(Mobile)* Mobile -> Desktop resize (`index.ts:L104-124`): resizing from `390×844` to `1280×800` closes `#mobile-controls` and resets `TableSorting` UI cleanly

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`): `document.documentElement.scrollWidth <= window.innerWidth`
- [ ] Touch targets for mobile `Table controls` button (`nav[data-nav="view"]`), `#mobile-controls` sort/visibility toggles, and card links meet ≥ `36×36px`
- [ ] Accessible names & state attributes: header `Table controls` (`aria-label="Table controls"`), `Choose visible columns` button, filter toggles (`aria-label` updates cleanly between `"Sort or filter ..."` and `"Clear ... sort (...)"`), `#mobile-controls` visibility buttons (`aria-pressed`), and loading status row (`aria-live="polite"`, `role="status"`)
- [ ] Long form names and multi-item `Categories` / `Projects` lists wrap cleanly (`max-w-22rem` + `overflow-wrap: anywhere` on desktop `td[data-column="name"]`, `tables.css:L364-373,L461-474`) without colliding with adjacent columns or clipping on mobile cards
- [ ] Only one `<main>` landmark, crisp Material icons (`form`, `page`, `task`, `column`, `filter`), and zero console errors or failed background network requests (`viewer` should not trigger `403` on load)

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] Verify unchanged Form Index surface at `FORMS=EDIT` vs `VIEW` (`forms/index.html:L19,L64`, `table.html:L125`):
  - Header `+` (`New Form`) button and `#tools` (`CreateForm`) **MUST NOT** appear (`Resource.FORMS.allowed(Action.CREATE)` is `False` at `EDIT`; `Action.CREATE = 7 > Action.EDIT = 4` in `permissions.py:L28-31`)
  - Desktop `td[data-column="delete"]` trashcan **MUST NOT** appear (`e.allowed(Action.DELETE)` is `False` since `Action.EDIT < Action.DELETE` at `permissions.py:L28-29`)
- [ ] Mobile Delete permission leak check (`cell.html:L80-85`): verify on mobile (`390×844`) whether `<span class="sm:hidden">` renders a dead trashcan button inside `td[data-column="name"]` for `review-editor` (`Action.EDIT < Action.DELETE`, so `/l/delete/<key>` returns `403`)
- [ ] Indirect edit affordance check: verify Form Index remains a navigation index (no inline cell editing button or `TableEditor` mount), while clicking any form row opens the Form Builder (`/forms/<key>`) where `Action.EDIT` unlocks schema editing (audited under `form/`)
- [ ] Blocked create/delete endpoints: `POST /forms/create` (`forms/main.py:L170-171`), `POST /forms/<key>/copy` (`forms/main.py:L179-180`), `DELETE /forms/<key>/delete` (`forms/main.py:L208-209`), and `GET /l/delete/<key>` (`site.py:L198-200`) still return `403`; `Analytics` and `Admin` nav links remain hidden (`nav.html:L183,L192`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Table loading, column visibility (`TableVisibility` / `#mobile-controls`), `TableSorting` (`Name`, `Form Type`, `Categories`, `Projects`, `Modified`), and row navigation operate identically to `review-viewer` without stray `TableEditor` status pills or dashed editable borders (`td[data-editable="true"]` from `cell.html:L39` stays inert because `TableEditor` is never attached)
- [ ] *(Desktop & Mobile)* Navigation drawer (`nav.html:L165-173`): `Forms` entry stays visible and active; `Users` (`USERS=ASSIGN >= RESTRICTED`) and AI navbar affordances (`AI=ASK`) if present behave consistently with `REVIEW_GUIDE.md`

### 2C. Consistency, Visual Polish & A11y
- [ ] Confirm `td[data-column="name"][data-editable="true"]` (`common_entity.py:L60`, `cell.html:L39`) never renders misleading edit cursor/dashed outline on Form Index since `tbody` lacks `data-editing="true"` (`tables.css:L51-71`)
- [ ] Zero console errors or failed requests; layout, wrapping, and touch targets match Section 1C

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] Header `New Form` button (`forms/index.html:L19-28`): `+` button (`lp-show="tools:CreateForm"`, `aria-label="New Form"`, `title="New Form"`) **MUST** appear when `Resource.FORMS.allowed(Action.CREATE)` is `True`
- [ ] Tools drawer (`forms/index.html:L33-49,L64`, `forms/tools.html:L3-17`): `#tools` (`data-default="CreateForm"`, `data-visible="false"`) containing `form[lp-create][data-widget="CreateForm"]` **MUST** mount in the DOM (initially hidden until opened or `?tool=createform` query param matches via `index.ts:L279-337`)
- [ ] Desktop Delete column (`table.html:L123-129`): `<td data-column="delete">` **MUST** render the trashcan `delete` button (`controls.delete`, `label="Delete " ~ e.name`) on every form row where `e.allowed(Action.DELETE)` is `True` (`Action.CREATE >= Action.DELETE` in `permissions.py:L29-31,L39`)
- [ ] Mobile Delete button (`cell.html:L80-85`): `<span class="sm:hidden">` renders the trashcan button inside `td[data-column="name"]`, which is now **authorized** (`Action.DELETE` allowed)
- [ ] Admin-only nav items **MUST NOT** appear: `Analytics` (`nav.html:L183`) and `Admin` (`nav.html:L192`) remain hidden for `review-creator`

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Opening & dismissing `CreateForm` (`forms/index.html:L20-27,L34-48`, `forms/tools.html:L3-17`, `src/script/widgets/form.ts:L5-58`):
  - Clicking `+` (`New Form`) opens `#tools` (`data-visible="true"`), displays title `"Create a Form"`, renders the `Name` required text input (`this.nameElement`, autofocused per `form.ts:L56`), `form-type` horizontal radio group (`Page` and `Task`, required, `form.ts:L30-42`), and `"Create Form"` submit button (`form.ts:L9-13`)
  - Verify `EntityIndex.toolsObserver` (`index.ts:L126-138`) removes `sticky` from `table > thead` while `#tools` is open (`data-visible="true"`) so sticky table headers do not overlap `#tools`, and restores `sticky` on close
  - Clicking header `?` help (`controls.page_controls()` -> `data-help="create_form"`, `forms/tools.html:L11`) opens `HelpModal` (`modal.ts:L305-326`) and closes cleanly with `×` or `Escape`
  - Clicking close `×` (`data-close="tools"`) collapses `#tools` cleanly
- [ ] *(Desktop)* Submitting `CreateForm` (`forms/main.py:L170-176`, `form.ts:L47-58`, `indexTable.ts:L168-171,L502-511`):
  - Test client/server validation when `Name` or `Page`/`Task` radio is unselected *(Fails with 500 & blank-name creation; see `[FORMI-CREATOR-01]`, `[FORMI-CREATOR-02]`.)*
  - Submitting a disposable form (`POST /forms/create`) transitions button text (`"Create Form"` -> `"Creating Form"` -> `"Form Created"`), clears `Name`, re-focuses `Name`, keeps `#tools` open (`target.dataset.visible = "true"`), prepends and flashes the new row in `IndexTable` with the matching `page` or `task` icon (`cell.html:L78`), and calls `sortingWidget.refreshRows()` (`indexTable.ts:L531-533`)
- [ ] *(Desktop)* `DeleteModal` on newly created / disposable form (`controls.py`/`controls.html:L88-102`, `modal.ts:L202-303`, `responses.py:L1081-1100`, `delete/form.html:L1-35`):
  - Clicking row trashcan opens `GET /l/delete/<key>` (`Delete Form` modal)
  - Verify conditional warning copy in `delete/form.html:L16-30`:
    - Unattached disposable form (`num_instances == 0`): shows `"Are you sure you want to delete this form? If it is attached to any tasks or pages, the submission data generated using it will become inaccessible."`
    - Attached form (inspect `form_page_all_fields` or `form_task_all_fields` modal **without confirming delete**): lists `"It is currently attached to <link>..."` with up to 5 viewable attachment links (`instance.allowed(Action.VIEW)`) and `", and N more"` when > 5
  - Verify modal opens with focus on neutral **`Cancel`** (`modal.ts:L248-251` `[lp-control='close']`), supports `Tab` focus trapping (`modal.ts:L88-113`), dismisses on backdrop click or `Escape`, and on confirmed `DELETE /forms/<key>/delete` shows `"Delete <name>"` spinner (`delete.html:L7-11`), closes modal, removes the row (`reconcileChange({type:"delete"})`), and restores `"No forms created yet"` if the table becomes empty
- [ ] *(Mobile)* Viewport `390×844` `CreateForm` & Delete flows:
  - Tapping `+` (`New Form`) opens `#tools`, stacks `Name` input and `Page`/`Task` radios cleanly inside `390px` with zero horizontal overflow
  - Verify `EntityIndex` mobile hiding of `nav[data-nav='tools']` (`index.ts:L59-65` + `forms/index.html:L40-44`): document whether hiding `nav[data-nav='tools']` on mobile hides the `#tools` title (`"Create a Form"`), help `?`, and close `×` buttons (leaving only `+` header toggle to close `#tools`) *(Verified `nav[data-nav="tools"]` remained visible with `Create a Form` / `?` / `×` on `390x844`.)*
  - On creating a form on mobile, `IndexTable.postreconcile()` (`indexTable.ts:L508-510`) scrolls `#table` into view cleanly; tapping a disposable form card's trashcan opens the Delete modal (`max-w-sm`) cleanly on `390×844`

### 3C. Consistency, Visual Polish & A11y
- [ ] Delete modal (`layouts/delete.html`, `delete/form.html`): neutral `Cancel` button in header handles long form names cleanly and receives initial focus on open (`modal.ts:L248-251`)
- [ ] Muted trashcan delete icon hover/focus transition matches `REVIEW_GUIDE.md`; `CreateForm` uses consistent `bg-kind-bg` (`forms/index.html:L46`, `styles.form.default`) and radio pill styling
- [ ] Deep-link check (`index.ts:L279-337`): visiting `/forms/index?tool=createform` auto-opens `CreateForm` on load *(Failed case-insensitively; requires `?tool=CreateForm`, see `[FORMI-CREATOR-03]`.)*
- [ ] Zero console errors or failed requests across create, sort/visibility re-sync, and delete cycles *(Except missing-type 500 in `[FORMI-CREATOR-01]`.)*

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] Restriction & ACL bypass (`index.py:L327-343`, `permissions.py:L101-106`, `entity.py:L452-458`): `review-admin` bypasses form restrictions and per-entity ACLs, seeing all non-reserved forms on Form Index as well as all non-reserved `Categories` and `Projects` chips on each row (`index.py:L349-364`)
- [ ] Admin nav items (`nav.html:L165-200`): top nav drawer **MUST** show `Forms`, `Users`, `Analytics` (when `CONFIG.ANALYTICS` or `CONFIG.AI_OBSERVABILITY`), and `Admin` (`Resource.SITE.allowed(Action.EDIT)`), while Owner-only configurations remain hidden (`admin/owner` surfaces checked in `admin/`)
- [ ] `New Form` `+` button, `#tools` `CreateForm`, and row `Delete` buttons **MUST** all appear and function (`is_admin=True` implies `ALL` on `Resource.FORMS`)
- [ ] Attachment links inside `delete/form.html` (`responses.py:L1083-1099`): opening `Delete Form` on `form_page_all_fields` / `form_task_all_fields` (without deleting!) displays attached page/task links regardless of restricted ACLs because `instance.allowed(Action.VIEW, user=admin)` returns `True`

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify Form Index renders full dataset (including restricted forms/categories/projects invisible to lower tiers) cleanly without overflowing column widths (`td[data-column="name"]`, `Categories`, `Projects`), and `TableSorting` (`Form Type`, `Categories`, `Projects`) populates all distinct options across the complete dataset
- [ ] *(Desktop & Mobile)* Verify `Admin` & `Analytics` menu navigation from Form Index works cleanly on both desktop and mobile

### 4C. Consistency, Visual Polish & A11y
- [ ] Full admin-visible table (potentially many categories/projects pills per row) wraps cleanly on desktop and mobile cards with zero horizontal overflow (`390×844`) and zero console/network errors *(`#mobile-controls` pre-init timing & mobile Cancel focus bugs logged in `[FORMI-ADMIN-01]` and `[FORMI-ADMIN-02]`.)*

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Full privilege check on Form Index (`permissions.py:L104`, `index.py:L327-364`): `is_owner=True` sees every non-reserved form, all linked categories/projects, `New Form` (`CreateForm`), row `Delete` modals (`delete/form.html`), and full top navbar (`Forms`, `Users`, `Analytics`, `Admin`) matching `admin` behavior (no missing or duplicate controls)

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Final end-to-end sanity pass on `/forms/index` (and check `/forms`): async row prefetch, `CreateForm` (`Page` and `Task` radio types), `TableVisibility` + `#mobile-controls`, multi-column `TableSorting` (`Name`, `Form Type`, `Categories`, `Projects`, `Modified`), row navigation into `forms/<key>`, and `DeleteModal` confirmation on a temporary test form (keeping `form_page_all_fields` and `form_task_all_fields` intact)

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege visual, keyboard navigation (`Tab`/`Escape` in menus and modals), touch-target (`≥ 36×36px`), mobile card wrapping (`390×844`), and console/network cleanliness verification across Desktop and Mobile
