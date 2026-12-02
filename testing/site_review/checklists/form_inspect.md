# Form Builder — Code-First Inspection Checklist

- **Slug:** `form`
- **Routes:** `/forms/<key>` (`forms.view`), `/forms/<key>/change` (`forms.form_change`), `/forms/<key>/update` (`forms.update`), `/forms/<key>/update/direct-upload` (`forms.update_direct`), `/forms/<key>/copy` (`forms.copy_form`), `/forms/<key>/copy/direct-upload` (`forms.copy_direct`), `/forms/<key>/delete` (`forms.delete`), `/forms/<key>/restrictions` (`forms.restrictions`), `/forms/create-schema` (`forms.create_schema`), `/forms/<key>/schema` (`forms.schema`) — `lagniappe/web/routes/forms/main.py`
- **Templates:** `forms/builder.html`, `forms/restrictions.html`, `forms/access_restrictions.html`, `delete/form.html`, plus shared `layouts/base.html`, `layouts/delete.html`, `menus.html`, `controls.html`
- **TypeScript Modules:** `src/script/views/builder/builder.ts`, `src/script/views/builder/changeStatus.ts`, `src/script/views/builder/config.ts`, `src/script/views/builder/controls.ts`, `src/script/views/builder/draft.ts`, `src/script/views/builder/draftDocument.ts`, `src/script/views/builder/migrations.ts`, `src/script/views/builder/types.ts`, `src/script/views/builder/panels/components.ts`, `src/script/views/builder/panels/condition.ts`, `src/script/views/builder/panels/elementSettings.ts`, `src/script/views/builder/panels/formSettings.ts`, `src/script/views/builder/panels/header.ts`, `src/script/views/builder/panels/model.ts`, `src/script/views/builder/conditions/base.ts`, `src/script/views/builder/conditions/columns.ts`, `src/script/views/builder/conditions/html.ts`, `src/script/views/builder/conditions/loader.ts`, `src/script/views/builder/conditions/modify.ts`, `src/script/views/builder/conditions/options.ts`, `src/script/views/builder/conditions/status.ts`, `src/script/views/builder/conditions/visibility.ts`, `src/script/forms/controls/accessRestrictions.ts`
- **Fixture URLs:**
  - `form_page_all_fields`: `http://127.0.0.1:5050/forms/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgICkrfH3CQw` (`[Review] All Field Types (Page)`)
  - `form_task_all_fields`: `http://127.0.0.1:5050/forms/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIDEuNudCAw` (`[Review] All Field Types (Task)`)
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] GCS direct-upload path (`forms/main.py:L164`, `forms/main.py:L202`, `builder.ts:L431-L457`) for draft `html` field images larger than `1024 * 1024` bytes (`1 MiB`) requires signed GCS upload sessions.
> - [ ] Live AI schema generation (`POST /forms/create-schema`, `forms/main.py:L293-L350`) and AI field-conversion migration execution depend on configured upstream AI credentials.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Condition panel `?` help buttons lack `lp-help`:** `conditions/base.ts:L139-L141` creates the condition-editor header `?` button with `data-role="help"` and `data-kind="help"`, but only `Modify` (`conditions/modify.ts:L46-L52`) attaches `lp-control="help"`, `lp-help="form_element_changes"`, and `aria-label`. In `Visibility`, `Status`, `Columns`, `Options`, and `HtmlEditor`, `builder.ts:L696-L697` only opens `HelpModal` when `button.hasAttribute("lp-help")`, making those `?` buttons unresponsive and unlabeled.
> - [ ] **Read-only Viewer sandbox allows local rename/drag:** `forms/builder.html:L140-L144` shows the `Read-only mode` banner and hides Save when `not can_edit_form`, intentionally letting `viewer` explore the builder and preview locally; however, `builder.ts:L714-L715` still lets clicking `#form-name-display` invoke `header.editFormName()` even though `can_edit_form` is `False` (check UX clarity and verify zero write calls).
> - [ ] **Seeded checkbox conditions (`visibility` / `status`) format:** `seed_review_fixtures.py:L56`, `L107`, `L113` seed checkbox conditions with `{"id": ..., "value": True}` without `"type": "checkbox"` or `"checked": True`. Before editing, `elementSettings.ts:L74-L86` renders blank target/label around `" has the value "`; upon the first schema change (`builder.ts:L291`, `migrations.ts:L39-L53`), `repairConditions()` strips those conditions because `condition.type === "checkbox"` is false and shows the persistent banner `"Conditions that depended on removed or incompatible choices were removed from this draft."`.
> - [ ] **Mobile vs. Desktop responsive split at `lg` (`1024px`):** `styles.builder.view` (`hidden ... lg:flex`, `styles.mjs:L16`) hides the entire 3-column desktop builder below `1024px`, while `#mobile-builder-preview` (`forms/builder.html:L174-L231`, `lg:hidden`) shows the `desktop-only-notice` banner and `#mobile-preview-panel` with `inert` (`header.ts:L183-L215`).
> - [ ] **Default `name` / `description` fields:** `model.ts:L23`, `L61-L67` separates `name` and `description` into `#default-panel` (stripping inner `<input>`/`<textarea>` previews), `elementSettings.ts:L596-L600` omits `Replace or Delete`, and `elementSettings.ts:L624-L625` locks their input type with `"This input's type cannot be changed."`.
> - [ ] **Saved-field edit locks & migration rules:** Saved fields lock `Input Type` behind `Replace or Delete` (`elementSettings.ts:L619-L636`), disable `Multiple` and `Link Type` (`elementSettings.ts:L638-L650`), and keep `Remove` enabled on saved options/columns with a warning tooltip (`elementSettings.ts:L651-L675`).
> - [ ] **Delete Form modal visibility filtering:** `responses.py:L1081-L1099` filters attached pages/tasks by `instance.allowed(Action.VIEW, user=current_user)` and caps listed links at 5 (`+ and N more`), so `creator` and `admin`/`owner` can see different attached-entity counts on the same form.

