# Category Index — Code-First Inspection Checklist

- **Slug:** `category-index`
- **Routes:** `/categories/<key>`, `/categories/<key>/rows`, `/categories/<key>/info/replace`, `/categories/<key>/update`, `/categories/<key>/patch`, `/categories/create`, `/categories/<key>/delete`, `/pages/<key>/create`, `/forms/<page_key>/expand-table-cell/<table_id>`, `/filters/<key>`, `/filters/<key>/{test,save,get,condition,options,delete}`, `/l/delete/<key>` (`lagniappe/web/routes/categories/main.py`, `lagniappe/web/routes/filters/main.py`, `lagniappe/web/routes/pages/main.py`, `lagniappe/web/routes/forms/main.py`, `lagniappe/web/routes/home/site.py`)
- **Templates:** `categories/index.html`, `categories/tools.html`, `delete/category.html`, `delete/filter.html` (plus `delete/page.html` mapped under `page`, and shared `layouts/base.html`, `layouts/delete.html`, `table.html`, `cell.html`, `filters.html`, `menus.html`, `controls.html`, `badge.html`, `common.html`)
- **TypeScript Modules:** `src/script/widgets/category.ts`, `src/script/widgets/categoryHeader.ts`, `src/script/widgets/filters.ts`, `src/script/widgets/filterBar.ts`, `src/script/widgets/filterResults.ts` (plus `src/script/views/base/index.ts`, `src/script/widgets/pageInfo.ts`, `src/script/widgets/tables/{indexTable,editor,sorting,visibility,visibilityState,mobileControls}.ts`, `src/script/elements/embeddedTable.ts`, `src/script/elements/entityMenu.ts`, `src/script/elements/sectionToggle.ts`, `src/script/shared/modal.ts`)
- **Fixture URLs:**
  - `category_all_fields`: `http://127.0.0.1:5050/categories/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIDEw_HlCgw` (`[Review] UI Audit Category`)
  - Linked sample pages in `category_all_fields`:
    - `page_all_fields_populated`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICY-c7BCQw`
    - `page_all_fields_empty`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICU__XuCAw`
    - `page_public`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY_LvOCww`
    - `page_disposable`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEv624Cww`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Deferred AI page `Autofill` creation (`CreatePage` `role="autofill-submit"` at `pages/main.py:L526-555`, `categories/tools.html:L110`) and direct GCS upload (`pages/<key>/create/direct-upload`) require Task Queue / live AI provider / GCS bucket in production.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Mobile table row delete leak (`cell.html:L80-85`):** On `#table` rows, desktop `td[data-column="delete"]` (`table.html:L125`) checks `e.allowed(Action.DELETE)`, **but** `cell.html:L80-85` renders `<span class="sm:hidden">{{ delete(...) }}</span>` inside `td[data-column="name"]` WITHOUT `entity.allowed(Action.DELETE)` — exposing a dead `403` trashcan button on mobile (`390×844`) for `viewer` and `editor`.
