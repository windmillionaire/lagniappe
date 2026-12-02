# Ingress & Import Data — Code-First Inspection Checklist

- **Slug:** `ingress`
- **Routes:** `/admin`, `/l/get/ingress`, `/files/ingress`, `/files/ingress/direct-upload`, `/files/<key>` (for `kind="ingress"`), `/files/ingress/<key>/stage`, `/files/ingress/<key>/update`, `/files/ingress/<key>/next`, `/files/ingress/<key>/import`, `/files/ingress/<key>/stop`, `/files/ingress/<key>/delete-imported`, `/files/ingress/<key>/get-page-form`, `/files/<key>/delete`, `/process/ingress` (`lagniappe/web/routes/files/ingress.py`, `lagniappe/web/routes/home/admin.py`, `lagniappe/web/routes/files/main.py`, `lagniappe/web/routes/process/main.py`)
- **Templates:** `home/ingress.html`, `files/ingress.html`, `files/stages.html`, `files/status.html`, `files/status/assign.html`, `files/status/form.html`, `files/status/parent.html`, `files/status/results.html`, `files/status/verify.html`, `delete/ingress.html`, `delete/ingress_imported.html`, `home/admin.html` (`ingress` tab), `files/file.html` & `files/info.html` (`kind="ingress"`)
- **TypeScript Modules:** `src/script/widgets/ingress.ts`, `src/script/widgets/ingressUpload.ts`, `src/script/views/file.ts`
- **Fixture URLs:** `http://127.0.0.1:5050/admin` (`admin_index`, Import Data tab) -> upload CSV -> `/files/<ingress_key>`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] **Cloud Tasks async batch execution & polling:** Locally (`CONFIG.local` in `files/ingress.py:L155-158`), `POST /files/ingress/<key>/import` executes batches synchronously in-request; on deployed App Engine (`files/ingress.py:L160-185`, `process/main.py:L247-310`), it enqueues `/process/ingress` via Cloud Tasks and relies on `ImportData.syncPollingSubscription()` (`ingress.ts:L646-673`), `Stop Import` / `Restart Import` mid-run (`ingress.ts:L155-171`), and the completion notification `"Data import complete for <file.name>"`.
> - [ ] **Direct GCS CSV upload:** `POST /files/ingress/direct-upload` (`files/ingress.py:L70-73`) issues GCS signed URLs in production rather than multipart fallback.
> - [ ] **Inbound email / GCS intake:** If external ingress/email triggers exist in deployed GCP configuration, test live delivery separately.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Delete Imported Records modal auto-focus bug risk:** In `ImportData._deleteImported()` (`ingress.ts:L709`), the script explicitly calls `deleteButton.focus()` on `[data-role="delete-imported"]` inside `delete/ingress_imported.html`, violating `REVIEW_GUIDE.md` safe-focus rule (`[lp-control="close"]` `Cancel` must receive initial focus).
> - [ ] **Mobile wizard layout (`390×844`):** `files/ingress.html:L17` uses `flex flex-row` with `basis-1/3` (`[data-role="stage"]`) and `basis-2/3` (`[data-role="progress"]`) with NO `flex-col sm:flex-row` breakpoint — verify whether side-by-side stages + form/tables clip or overflow horizontally on `390×844`!
> - [ ] **Permission boundary mismatch risk on `/l/get/ingress`:** `/admin` and `/files/ingress/*` require `Resource.SITE` (`is_admin`/`is_owner`), and `/files/<ingress_key>` requires `Ingress.required` (`"site"`), returning `403` for non-admins; however `GET /l/get/ingress` (`home/main.py:L48-62`) uses `@home_permission` without an explicit `Resource.SITE` check — verify non-admin direct fetch behavior.
> - [ ] **Conditional wizard branches:** `CHOOSE_PARENT` shows `[data-section="create-model"]` only when picking an existing `project` (not `model`, `ingress.ts:L520-533`); `CHOOSE_FORM` shows `default_form_choice` only when `file.parent.kind in ['category', 'model'] and not file.parent.form` (`form.html:L74`); `VERIFY_IMPORT` shows `[data-section="page-index-field"]` only when `entity_type == 'task' and not verify.field_map.name` (`verify.html:L38`); `RESULTS` shows `Delete All` only when `imported_count > 0` (`results.html:L9`).
> - [ ] **Empty state vs. populated state on `/admin` Import Data tab:** Empty `IngressList` renders `empty_import_list_item()` (`home/ingress.html:L21-35`) with `Import CSV` button (`lp-show="ingress:IngressFileUpload"`), while populated list shows `imported_file` rows (`Rows:`, `Columns:`, and `controls.delete`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Admin / Import Data entry MUST NOT appear:** `nav.html:L192-200` hides `Admin` (`Resource.SITE.allowed(Action.EDIT)` is `False`).
- [ ] **Direct `/admin` and `/files/ingress*` routes MUST return 403:** `GET /admin` (`home/admin.py:L16`), `GET /files/ingress` (`files/ingress.py:L33`), `POST /files/ingress/direct-upload` (`L71`), and `GET /files/<ingress_key>` (`files/main.py:L33` + `Ingress.required` `["site"]`, `ingress.py:L45`) must return `403`.
- [ ] **Spot-check `/l/get/ingress`:** Verify whether `GET /l/get/ingress` (`home/main.py:L48-62`) leaks imported spreadsheet filenames/counts to non-admins or blocks properly.

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Direct navigation to `/admin` or `/files/ingress?...` renders `Error 403` (`errors/403.html`) cleanly.
- [ ] *(Mobile)* Direct navigation to `/admin` at `390×844` renders `Error 403` with zero horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`
- [ ] Zero leaked ingress markup or uncaught JS console errors

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Admin / Import Data MUST NOT appear:** `nav.html:L192-200` hides `Admin`.
- [ ] **Direct `/admin`, `/files/ingress*`, and `/files/<ingress_key>` MUST return 403:** `Resource.SITE` and `Ingress.required` (`"site"`) deny non-admins (`files/ingress.py:L33`, `permissions.py:L87-99`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `/admin` or an ingress file URL renders `Error 403`.
- [ ] *(Mobile)* Direct navigation to `/admin` at `390×844` renders `Error 403` with zero horizontal overflow.

### 2C. Consistency, Visual Polish & A11y
- [ ] Confirm `editor` cannot see `Import Data` anywhere in Home or nav menus

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Admin / Import Data MUST NOT appear:** `MODELS=CREATE` does not grant `Resource.SITE`; `nav.html:L192-200` hides `Admin`.
- [ ] **Direct `/admin`, `/files/ingress*`, and `/files/<ingress_key>` MUST return 403:** Verified against `@permission(Resource.SITE)` (`files/ingress.py`) and `Ingress.required` (`ingress.py:L45`).

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `/admin` or `/files/<ingress_key>` renders `Error 403`.
- [ ] *(Mobile)* Direct navigation to `/admin` at `390×844` renders `Error 403` cleanly.

### 3C. Consistency, Visual Polish & A11y
- [ ] Confirm `creator` sees zero ingress uploaders or file import triggers

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **`Import Data` tab MUST appear in `/admin`:** `home/admin.html:L33-40,99-118` renders `Import Data` tab icon (`data-kind="file"`) and `IngressList` (`lp-load` `/l/get/ingress`).
- [ ] **`+ Import` sub-toggle MUST appear only when `Import Data` tab is active:** `home/admin.html:L52-62` (`lp-show="ingress:IngressFileUpload"`, `data-visible="false"` initially; revealed by `NavElement._setSubToggleVisibility`, `nav.ts:L129-138`).
- [ ] **Full ingress wizard & File view MUST appear at `/files/<ingress_key>`:** `files/file.html:L12-13,58-66,184-185` opens `ingress` tab (`ImportData`) by default with `max-w-7xl` width (`L159`), `File actions` menu (`Star`, `Delete` via `file.allowed(Action.DELETE)`), `Download` button (`L42-48`), and `File Info` tab (`L89-96,190`). *(`Download` returned 404, see `[INGR-ADMIN-01]`.)*

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Empty state (`home/ingress.html:L21-35`):** When no ingress files exist, `IngressList` displays `"No spreadsheets imported yet"` and `"Import CSV"` CTA (`lp-show="ingress:IngressFileUpload"`); clicking `"Import CSV"` or `+ Import` opens `IngressFileUpload` (`data-visible="true"`) and shows Help (`?` `import_data`) & Close (`×`) controls.
- [ ] *(Desktop)* **CSV Upload (`ingressUpload.ts`):** Dropzone shows `"Drop a file here or click to upload. Only CSV files are supported."`, supports paste/upload menu (`paste`), rejects non-CSV files with error message (`files/ingress.py:L45-46`), reveals hidden submit button (`Upload File` -> `Uploading` -> `Uploaded`) upon attachment, prepends new `imported_file` item (`Name`, `Rows:`, `Columns:`, `Delete` icon) into `IngressList`, and collapses upload drawer (`L47-54`).
- [ ] *(Desktop)* **Stage 1 — `PROCESS_CSV` (`files/status.html:L29-44`, `files/stages.html`):** Displays `Row Count`, `Columns Found` badges, stage indicator (`question` icon + `Save & Continue`), and `Save & Continue` button (`[data-role="next"]`); verify clicking `Save & Continue` shows `"Processing..."` with `aria-busy="true"` (`ingress.ts:L133-138,197-199`).
- [ ] *(Desktop)* **Stage 2 — `CHOOSE_TYPE` (`files/status.html:L46-72`):** Radio options `Each row represents a page` (`page`) and `Each row represents a task` (`task`); verify selection auto-patches via `PATCH /files/ingress/<key>/update` (`ingress.ts:L255-275`).
- [ ] *(Desktop)* **Stage 3 — `CHOOSE_PARENT` (`files/status/parent.html`):** For `page`, shows `Create a new category` (`parent-name`) vs `Add to an existing category` (`FacetsBox` `[data-index="category"]`); for `task`, shows `Create a new project` vs `Add to an existing project` (`FacetsBox` `[data-index="project"]`), and dynamically reveals `[data-section="create-model"]` (`Model Name`) ONLY when an existing `project` (not an existing `model`) is selected (`ingress.ts:L509-533`). Verify radio toggle clears the hidden branch's inputs/combobox (`ingress.ts:L342-372`).
- [ ] *(Desktop)* **Stage 4 — `CHOOSE_FORM` (`files/status/form.html`):** Radio toggle `Create a new form` (`form-name`) vs `Use an existing form` (`FacetsBox` `[data-index="form"][data-form-type]`); verify `[data-role="default-form"]` checkbox (`Set this form as the default form for <parent>`) renders ONLY when `file.parent.kind in ['category', 'model'] and not file.parent.form` (`form.html:L74`).
- [ ] *(Desktop)* **Stage 5 — `ASSIGN_COLUMNS` (`files/status/assign.html`):** Displays `Form:` link, guidance bullets (including 2 extra task-specific bullets when `entity_type == "task"`, `L48-70`), and `Column | Field | Ignore` table with `SelectBox` per column. Toggling `Ignore` (`ignore-<col_id>`) applies `opacity-50 pointer-events-none` and clears the row's `SelectBox` (`ingress.ts:L548-578`).
- [ ] *(Desktop)* **Stage 6 — `VERIFY_IMPORT` (`files/status/verify.html`):** Shows `Category`/`Project`/`Model Task`/`Form` links, `Column Mapping` table with `fuzzy-<field_id>` checkboxes ONLY on `fuzzy_import` fields (`L66-75`). For `task` imports without `name` mapped (`L38`), shows `[data-section="page-index-field"]` (`Match to page name` vs `Match to a page form field`, `Page Form` `FacetsBox`, `Source` & `Destination` `SelectBox`es reloading dynamically via `/files/ingress/<key>/get-page-form`, and `fuzzy-page` checkbox). Verify `set-stage` clickable back-navigation in left stage rail (`files/stages.html:L15-20`, `ingress.ts:L145-152`).
- [ ] *(Desktop)* **Stages 7–8 — `IMPORTING` & `COMPLETED` (`files/status/results.html`, `files/stages.html:L28-40`):** Clicking `Import` (`[data-role="import"]`) runs import (`Starting Import...`), transitions to `Import Complete` (or `Importing` with `Stop Import` / `Restart Import`), lists created entities with `format_name`, `controls.delete()`, warnings `<pre>`, `History Recorded`, or error/row `<pre>`.
- [ ] *(Desktop)* **Delete modals (`delete/ingress.html` & `delete/ingress_imported.html`):**
  - Clicking `controls.delete` on `IngressList` or `File actions > Delete` opens `delete/ingress.html` (safe focus on `Cancel` `[lp-control="close"]`, `modal.ts:L248-251`) and deletes the ingress file without deleting imported records.
  - Clicking `Delete All` (`[data-role="delete-imported"]`, visible when `imported_count > 0`, `results.html:L9-17`) opens `delete/ingress_imported.html` (`modal.ts` + `ingress.ts:L680-710`) — verify which button receives initial focus (`ingress.ts:L709` calls `deleteButton.focus()`!) and confirm `DELETE` removes imported entities and refreshes stage results.
- [ ] *(Mobile)* At `390×844`, verify `/admin` `Import Data` tab (`mobile_nav` `+` icon-only sub-toggle, `IngressFileUpload` dropzone, `IngressList` items) AND `/files/<ingress_key>` wizard (`files/ingress.html:L17` `flex-row` `basis-1/3` + `basis-2/3`, `Assign Columns` table, `Verify Import` table & `Source`/`Destination` flex row) for clipping, crushed columns, or horizontal overflow!

### 4C. Consistency, Visual Polish & A11y
- [ ] Verify initial focus on `delete/ingress.html` lands on neutral `Cancel` (`[lp-control="close"]`) and check `delete/ingress_imported.html` focus bug (`ingress.ts:L709`)
- [ ] Verify `Assign Columns` and `Verify Import` tables, `SelectBox` dropdowns, and `FacetsBox` popovers do not clip inside `max-h-[75vh] overflow-y-auto` (`files/ingress.html:L21`)
- [ ] Verify stage icons (`error`, `success`, `x`, `spinner`, `question`) and `Import` / `Stop Import` / `Restart Import` / `Save & Continue` button states follow `REVIEW_GUIDE.md`
- [ ] Zero horizontal overflow on mobile (`390×844`) where unintended; zero uncaught console errors or failed requests *(Desktop/mobile defects logged in `[INGR-ADMIN-01]`..`[INGR-ADMIN-05]`.)*

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **All Admin ingress surfaces MUST appear identically** (`Resource.SITE` grants identical access to `is_admin` and `is_owner`, `permissions.py:L98-99`).

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Spot-check `/admin` `Import Data` tab and `/files/<ingress_key>` `File Info` tab + `Import` wizard parity with `Admin`.
- [ ] *(Mobile)* Spot-check `390×844` parity for `/admin` `Import Data` tab and `/files/<ingress_key>`.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check of ingress list, wizard stages, and delete confirmations with zero console or network errors