---

## 1. View Only (`review-viewer` — `FORMS=VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Route `forms.view` (`forms/main.py:L112-L114`) allows `viewer` (`Resource.FORM`, `Action.VIEW`) on both `form_page_all_fields` and `form_task_all_fields` with HTTP 200
- [ ] Must appear on Desktop (`1280×800`): `Read-only mode.` notice banner (`forms/builder.html:L140-L144`, `not can_edit_form`) stating `"You can explore the builder and preview changes, but your changes won't be saved."`
- [ ] Must appear on Desktop (`1280×800`): `Forms /` breadcrumb (`forms/builder.html:L68-L75`, `Resource.FORMS.allowed(Action.VIEW)`), form-type icon (`page` vs `form`/`task`), form title `#form-name-display`, Undo/Redo (`[data-role="draft-history"]`), `Preview` switch (`#preview-toggle`), 3-column workspace (`#components-column`, `#main-column`, `#settings-column`), and `?` help icons on `Components` (`form_components`) and `Settings` (`form_settings`)
- [ ] Must NOT appear on Desktop (`1280×800`): `Save` button (`forms/builder.html:L137`, `{% if can_edit_form %}`)
- [ ] Must NOT appear on Desktop (`1280×800`): `Form actions` dropdown menu `[lp-menu="title"]` (`Copy Form` / `Delete Form`, `forms/builder.html:L87-L104`, `{% if can_copy_form or can_delete_form %}`)
- [ ] Must NOT appear on Desktop (`1280×800`): `Form settings` gear button `[data-role="form-settings"]` (`forms/builder.html:L288`, `{% if can_generate_form or can_restrict_form %}`)
- [ ] Must NOT appear on Desktop (`1280×800`): `Generate` button / `#generate` form (`forms/builder.html:L301`, `{% if can_generate_form %}`) and `Access Restrictions` form (`forms/builder.html:L302`, `{% if can_restrict_form %}`)
- [ ] Must NOT appear on Desktop (`1280×800`): `title="Click to rename form"` and `cursor-text` hover affordance on `#form-name-display` (`forms/builder.html:L80-L81`)
- [ ] Must appear on Mobile (`390×844`): `#mobile-builder-preview` (`forms/builder.html:L174-L231`) with `Forms /` breadcrumb, `Back to Forms` link (`Resource.FORMS.allowed(Action.VIEW)`), `Go to Home` link, `[data-role="desktop-only-notice"]` (`"Editing is desktop-only"`), and `#mobile-preview-panel` with `inert`
- [ ] Must NOT appear on Mobile (`390×844`): Desktop `[lp-view][data-kind="builder"]` 3-column workspace (`styles.builder.view` `hidden ... lg:flex`)

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop — `form_page_all_fields`)* `Components` palette renders exactly 9 `PAGE_COMPONENTS` (`config.ts:L57-L67`): `Input`, `Link`, `Location`, `Text`, `Bookmark`, `Checkbox`, `Radio Group`, `Select`, `Table` (no `Todo List`, `Signature`, `Document`, `Status`)
- [ ] *(Desktop — `form_task_all_fields`)* `Components` palette renders all 12 `FORM_COMPONENTS` (`config.ts:L43-L56`): `Input`, `Link`, `Location`, `Text`, `Checkbox`, `Radio Group`, `Select`, `Table`, `Todo List`, `Signature`, `Document`, `Status` (no `Bookmark`)
- [ ] *(Desktop)* Verify local sandbox controls work without sending any `PUT /forms/<key>/update`, `POST /forms/<key>/copy`, `DELETE /forms/<key>/delete`, or `POST /forms/create-schema` requests: selecting fields in `#model-panel`, toggling `Preview` switch (`data-expanded="true"`, `#preview-panel` renders live `FormRenderer`), clicking `+` / dragging components, Undo/Redo, and inspecting `#settings-panel`
- [ ] *(Desktop)* Verify `#default-panel` shows/hides cleanly (`model.ts:L40-L68`): `data-visible="true"` only when `name` or `description` schema fields exist; inner inputs removed in `#default-panel` while appearing inside `#preview-panel`
- [ ] *(Desktop)* Verify `#form-name-display` click behavior (`builder.ts:L714-L715`) for `viewer`: confirm whether inline rename opens locally without persisting and emits zero network errors
- [ ] *(Desktop)* Verify unique-element guard (`model.ts:L22`, `components.ts:L75-L80`, `L94-L99`): adding a second `Status`, `Signature`, or `Bookmark` displays `"Only one <type> element is allowed per form"` in `#notification`
- [ ] *(Mobile)* Verify `#mobile-preview-panel` (`forms/builder.html:L220-L228`, `header.ts:L183-L215`) renders all fields of `form_page_all_fields` and `form_task_all_fields` inside `inert` container (cannot tab into or interact with preview controls; empty forms show `"This form does not have any fields yet."`)
- [ ] *(Mobile)* Verify `Back to Forms` and `Go to Home` links navigate cleanly and `#mobile-builder-preview` has no builder editing controls

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Desktop (`1280×800`) and Mobile (`390×844`) across both `form_page_all_fields` and `form_task_all_fields`
- [ ] In `#mobile-builder-preview`, `Back to Forms` and `Go to Home` link targets, long form titles (`break-words`), and read-only `inert` form elements (tables, radios, checkboxes, Document HTML content) wrap cleanly without clipping
- [ ] Condition-panel `?` help buttons (`conditions/base.ts:L140`) vs `Modify` (`conditions/modify.ts:L48`) and section `?` help modals (`form_components`, `form_settings`) match `REVIEW_GUIDE.md` accessibility and dismissal (`×` / `Escape`) standards
- [ ] Zero console errors or failed (`4xx`/`5xx`) network requests (especially zero unexpected `403` calls on read-only exploration)