> - [ ] **Page creation unlocks at `editor` (`MODELS=EDIT`), NOT `creator`:** `categories/index.html:L52, L119` gate `+` New Page (`tools:CreatePage`) on `category.allowed(Action.EDIT)`, and `POST /pages/<key>/create` (`pages/main.py:L501`) enforces `@permission(Resource.CATEGORY, Action.EDIT)`. `AI Autofill` inside `CreatePage` (`categories/tools.html:L110`) still requires `AI=CREATE` (`creator`+).
> - [ ] **`Edit table inline` is desktop-only (`content.css:L57-61`):** Inside `Category actions` menu (`categories/index.html:L27-37`), `Edit table inline` carries `data-desktop-only="true"`, hiding it below `640px`. When activated on desktop, `TableEditor._syncEditStatus` (`editor.ts:L841-875`) injects `<span data-role="table-edit-status">Editable</span>` + `<button data-role="table-edit-close">Done</button>` into `[data-role="actions"]` and hides `+` New Page (`tables.css:L149-155`).
> - [ ] **Inline table editing eligibility (`table.html`/`cell.html`/`editor.ts`):** Only `Name` (`common_entity.py:L60`), `Checkbox` (`form_checkbox.py:L57`), and `TextInput`/`DateInput`/`TimeInput`/`NumberInput`/`EmailInput`/`TelInput` (`form_inputs.py`) have `data-editable="true"`. `Image`, `Form`, `Description`, `Modified`, `Textarea`, `Select`/`Radio`, `Link`, `Location`, `Table`, `Signature`, and `Bookmark` are read-only and dim (`opacity: 0.55`) when `tbody[data-editing="true"]` (`tables.css:L44-59`).
> - [ ] **Filtered saved view (`/filters/<key>` -> `filtered_page_index`):** When rendering a saved Category filter (`categories/index.html` with `filtered` set), the header link points to `filtered.parent_filters_url` (`/categories/<key>?tool=filters`), which triggers `EntityIndex._defaultToolSlug() === "filters"` (`index.ts:L140-143`) to open `FilterBar`'s `+ Filter` popover on return.
> - [ ] **Legacy `categories/tools.html` macros:** `category_info`, `page_filters`, and `saved_filters` in `categories/tools.html` are NOT mounted in `categories/index.html` (`categories/index.html` only uses `create_page`); `category_info` is still returned by `/categories/<key>/info/replace` & `/update`, and `saved_filters` by `/filters/<key>/get` (without `?format=bar`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Category header renders category name (`span[data-role="title"]`) and `Category actions` dropdown (`menus.title("Category actions")` at `categories/index.html:L20-41`) containing **only** `Star` / `Unstar` (`menus.star`)
- [ ] Description div (`div[data-role="description"]` at `categories/index.html:L105-108`) renders read-only with `data-editable="false"` and NO `title="Click to edit description"`
- [ ] **MUST NOT appear in `Category actions` menu (`categories/index.html:L21-40`):** `Rename`, `Edit description` / `Add description`, `Change default form` / `Set default form`, `Edit table inline` (all gated on `can_edit = category.allowed(Action.EDIT)`), and `Delete` (gated on `category.allowed(Action.DELETE)`)
- [ ] **MUST NOT appear in header `[data-role="actions"]` or body:** `+` New Page button (`categories/index.html:L52-59`), `#tools` / `CreatePage` drawer (`categories/index.html:L119`), and `div[data-role="default-form"]` editor (`categoryHeader.ts:L272`)
- [ ] **FilterBar (`filters.html:L230, L269-274`):** `Filters` (saved filters) and `+ Filter` triggers appear; `Save filter` button (`data-role="save-filter"`) **MUST NOT** appear (`entity.allowed(Action.EDIT)` is False); inside `saved-popover`, `data-role="saved-delete"` trashcan buttons (`filterBar.ts:L342`) and `"Unavailable saved filter"` rows (`filters/main.py:L185`) **MUST NOT** appear
- [ ] **Table (`#table`):** `td[data-editable="true"]` MUST NOT appear on any cell (`ColumnMixin.editable` returns `False` when `entity.readonly` is True at `column.py:L64`); desktop `td[data-column="delete"]` (`table.html:L125`) MUST be empty on every row
- [ ] **Mobile (`390×844`) — check for `cell.html:L80-85` permission leak:** Inspect `td[data-column="name"] > div > span.sm:hidden` inside `#table` rows — verify whether a delete trashcan button leaks on mobile cards despite `e.allowed(Action.DELETE)` being False
- [ ] **Top Navbar (`nav.html`):** AI assistant trigger **MUST NOT** appear (`AI=NONE`); `Admin` and `Analytics` **MUST NOT** appear in workspace `nav_menu()` (`nav.html:L183-200`)

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* `#table` prefetches/hydrates rows cleanly (`EntityIndex._scheduleTableLoading` at `index.ts:L89-91, L430-495` shows `Loading…` after 200ms if still loading), hides `Loading…` and displays default columns (`Name`, `Modified` per `CategoryTable` at `properties/category.py:L26-54`)
- [ ] *(Desktop)* `TableVisibility` (`th[data-column="selector"] button` at `table.html:L66-74`): toggles `tr[data-widget="TableVisibility"]` showing checkboxes for `Image`, `Name`, `Form`, `Description`, `Modified`, plus all `ColumnMixin` fields from `form_page_all_fields` (`rev-text`, `rev-tel`, `rev-num`, `rev-email`, `rev-date`, `rev-time`, `rev-link-out`, `rev-link-in`, `rev-location`, `rev-textarea`, `rev-checkbox`, `rev-conditional`, `rev-radio`, `rev-select-single`, `rev-select-multi`, `rev-table`, etc.); toggling columns updates table immediately and persists in `localStorage` (`columns-<hash>`)
- [ ] *(Desktop)* `TableSorting` (`sorting.ts:L84-386`): clicking column header sort/filter icons opens `tr[data-widget="TableSorting"]` with proper ordering labels (`A → Z`/`Z → A` for text, `Oldest → Newest`/`Newest → Oldest` for dates, `Earliest → Latest`/`Latest → Earliest` for time, `Low → High`/`High → Low` for numbers, `All/True/False` for checkboxes, `All/With/Without` for `Image`, categorical checkboxes for selects/radios); clicking an active column's filter icon clears that sort; state persists in `sessionStorage` (`sorts-<hash>`)
- [ ] *(Desktop & Mobile)* `EmbeddedTable` cell expand (`cell.html:L73-74`, `embeddedTable.ts:L213-313`): toggling `rev-table` (`2 rows` on `page_all_fields_populated`) expand chevron (`button[data-role="expand"]`) fetches `/forms/<page_key>/expand-table-cell/rev-table` and inserts `<tr data-embedded="true">` subtable cleanly; toggling again collapses without breaking row layout or mobile cards
- [ ] *(Desktop & Mobile)* `FilterBar` (`filterBar.ts`): `+ Filter` popover searches core fields (`Page Name`, `Description`, `In Categories`, `Has Document`, `Has Image`, `Public`, `Last Modified`) + `Forms` (`form_page_all_fields` fields); applying chips updates `#table` rows and match count (`N matches`); `Clear` restores full table; `Filters` popover lists and applies saved filters
- [ ] *(Desktop & Mobile)* Clicking a row (`lp-link` at `core.ts:L770-777`) navigates to the Page (`/pages/<key>`), while clicking `mailto:` email links or external URL cell links triggers the link directly without broken row navigation
- [ ] *(Desktop & Mobile)* Filtered route `/filters/<key>` (`filtered_page_index`): shows category name link back to `/categories/<key>?tool=filters` (`filtered_conditions` badges above table), omits description/`#tools`/`#filter-bar`, and displays `No matching pages found` (`table.html:L4-12`) when filter returns 0 rows
- [ ] *(Mobile)* `Table controls` button (`button[lp-show="table:MobileTableControls"]` at `categories/index.html:L46-51`) expands `#mobile-controls` (`table.html:L134-163`) showing `COLUMN | SORT | SHOW` header, per-column Sort button (only `data-visible="true"` when `ordering` is available & non-empty), Show toggle, and active sort status pill (`[data-role="sort-status"]`); tapping Sort opens inline `div.table-sort-panel` directly below that column row; resizing above `640px` hides `#mobile-controls` and resets sorting (`index.ts:L104-123`)

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`) across normal view, `#mobile-controls` open, `FilterBar` popovers open (`_clampPopover` at `filterBar.ts:L198-225`), and expanded `rev-table` embedded row
- [ ] Long title (`page_all_fields_empty`: `[Review] Page — Empty & Long Title Wrapping Test for Mobile and Desktop Headers`) wraps cleanly inside `td[data-column="name"]` (`tables.css:L364-373, 461-474`) on both desktop (`max-width: 22rem`) and mobile cards
- [ ] Touch targets on mobile (`#mobile-controls .action-icon-button` = `36×36px` at `buttons.css:L160-163`, `menu-trigger`, `Table controls` button) meet ≥ `36×36px`
- [ ] `Star` / `Unstar` in `Category actions` updates icon and `[data-role="star-label"]` cleanly; `button[data-toggle="visibility"]` and `TableVisibility` checkboxes have crisp contrast
- [ ] Zero console errors or failed network requests

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Newly unlocked `Category actions` menu items (`categories/index.html:L21-38`):** `Rename`, `Edit description` / `Add description`, `Change default form` / `Set default form` (`can_view_forms` is True), and `Edit table inline` (`data-desktop-only="true"`) appear on desktop; `Edit table inline` is hidden below `640px` (`content.css:L57-61`)
- [ ] **Newly unlocked Description inline click-to-edit (`categories/index.html:L105-108`):** `div[data-role="description"]` has `data-editable="true"` and hover/focus outline (`navigation.css:L216-222`)
- [ ] **Newly unlocked `CreatePage` drawer (`categories/index.html:L52-59, L119`; `pages/main.py:L501`):** `+` New Page header button (`lp-show="tools:CreatePage"`) and `#tools` (`CreatePage`) appear for `editor`; `Using Form` `FacetsBox` preloads `form_page_all_fields`, and `Forms In This Category` section appears if `related_forms` exists
- [ ] **Newly unlocked `TableEditor` inline cells (`column.py:L61-66`):** On `#table` rows, `Name`, `Checkbox`, and `input` (`text`/`date`/`time`/`number`/`email`/`tel`) cells carry `data-editable="true"`
- [ ] **Newly unlocked `FilterBar` save/delete (`filters.html:L269-274`, `filterBar.ts:L342-361`):** `Save filter` appears when chips are active; `saved-popover` shows `saved-delete` trashcan buttons and `"Unavailable saved filter"` entries when applicable
- [ ] **MUST NOT appear:**
  - `Delete` category item (`menus.delete("/")` at `categories/index.html:L40`, gated on `Action.DELETE`)
  - Desktop `td[data-column="delete"]` page delete buttons (`table.html:L125`, gated on `Action.DELETE`)
  - `Autofill` button / panel inside `CreatePage` (`categories/tools.html:L110`, gated on `current_user.access(AI.CREATE)`, false for `AI=ASK`)
  - `Add New Form: <name>` quick-create option inside `CreatePage` (`Using Form`) or `Default Form` `FacetsBox` (`search.py:L44-59` requires `Resource.FORMS` `Action.CREATE`)
  - `Admin` and `Analytics` in `nav.html` (`nav.html:L183-200`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Inline Category Rename (`categoryHeader.ts:L60-139`): clicking `Rename` opens inline input; `Enter`/`blur` patches `/categories/<key>/patch` (`schema_id="name"`), updates header + `document.title`; `Escape` or unchanged cancels
- [ ] *(Desktop & Mobile)* Inline Category Description (`categoryHeader.ts:L141-270`): clicking menu item or `[data-role="description"][data-editable="true"]` opens textarea + `Cancel`, `Save` (`Cmd/Ctrl+Enter`), and `Remove` (when non-empty)
- [ ] *(Desktop & Mobile)* Inline Category Default Form (`categoryHeader.ts:L272-424`): clicking `Change default form` / `Set default form` opens `FacetsBox` (`data-form-type="page"`, preloaded with current form) + `Remove`, `Cancel`, `Save`; saving patches `/categories/<key>/patch` (`schema_id="form"`) and reloads page (`window.location.reload()`) to sync table columns, filters, and `CreatePage`
- [ ] *(Desktop & Mobile)* `CreatePage` drawer (`pageInfo.ts:L334-434`): clicking `+` opens `#tools` drawer with `Name` focused, `Description`, `Using Form` (`Open` link + `Clear`), `Forms In This Category` pill buttons (`data-selected="true"` updates when selected), `?` help modal (`create_page`), and `Create Page` button; submitting with blank name shows validation error (`pages/main.py:L508-509`); valid submit prepends new row to `#table`, flashes row, resets form, and keeps focus in `Name`
- [ ] *(Desktop)* `TableEditor` inline table editing (`editor.ts`, `tables.css:L43-156, L163-325`):
  - Activating `Edit table inline` from `Category actions` sets `tbody[data-editing="true"]`, injects `<span data-role="table-edit-status">Editable</span>` and `<button data-role="table-edit-close">Done</button>` into `[data-role="actions"]`, and hides `+` New Page (`tables.css:L153-155`)
  - Non-editable columns (`Image`, `Form`, `Description`, `Modified`, `Textarea`, `Select`, `Radio`, `Link`, `Location`, `Table`, `Signature`) dim (`opacity: 0.55`, `pointer-events: none`)
  - Non-checkbox `data-editable="true"` cells (`Name`, `Text`, `Date`, `Time`, `Number`, `Email`, `Tel`) show dashed project-colored outline and cursor pointer; clicking opens inline input focused; `Enter` saves (`PATCH /pages/<key>/patch`), `Tab`/`Shift+Tab` saves and moves to next/prev editable cell (`editor.ts:L561-591`), `Escape` restores prior value without saving
  - Checkbox form cells (`rev-checkbox`) immediately render live `<input type="checkbox">` controls (`_commitPreparedCheckboxes` at `editor.ts:L297-402`) and save immediately on toggle
  - Verify `saving` (`bg-note-bg`, `inert`, `aria-busy="true"`), `saved` (green check icon + `bg-project-bg` clearing after `1200ms`), and `error` (`bg-delete-bg` + `[role="alert"]`) states, plus clicking `Done` closes edits and restores `+` New Page
- [ ] *(Mobile)* Verify clicking `+` New Page closes `#mobile-controls` (`index.ts:L237-249`) and clicking `Table controls` closes `#tools` (`index.ts:L263-274`); verify `Edit table inline` does not appear in mobile menu

### 2C. Consistency, Visual Polish & A11y
- [ ] `TableEditor` inline inputs (`height: 1.4em`, transparent background) fit inside table cells without shifting row heights or clipping validation errors (`[data-role="quick-edit-error"]`)
- [ ] When `TableEditor` is active, `Editable` pill and `Done` button align cleanly in header `[data-role="actions"]`; clicking `Escape` or `Done` cleanly exits edit mode and restores normal cell links
- [ ] `CreatePage` drawer (`#tools`) toggles `thead` sticky behavior (`index.ts:L128-136`) so sticky table headers do not collide with the open drawer

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Newly unlocked Delete Category (`categories/index.html:L40`):** `Category actions` menu now displays `Delete` (`menus.delete("/")`) separated by divider
- [ ] **Newly unlocked Page Delete buttons (`table.html:L125`):** Desktop `#table` rows show `td[data-column="delete"]` muted trashcan button (`Action.DELETE` allowed on pages)
- [ ] **Newly unlocked `Autofill` in `CreatePage` (`categories/tools.html:L110`, `common.html:L136-160`):** `CreatePage` submit group displays `Create Page` AND `Autofill` secondary button + expandable autofill file/instructions area
- [ ] **Newly unlocked `Add New Form` quick-create (`categories/tools.html:L95`, `categoryHeader.ts:L324`, `search.py:L44-59`):** Typing an unmatched form name in `CreatePage` (`Using Form`) or `Default Form` `FacetsBox` shows `Add New Form: <name>`
- [ ] **MUST NOT appear:** `Admin` and `Analytics` in top navbar `nav_menu()` (`nav.html:L183-200`)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* `Delete Page` modal (`delete/page.html:L1-17`): clicking trashcan on `page_disposable` (or a newly created test page) opens modal (`role="dialog"`, `aria-modal="true"`), keeps `Cancel` in header with **initial safe focus** (`modal.ts:L248-251`), dismisses on `Cancel`/`Escape`/backdrop; confirming `Delete <name>` shows spinner, deletes via `DELETE /pages/<key>/delete`, and removes row from `#table` (`reconcileChange`) *(Initial Cancel focus failed, see `[CAT-CREATOR-01]`.)*
- [ ] *(Desktop & Mobile)* `Delete Category` modal (`delete/category.html:L1-17`): clicking `Delete` in `Category actions` opens modal warning that all pages, tasks, documents, files, and attached users will be deleted, with `Cancel` receiving **initial safe focus** (test modal open/cancel on `category_all_fields`; only test actual deletion on a throwaway category created for testing, which redirects to `"/"`) *(Mobile Cancel focus failed, see `[CAT-CREATOR-01]`.)*
- [ ] *(Desktop & Mobile)* `CreatePage` `Autofill` toggle (`common.html:L140-159`): clicking `Autofill` hides primary submit group and reveals autofill dropzone/instructions + `Cancel Autofill` / autofill submit button cleanly on desktop and `390px` mobile
- [ ] *(Desktop & Mobile)* `Add New Form: <name>` quick-create inside `CreatePage` creates a `page` form inline and selects it

### 3C. Consistency, Visual Polish & A11y
- [ ] Delete confirmation modals (`delete/category.html`, `delete/page.html`) keep `Cancel` in header, handle long page titles cleanly, and focus `Cancel` on open *(Initial focus defect tracked in `[CAT-CREATOR-01]`.)*
- [ ] `TableEditor` + row deletion interaction: if a row is deleted while `TableEditor` had edits, `editor.releaseRows` (`indexTable.ts:L288-291`) cleans up without stale errors

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] All `creator` capabilities appear (`Rename`/`Description`/`Default Form`/`Delete`, `CreatePage` + `Autofill`, `TableEditor` inline edit, `FilterBar` save/delete, Page delete)
- [ ] **Admin restriction bypass (`entity.py:L452-458`, `index.py:L257-278`):** Pages using restricted forms, restricted `RelatedForms` pills, and restricted filter fields are all visible in `CategoryTable`, `CreatePage`, and `FilterBar`
- [ ] **Admin navbar chrome (`nav.html:L183-200`):** `Admin` and `Analytics` appear in workspace `nav_menu()`
- [ ] **Owner-only controls MUST NOT appear:** No owner-exclusive site-administration controls appear on `/categories/<key>`; verify only expected category/table/filter controls are present

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Full Category workflow (`TableVisibility` across all `form_page_all_fields` columns, `TableSorting`, `TableEditor`, `FilterBar` compound filter + save + `/filters/<key>` view, `CreatePage`, `EmbeddedTable` expand) operates without errors *(`Delete Page` handler glitch after `TableEditor` `Done` logged in `[CAT-ADMIN-01]`.)*
- [ ] *(Mobile)* All drawers (`CreatePage`), `#mobile-controls`, `FilterBar` popovers, and stacked cards behave cleanly at `390×844`

### 4C. Consistency, Visual Polish & A11y
- [ ] All visible surfaces conform to `REVIEW_GUIDE.md` spacing, contrast, icon usage, and touch target rules

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Full `admin` + `owner` privileges active across `/categories/<key>` and shared navbar chrome (`nav.html`)

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* End-to-end smoke check on `category_all_fields`: header menu actions, inline rename/description, `CreatePage`, `TableEditor` (edit text/date/number/checkbox, `Tab` navigation, `Escape` cancel, `Done`), `TableSorting` + `TableVisibility`, `FilterBar` + saved filter run (`/filters/<key>`), `EmbeddedTable` expand, and delete modal on disposable page
- [ ] *(Mobile)* End-to-end smoke check at `390×844`: `Table controls` (`#mobile-controls`), sort panels, `CreatePage` drawer, `FilterBar` popovers, stacked row cards, and `EmbeddedTable` expand

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero horizontal overflow, zero console errors, zero failed network requests