---

## 2. Edit (`review-editor` — `FORMS=EDIT`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] Newly unlocked on Desktop (`1280×800`): `Save` button `[data-role="save-form"]` in header (`forms/builder.html:L17-L35`, `L137`, `can_edit_form = True`)
- [ ] Newly unlocked on Desktop (`1280×800`): `#form-name-display` has `title="Click to rename form"` and `cursor-text hover:bg-base-bg` (`forms/builder.html:L80-L81`)
- [ ] Must NOT appear: `Read-only mode.` notice banner (`forms/builder.html:L140`, `not can_edit_form` is False)
- [ ] Must NOT appear: `Form actions` dropdown menu (`Copy Form`, `Delete Form`, `forms/builder.html:L87`, `can_copy_form` and `can_delete_form` are False)
- [ ] Must NOT appear: `Form settings` gear button `[data-role="form-settings"]` (`forms/builder.html:L288`), `Generate` button & `#generate` form (`forms/builder.html:L301`, `current_user.access(AI.CREATE)` is False for `AI=ASK`), and `Access Restrictions` form (`forms/builder.html:L302`, `can_restrict_form` is False)
- [ ] Newly gated inside `Modify` (`Replace or Delete`, `conditions/modify.ts:L137-L162`): `<optgroup label="AI conversions">` items (e.g., Textarea -> Table/Todo, Table <-> Todo) render with `" (requires AI access)"` and `disabled = true` (`data-ai-conversion="false"`, `forms/builder.html:L244`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop — Header & Save States)* Verify `Save` button transitions (`header.ts:L89-L115`, `L272-L379`, `buttons.css:L243-L313`): clean `Saved` (`data-saved="true"`, `aria-disabled="true"`), dirty `Save` (`data-saved="false"`, `aria-disabled="false"`), in-flight `Saving…` (`aria-busy="true"`), and returned `Saved` state on `PUT /forms/<key>/update`
- [ ] *(Desktop — Inline Rename)* Click `#form-name-display`, verify `#form-name-input` focuses and selects text, test `Enter` (commits to draft, marks dirty) and `Escape` (restores `_originalName`, `header.ts:L381-L413`)
- [ ] *(Desktop — Draft Undo/Redo)* Verify Undo (`[data-role="undo-draft"]`, `Ctrl/Cmd+Z`) and Redo (`[data-role="redo-draft"]`, `Ctrl/Cmd+Shift+Z` / `Ctrl/Cmd+Y`, `builder.ts:L635-L656`) enable/disable accurately, group consecutive title/placeholder typing (`builder.ts:L301-L303`, `elementSettings.ts:L423`), and restore focus when reopening dialogs
- [ ] *(Desktop — Components & Reordering)* Test adding components via both `+` button click (`components.ts:L85-L108`) and Sortable drag-and-drop into `#model-panel` (`model.ts:L73-L100`); reorder elements and verify `updateSchemaOrder()` updates schema & dirty state
- [ ] *(Desktop — Element Settings)* Inspect all setting sections in `#settings-panel` (`elementSettings.ts:L371-L385`, `config.ts:L106-L147`):
  - `Title`, `Placeholder`, `Required`, `Default` (`checked` for checkbox), `Multiple` (disabled if saved, `elementSettings.ts:L638-L650`), `Input Type` (`Text`/`Phone Number`/`Number`/`Email`/`Date`/`Time` for unsaved `input`, locked notice `"Click Replace or Delete in order to change this input's type."` for saved `input` or `"This input's type cannot be changed."` for `name`/`description`, `elementSettings.ts:L619-L636`), `Link Type` (`External`/`Internal`, disabled if saved)
  - `Options` list (`radio`/`select`), `Columns` list (`table`), `Visibility` list, `Status` list: test `+` Add, clicking row button to Edit, `Move up` / `Move down` disabled bounds on first/last items (`elementSettings.ts:L114-L120`, `L150-L156`), and `Remove` trash button (`Remove item` / `Remove condition`)
- [ ] *(Desktop — Every Condition Editor)* Test opening and saving/closing all 6 condition panels (`conditions/loader.ts:L5-L12`, `condition.ts:L43-L93`):
  1. `Visibility` (`conditions/visibility.ts`): error banner when no `radio`/`checkbox`/`select` exists; target `SelectBox`, checkbox `"is checked"` vs radio/select option picker (`"The target element must have at least one option."` error if target has 0 options, `base.ts:L279`), `Add/Update Visibility Condition`
  2. `Status` (`conditions/status.ts`): `status` field target selector, value selector, `Status Message` input, `Add/Update Status Message`
  3. `Columns` (`conditions/columns.ts`): `Column Type` (`CONFIG.TABLE_COLUMNS` 9 types; filters to non-AI conversions for saved columns + shows conversion notice `columns.ts:L87-L94`), `Column Name`, `Add/Update Column`
  4. `Options` (`conditions/options.ts`): `Option Name`, validation on empty name, `Add/Update Option`
  5. `HtmlEditor` (`conditions/html.ts`, `draftDocument.ts`): `expand = true` widens `#main-column` (`data-expanded="true"`), TipTap `DraftDocument` editor loads `htmlFields[id]`, updates draft dirty state on edit, supports draft images (`blob:` -> `draft-image:<uuid>`)
  6. `Modify` (`conditions/modify.ts`): `Replace With` `SelectBox` with deterministic conversions enabled (`Convert` disabled until chosen, live `aria-live` conversion description, `"This component type cannot be converted"` for non-convertible fields like `html`/`status`/`signature`/`in` link), `Delete` button removes element and reopens `#form-settings-panel`
- [ ] *(Desktop — Preview Switch)* Toggle `#preview-toggle` ON/OFF (`header.ts:L217-L270`): hides `#components-column`, `#settings-column`, `[data-role="draft-history"]`, `#model-panel`, `#default-panel`, and `#condition-panel`; switches `h2` from `Fields` to `Preview`; renders live `FormRenderer` with unsaved draft fields, `Visibility`/`Status` rules, and `previewHtml` images
- [ ] *(Desktop — Stale Conflict & Migration Status)* Verify `FormChangeStatus` (`changeStatus.ts:L28-L153`) inert-locks workspace panels when `pending_change` is active, displays `Schema migration in progress, Save temporarily disabled`, or shows `Form update needs attention.` + `Retry` on failure; verify `409 stale_form_draft` displays `Open saved form` link (`header.ts:L139-L157`)
- [ ] *(Mobile)* Verify `#mobile-builder-preview` (`390×844`) remains read-only `inert` with `desktop-only-notice` even for `editor`, and dynamically syncs if resizing below `1024px` (`header.ts:L185-L194`)

### 2C. Consistency, Visual Polish & A11y
- [ ] `Save` button maintains focus across save completion and stays in tab order with `aria-disabled="true"` when saved or offline (`builder.ts:L268-L284`, `header.ts:L351-L370`)
- [ ] Component palette `+` buttons (`size-6`), settings item row buttons, move up/down/trash toggles (`size-5`), and condition headers check clean alignment, focus rings (`focus-visible:outline-2`), and contrast
- [ ] Confirm `DraftDocument` TipTap editor toolbar/content inside `#condition-panel` does not overflow `#main-column` at `1280×800`
- [ ] Verify `Visibility`, `Status`, `Columns`, `Options`, and `HtmlEditor` header `?` buttons vs `Modify` (`lp-help`) and `×` close buttons (`ConditionPanel.close`)

---

## 3. Create (`review-creator` — `FORMS=CREATE`, `AI=CREATE`, `is_admin=False`)

### 3A. Permission & Visibility Gate
- [ ] Newly unlocked on Desktop (`1280×800`): `Form actions` `[lp-menu="title"]` menu button next to title (`forms/builder.html:L87-L104`, `can_copy_form` and `can_delete_form` are True) containing `Copy Form` (`data-action="copy-form"`) and `Delete Form` (`lp-delete`, `menus.delete`)
- [ ] Newly unlocked on Desktop (`1280×800`): `Form settings` gear button `[data-role="form-settings"]` (`forms/builder.html:L288`, `can_generate_form = True`) and `#form-settings-panel` containing `Generate` button + `#generate` form (`forms/builder.html:L37-L63`, `L301`)
- [ ] Newly unlocked inside `Modify` (`Replace or Delete`, `conditions/modify.ts:L137-L215`): `<optgroup label="AI conversions">` items are enabled (`option.disabled = false`, labeled `"<Type> (requires AI)"`, `data-ai-conversion="true"`), and selecting one reveals `Conversion instructions (optional)` textarea (`maxLength=4000`)
- [ ] Must NOT appear: `Access Restrictions` form (`forms/restrictions.html`) inside `#form-settings-panel` (`forms/builder.html:L302`, `can_restrict_form = Resource.SITE.allowed(Action.PERMISSIONS)` is False)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop — Copy Form)* Open `Form actions` menu (`EntityMenu`), click `Copy Form` (`builder.ts:L719-L799`): verifies `POST /forms/<key>/copy` with current draft/images, disabled/`aria-busy` state while copying, redirect to new form URL (or persistent `"Copy created. Your later draft edits are still here. Open copy"` link if edited mid-flight)
- [ ] *(Desktop — Delete Form Modal)* Open `Form actions` menu -> `Delete Form` -> `GET /l/delete/<key>` renders `delete/form.html`:
  - When unattached (`not num_instances`): displays `"Are you sure you want to delete this form? If it is attached to any tasks or pages, the submission data generated using it will become inaccessible."`
  - When attached (`num_instances > 0`): displays linked page/task titles (`instance_link`, up to 5 visible + `", and N more"` when `> 5`), filtered to entities `creator` has `Action.VIEW` on (`responses.py:L1083-L1099`)
  - Verify clicking `Delete <Form Name>` submits `DELETE /forms/<key>/delete` and redirects to `data-return-url` (`/forms/index`)
- [ ] *(Desktop — AI Form Generation)* Click `Generate` button (`formSettings.ts:L91-L103`) to expand `#generate` form (`textarea[name="description"]` focused); click `Cancel` to collapse and clear; submit empty description to verify `"Please enter a description"` status error; submit valid description (`POST /forms/create-schema`) to verify `Thinking...` -> `Generated` and `builder.restoreDraft()` updates, plus stale/mid-flight conflict message (`"Your draft changed while generation was running. Regenerate using your current draft."` + `Regenerate` label, `formSettings.ts:L213-L225`)
- [ ] *(Desktop — Switching Settings vs Element Settings)* Select a field in `#model-panel` (hides `#form-settings-panel`, shows `#settings-panel`), then click `Form settings` gear button (`builder.ts:L698-L700`) to deselect element and return to `#form-settings-panel`
- [ ] *(Mobile)* Verify `#mobile-builder-preview` (`390×844`) does NOT leak `Form actions` menu (`Copy Form` / `Delete Form`), `Generate`, or desktop builder panels

### 3C. Consistency, Visual Polish & A11y
- [ ] `Delete Form` modal (`delete/form.html`, `layouts/delete.html`) keeps neutral `Cancel` button (`[lp-control="close"]`) in header and receives initial focus on open (`modal.ts:L248-L251`); long attached entity names wrap cleanly inside the alert box
- [ ] `Form actions` dropdown menu (`EntityMenu`) supports keyboard navigation (`ArrowDown`/`ArrowUp`/`Enter`/`Escape`/`Tab`) and restores trigger state on close
- [ ] `#generate` `Generate` / `Cancel` buttons use consistent `.action-button` spacing and `aria-live="polite"` error/status announcements (`formSettings.ts:L44-L46`)

---

## 4. Admin (`review-admin` — `is_admin=True`, `is_owner=False`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] Newly unlocked on Desktop (`1280×800`): `Access Restrictions` form (`forms/restrictions.html`, `forms/access_restrictions.html`) inside `#form-settings-panel` (`forms/builder.html:L302`, `can_restrict_form = Resource.SITE.allowed(Action.PERMISSIONS)` is True)
- [ ] All Creator capabilities (`Save`, `Copy Form`, `Delete Form`, `Generate`, AI conversions) remain visible and enabled
- [ ] `Delete Form` modal (`responses.py:L1087`) shows ALL attached pages/tasks (since `admin` has `Action.VIEW` across all entities, including restricted ones)
- [ ] Must NOT appear: any Owner-only controls (none exist specifically in `forms/builder.html`, `forms/restrictions.html`, or `forms/main.py` — verify parity with Owner except non-form global chrome)

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop — Access Restrictions)* Inspect `forms/restrictions.html` + `forms/access_restrictions.html` + `accessRestrictions.ts`:
  - `Administrators only` checkbox (`input[name="admin"]`, checked when `restricted_to.stored == ['admin']`)
  - `Group Restrictions` combobox (`input[data-index="group"][data-role="restrict-group-input"]` backed by `FacetsBox`, `accessRestrictions.ts:L30-L35`)
  - Selecting a group (e.g. `[Review] Staff Group`) unchecks `Administrators only`, appends `<li class="styles.form.restriction">` with hidden `group-key`, group name, and `×` remove button (`data-role="remove-restriction"`), prevents duplicate additions, and clears combobox (`accessRestrictions.ts:L48-L87`)
  - Checking `Administrators only` clears `[data-role="restricted-group-list"]` and clears the group combobox (`accessRestrictions.ts:L89-L102`)
  - Clicking `×` remove button removes that group row from `[data-role="restricted-group-list"]`
  - Clicking `Save Restrictions` submits `PUT /forms/<key>/restrictions`, transitions button `Save Restrictions` -> `Saving` -> `Saved`, and handles dirty re-edits while in flight (`formSettings.ts:L117-L158`) *(Button stayed stuck on `Saving` `[disabled]`, see `[FORM-ADMIN-01]`.)*
- [ ] *(Mobile)* Verify `#mobile-builder-preview` (`390×844`) does NOT expose `Access Restrictions` or desktop editing controls

### 4C. Consistency, Visual Polish & A11y
- [ ] `Access Restrictions` card (`bg-kind-bg p-4 outline-2 outline-kind-default` with `data-kind="user"`) uses consistent `user` theme accent, `group` icon, `×` remove button (`close` icon, not trashcan, though `data-kind="delete"` hover), and clean truncation on long group names (`truncate`)
- [ ] `FacetsBox` group dropdown inside `#form-settings-panel` positions cleanly without clipping against `#settings-column` edges

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Verify full access to `form_page_all_fields` and `form_task_all_fields`, including `Save`, `Form actions` (`Copy Form`, `Delete Form`), `Generate`, AI conversions, and `Access Restrictions` (`Administrators only` + `Group Restrictions`)

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Full end-to-end sanity pass on both `form_page_all_fields` and `form_task_all_fields`: add/edit/reorder fields, test all 6 condition panels, toggle `Preview`, rename form, `Undo`/`Redo`, save/update `Access Restrictions`, test `Copy Form` (and/or inspect `Delete Form` modal without deleting review fixtures!)
- [ ] *(Mobile)* Full-privilege sanity check at `390×844` verifying read-only `inert` `#mobile-preview-panel` and `desktop-only-notice`

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero horizontal overflow, consistent `form` (`#` / purple) vs `user` accent tokens, crisp keyboard focus indicators, and zero console/network errors
