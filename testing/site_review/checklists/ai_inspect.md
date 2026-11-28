# AI Assistant & Plans — Code-First Inspection Checklist

- **Slug:** `ai`
- **Routes:** `/`, `/l/get/tools`, `/tools/ai`, `/tools/ai/direct-upload`, `/tools/reports/<key>`, `/tools/reports/<key>/run`, `/tools/reports/<key>/revise`, `/tools/reports/<key>/retry-generation`, `/tools/reports/<key>/actions/<int:action_index>/skip`, `/tools/reports/<key>` (`DELETE`), `/tools/reports/executed` (`DELETE`), `/tools/operations/<job_key>/cancel`, `/tools/autofill/<key>/revise`, `/tools/api-plan/<plan_hash>` (`lagniappe/web/routes/tools/main.py`, `lagniappe/web/routes/tools/preview.py`, `lagniappe/web/routes/home/main.py`)
- **Templates:** `tools/report.html`, `delete/report.html`, `delete/executed_reports.html`, `home/tools.html`, `home/home.html` (`#tools`), `common.html` (`generate`, `autofill`), `controls.html` (`edited_marker`)
- **TypeScript Modules:** `src/script/views/report.ts`, `src/script/widgets/tools.ts`, `src/script/widgets/home/lists.ts` (`ToolReportList`), `src/script/elements/autofill.ts`, `src/script/elements/editor/options/generateText.ts`, `src/script/views/home.ts`
- **Fixture URLs:** `http://127.0.0.1:5050/` (`home`), `http://127.0.0.1:5050/categories/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIDEw_HlCgw` (`category_all_fields`), `http://127.0.0.1:5050/projects/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIC4_fDUCQw` (`project_review`), `http://127.0.0.1:5050/forms/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgICkrfH3CQw` (`form_page_all_fields`), `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICY-c7BCQw` (`page_all_fields_populated`), plus dynamic `/tools/reports/<report_key>`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] **Live AI email intake (`CONFIG.AI_EMAIL_PUBLIC.enabled`):** Sending inbound emails to `CONFIG.AI_EMAIL_PUBLIC.addresses.ai` and verifying `email-submission` `<details>` (`tools/report.html:L312-343`) and acceptance receipt / reply-to-start-new-request flows requires deployed inbound email handling.
> - [ ] **Direct GCS uploads in `CreateToolReport` & `AutofillUpload`:** `POST /tools/ai/direct-upload` (`tools/main.py:L182-185`) issues GCS signed URLs on deployed App Engine.
> - [ ] **External API / MCP plan origin (`origin == "api"`):** `/tools/api-plan/<plan_hash>` (`tools/preview.py:L26-43`) and `api-submission` `<details>` (`tools/report.html:L344-358`) require an external API/MCP client submission (or seeded API report).
> - [ ] **Live Deferred Queue timings & polling recovery:** Real App Engine Cloud Tasks worker execution vs local execution (`deferred_phase`, `deferred_elapsed`, `recovering` state in `tools/report.html:L367-385` and `home/tools.html:L216-234`).

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Home `#tools` (`Plans & Reports`) visible to `AI=NONE` (`review-viewer`)!** `home/home.html:L68` checks `{% if CONFIG.AI_ENABLED and not current_user.is_public %}` WITHOUT checking `current_user.access(AI.ASK)` — only the `+` (`CreateToolReport`) button (`L95`) and `create_report()` drawer (`L104`) are gated on `AI.ASK`, and `/l/get/tools` (`home/main.py:L51`) only blocks `is_public`! Inspect whether `review-viewer` (`AI=NONE`) sees an empty `Plans & Reports` toggle on Home or if it should be hidden.
> - [ ] **`AI=ASK` vs. `AI=CREATE` capability split:**
>   - `AI=ASK` (`editor`) unlocks `Create a Plan` (`CreateToolReport`) + `Revise Response` (`tools/report.html:L254,256`) + `Retry generation` (`L262`, non-corrections), while `planner.py:L140-141` sets `allowed_actions = ()` when `not user.access(AI.CREATE)`.
>   - `AI=CREATE` (`creator`/`admin`/`owner`) additionally unlocks `Run safe changes automatically` (`home/tools.html:L39`, when `auto_execute_site_enabled()` is True), corrective plans (`tools/report.html:L256,382-383`), `Generate` toggle on Category/Project/Form Builder (`home/categories.html:L19`, `home/projects.html:L18`, `forms/builder.html:L14`), `Autofill` (`common.html:L136`, `categories/tools.html:L110`, `pages/info.html:L354`, `pages/tasks.html:L253`), TipTap `generateText` (`pages/document.html:L39`, `projects/document.html:L18`, `toolbar.ts:L426`), `Generate image` (`pages/photo.html:L19,75,107`), AI file summaries (`files/info.html:L10`, `pages/files.html:L8`), and Task AI scheduling (`pages/tasks.html:L470`).
> - [ ] **Owner-private report isolation:** `_get_report()` (`tools/main.py:L296-309`) returns `403` for `is_public` and whenever `report.properties.parent.key != current_user.key`, and `410` when `not report.available` (except `GET /tools/reports/<key>` and `DELETE /tools/reports/<key>` which pass `require_available=False` and render `"this plan is no longer available"` + Delete button).
> - [ ] **Executed Reports bulk delete modal & filter state (`lists.ts:L294-463`):** `Delete all executed proposals` button (`[data-role="delete-executed-reports"]`) is hidden UNLESS ONLY the `"executed"` filter pill is active AND `counts.executed > 0`; it instantiates `<template data-role="report-delete-template">` (`delete/executed_reports.html`) and safely focuses `[lp-control="close"]` (`Cancel`) first (`lists.ts:L394-397`).
> - [ ] **In-report cleanup `controls.delete` & skip dependency groups:** `tools/report.html:L539-559` embeds `controls.delete` inline for `suggest_page_deletion` result rows; `proposal_action_item` skip buttons (`L85-99`) send `action_indexes` and `include_dependencies` and dynamically toggle `[data-schema-action-index]` impact notices (`report.ts:L332-384`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **`Create a Plan` (`+`) trigger and form MUST NOT appear on Home:** `home/home.html:L95-106` gates `lp-show="tools:CreateToolReport"` and `tools.create_report()` on `current_user.access(AI.ASK)` (`False` when `AI=NONE`).
- [ ] **Verify `#tools` (`Plans & Reports`) list toggle gate on Home (`home/home.html:L68`):** Code checks `CONFIG.AI_ENABLED and not current_user.is_public` without `AI.ASK` (unlike `L95`); check whether `review-viewer` sees `Plans & Reports` on `/` (permission-leak vs. empty archive check per `REVIEW_GUIDE.md` & `manifest.json`).
- [ ] **All AI endpoints MUST return 403:** `POST /tools/ai` (`@ai_access(AI.ASK)`, `tools/main.py:L264`), `POST /tools/ai/direct-upload` (`L183`), `POST /tools/reports/<key>/retry-generation` (`L116`), `POST /tools/reports/<key>/revise` (`L376`), and `POST /tools/autofill/<key>/revise` (`@ai_access(AI.CREATE)`, `L81`) must return `403`.
- [ ] **Cross-app AI Create triggers MUST NOT appear (`AI=NONE`):**
  - No `Manual` / `Generate` toggle in Create Category/Project (`home/categories.html:L19`, `home/projects.html:L18`) or Form Builder (`forms/builder.html:L14`).
  - No `Autofill` button on Page Info (`pages/info.html:L354`) or Task Form (`pages/tasks.html:L253`).
  - No `Generate` text button in TipTap toolbar (`pages/document.html:L39`, `toolbar.ts:L426`) and no `Generate image` button (`pages/photo.html:L19,75,107`).
  - No AI file summary checkbox (`files/info.html:L10`, `pages/files.html:L8`).

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* On `/`, confirm zero AI prompt inputs/dropzones appear; if `Plans & Reports` toggle renders (`home/home.html:L68`), verify clicking it either is intentionally disabled/absent or shows empty state cleanly without error.
- [ ] *(Mobile)* At `390×844`, confirm `/` and cross-app pages have zero leaked AI bars/buttons and zero horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`
- [ ] Zero uncaught JS console errors or failed requests during normal navigation

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **`Plans & Reports` + `Create a Plan` (`+`) MUST appear on Home:** `home/home.html:L68,95-106` renders `#tools`, `CreateToolReport`, and `ToolReportList` (`AI.ASK` is `True`).
- [ ] **`Run safe changes automatically` checkbox MUST NOT appear:** `home/tools.html:L39-56` gates `[data-role="auto-execute-control"]` on `current_user.access(AI.CREATE)` (`False` for `editor`).
- [ ] **All `AI.CREATE` cross-app UI controls MUST NOT appear:**
  - No `Manual` / `Generate` toggle in Create Category/Project/Form Builder (`home/categories.html:L19`, `home/projects.html:L18`, `forms/builder.html:L14`).
  - No `Autofill` button in Create Page (`categories/tools.html:L110`), Page Info (`pages/info.html:L354`), or Task Form (`pages/tasks.html:L253`).
  - No TipTap `generateText` (`pages/document.html:L39`, `toolbar.ts:L426`), no `Generate image` (`pages/photo.html:L19,75`), no AI file summarization (`files/info.html:L10`, `pages/files.html:L8`).
- [ ] **Corrective plans MUST NOT be permitted (`AI.CREATE` required):** In `tools/report.html:L256`, `can_revise` requires `can_create_ai` when `report.result` or `report.db.get("correction")` is present (`tools/main.py:L381-383` calls `require_ai_access(AI.CREATE)`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Create AI Ask report (`CreateToolReport`, `widgets/tools.ts`):** Open `+` on `Plans & Reports` on `/`; verify header `"Create a Plan"`, `?` help (`ai_tools`), `×` close, dropzone (`"Drop files here, click to upload, or paste a screenshot."`), instructions textarea (`"Ask a question or describe what you want done…"`), and `Start` submit button (shown on input or file attach, `L77-79,131`). Submitting empty instructions + no files shows validation error (`"Add files or instructions before creating a report."`, `L135-138`).
- [ ] *(Desktop)* **Email submissions block (`home/tools.html:L23-38`):** When `CONFIG.AI_EMAIL_PUBLIC.enabled`, verify `[data-role="email-submissions"]` shows email address and `Copy` button transitions `Copy` -> `Copied` (`tools.ts:L90-124`). *(Fixed `[AI-EDITOR-05]` preserving `emailSubmissions` in `CreateToolReport.html`; verified via JS unit tests in `test_043_ai_email_frontend.mjs`.)*
- [ ] *(Desktop)* **ToolReportList filters & empty states (`home/tools.html:L67-129`, `lists.ts:L174-344`):** Verify `Active`, `Executed`, and `Answers` pills (`Active` & `Answers` selected by default, `L194`), live tabular counts (`[data-role="report-count"]`), empty messages per filter combination (`L282-292`), and pagination buttons when `cursor`/`back` exist (`L101-124`).
- [ ] *(Desktop)* **AI Ask Report view (`/tools/reports/<key>`, `tools/report.html`, `views/report.ts`):**
  - While pending (`report.pending`), shows spinner, `Status` heading, `deferred-phase` / `deferred-elapsed`, and `Cancel` button (`generation_controls`).
  - On completion (`output_kind == "answer"`), shows `Answer` card (`[data-role="report-answer-html"]` or summary), `Files` links (if input files attached), `Proposal JSON` accordion (`[lp-expand]` toggling `aria-expanded` and `data-visible`), and **no** `Execute Proposal` form (`executable_actions` is empty since `allowed_actions = ()` for `AI.ASK`, `planner.py:L140-141`).
  - Shows `Revise Response` form (`revise-report-form`, `tools/report.html:L616-640`) and submits feedback cleanly; cancelled/failed un-corrected reports show `Retry generation` (`L262-266`).
- [ ] *(Desktop)* **Report Delete modal (`delete/report.html`):** Clicking `controls.delete` on a report item opens `delete/report.html` (`"Are you sure you want to delete this report? Report-only uploaded files will be deleted too."`) with initial focus on `Cancel` (`[lp-control="close"]`), and removes item + uploaded files on confirm.
- [ ] *(Mobile)* At `390×844`, verify Home `CreateToolReport` drawer, `ToolReportList` filter pills (`flex-wrap`), and `/tools/reports/<key>` (`Answer` prose, `Files`, `Proposal JSON` `<pre class="overflow-auto">`, `Revise Response` form) fit cleanly with zero horizontal overflow.

### 2C. Consistency, Visual Polish & A11y
- [ ] Inline `CreateToolReport` dirty/submit/reset states and `ToolReportList` filter `aria-pressed` states update cleanly
- [ ] `Proposal JSON` / `Result JSON` accordion button uses `render_icon("expand")` and updates `aria-expanded` (`report.ts:L425`)
- [ ] Delete modal focuses neutral `Cancel` (`[lp-control="close"]`) on open (`modal.ts:L248-251`)

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **All `AI=ASK` surfaces MUST appear**, plus `AI=CREATE` features:
- [ ] **`Run safe changes automatically` checkbox MUST appear:** `home/tools.html:L39-56` renders `[data-role="auto-execute-control"]` when `CONFIG.AI_ENABLED and current_user.access(AI.CREATE) and auto_execute_site_enabled()` (`auto_execute_site_enabled()` is `True` per `AI_AUTO_EXECUTE: 'True'` in `lagniappe_settings.yaml:L7`), pre-checked according to `current_user.allow_auto_execute`.
- [ ] **All cross-app `AI.CREATE` UI triggers MUST appear:**
  - `Manual` / `Generate` mode toggle in Create Category (`home/categories.html:L19`) and Create Project (`home/projects.html:L18`) + `Generate` drawer in Form Builder (`forms/builder.html:L14,37-60`).
  - `Autofill` button (`[data-role="show-autofill"]`) and `[data-role="autofill"]` subform (`common.html:L136-160`, `autofill.ts`) in Create Page (`categories/tools.html:L110`), Page Info (`pages/info.html:L354`), and Task Form (`pages/tasks.html:L253`).
  - TipTap `generateText` toolbar tool (`pages/document.html:L39`, `projects/document.html:L18`, `toolbar.ts:L426`, `generateText.ts`).
  - `Generate image` button & `Image actions > Generate` menu item (`pages/photo.html:L19,75,107`).
  - AI file summarize toggle (`files/info.html:L10`, `pages/files.html:L8`) and Task Settings AI options (`pages/tasks.html:L470`).
- [ ] **Admin/Owner AI controls MUST NOT appear:** No `Admin` nav link (`nav.html:L192`), no `Site Settings > AI Models` (`403` on `/admin` and `/l/set-ai-settings`), no `Analytics > AI Generations` (`403` on `/analytics`).

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Proposal Creation & Review (`/tools/reports/<key>`, `tools/report.html`):**
  - Submit an AI Create prompt via `CreateToolReport` -> item appears in `ToolReportList` with `Proposal pending` / `Proposal ready` / `Needs review` stage label (`home/tools.html:L131-166`).
  - On `/tools/reports/<key>`, inspect `Proposal` summary, `[data-role="proposal-action-summary"]` (`X proposed actions`, counts by type), `Issues` box (`L481-490`), `Schema Updates` + regular `proposal_action_item` list (`L493-509`), collapsible document preview (`Show full text` / `Show less`, `L19-27`), and `auto_execute_paused` warning banner when paused (`L305-311`).
  - **Skip / Restore action (`L85-99`, `report.ts:L332-411`):** When `report.status == "ready"`, click `×` (`[data-role="skip-action"]`) on an executable action -> sets `data-skipped="true"`, shows red `Skipped` label, switches icon to `undo` (`Restore action`), updates dependent `[data-schema-action-index]` details (`L365-380`), and restores cleanly on click again.
  - **Form schema changes (`L401-452`):** If proposal includes `schema_update_group`, verify affected items `<details>` (`styles.disclosure`), `AI conversion` / `Deterministic conversion` labels, and `Previous` / `Next` pagination links (`#schema-impact`).
  - **Revise Plan & Execute Proposal (`L616-657`, `report.ts:L101-241`):** Test `Revise Plan` (`revise-report-form`), then click `Execute Proposal` (`run-report-form`, `Report._initRunReportForm` sets label `"Execute Proposal"` -> `"Starting Execution"` -> `"Execution Started"`), observing live deferred status (`Saving report changes...`) and reload on completion.
  - **Post-execution Result, Corrective Plan & Retry (`L527-657`):** Verify `Result` (`Work done.` or failure banner), entity/task/attachment/history links, inline `controls.delete` on `suggest_page_deletion` (`L554-559`), `Result JSON` accordion (`L589-602`), `Create corrective plan` (`revise-report-form` when `report.result` exists -> creates linked child report with `correction` / `correction_children` / `superseded_by` links, `L607-615`), and `Retry Proposal` (`can_retry`, `L258,642-656`).
  - **Unavailable report state (`L238-247` & `home/tools.html:L169-178`):** Verify `"this plan is no longer available"` renders cleanly with Delete trigger.
- [ ] *(Desktop)* **Bulk Executed Proposals Delete (`lists.ts:L294-463`, `delete/executed_reports.html`):** Select ONLY `Executed` filter pill when ≥ 1 executed report exists -> `[data-role="delete-executed-reports"]` becomes visible (`Delete all executed proposals` / `Delete executed proposals on this page`); clicking opens `delete/executed_reports.html` modal with dynamic count (`Delete N executed proposal(s)?`), initial safe focus on `Cancel` (`[lp-control="close"]`, `lists.ts:L394-397`), and offline guard message when offline (`L350-354`).
- [ ] *(Desktop)* **Cross-app `AutofillUpload` (`autofill.ts`, `common.html:L136-160`):** Open `Autofill` on Page Info / Create Page / Task Form -> focuses textarea (`autofill.ts:L93`), toggles `Cancel Autofill` / `Autofill Form`, and updates `controls.edited_marker` (`controls.html:L179-206`: `Autofill is <status>.`, `Cancel autofill`, `Review update`, `Retry autofill`).
- [ ] *(Mobile)* At `390×844`, verify `CreateToolReport`, `ToolReportList`, `/tools/reports/<key>` (proposal cards, `skip-action` button target ≥ `36×36px`, `Proposal JSON` / `Result JSON` scroll inside card, `Execute Proposal` & `Revise Plan` forms), `AutofillUpload`, and `delete/executed_reports.html` modal have zero horizontal overflow.

### 3C. Consistency, Visual Polish & A11y
- [ ] Delete modals (`delete/report.html` and `delete/executed_reports.html`) both render inside `layouts/delete.html` (`role="dialog"`, `aria-modal="true"`) and place initial focus on neutral `Cancel` (`[lp-control="close"]`)
- [ ] Check disclosure chevrons on `email-submission`, `api-submission`, and `schema-impact-item` (`styles.disclosure`) vs `Proposal JSON` / `Result JSON` accordions (`lp-expand`)
- [ ] Verify every `skip-action` button has explicit `aria-label` (`Skip action N` / `Restore action N`) and `Close` link in report header (`tools/report.html:L292-297`) has `aria-label="Close"`

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **All `AI=CREATE` Home, `/tools/reports/<key>`, and cross-app AI UI controls MUST appear**, PLUS Admin AI controls:
  - `/admin` > `Site Settings` > `AI Models` (`home/site_settings.html:L355-435`, when `CONFIG.AI_ENABLED`)
  - `/analytics` > `AI Generations` (`analytics/index.html:L226-311`, when `CONFIG.AI_OBSERVABILITY`; plus `Cancel generation` in `Recent Runs` calling `tools.cancel_generation` with `Resource.SITE, Action.EDIT`, `tools/main.py:L62,75-76`) *(Omitted when zero AI generation records exist in window.)*
- [ ] **Other users' private AI reports MUST remain inaccessible (403):** `_get_report()` (`tools/main.py:L305-306`) enforces `report.properties.parent.key == current_user.key` even for Admins, and `analytics/index.html:L154-157` hides `Open report` (`own_report_keys`) for other users' runs. *(Verified via live `owner` -> `<editor_report_url>` `403` and `/analytics` under `AI_OBSERVABILITY=True`.)*

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Spot-check `CreateToolReport`, `ToolReportList`, `/tools/reports/<key>` proposal execution/skip/revise/delete, `AutofillUpload`, and `Site Settings > AI Models` (`AI_AUTO_EXECUTE` toggle updates `auto_execute_site_enabled()` on `/` after save, `site.py:L436-439`). *(UI controls verified; live report execution blocked locally per `[AI-EDITOR-01]`.)*
- [ ] *(Mobile)* Spot-check `390×844` layout for `CreateToolReport`, `/tools/reports/<key>`, and `AI Models` settings.

### 4C. Consistency, Visual Polish & A11y
- [ ] Admin AI configuration and Analytics AI observability cards align with main app styling and zero console/network errors

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **Full `AI=CREATE` + Admin AI surfaces MUST appear**, plus Owner-only access to `Configuration` / `/reference/download-settings` showing AI config settings (`site_configuration.html`).

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify Owner can run both AI Ask and AI Create end-to-end on `/` and `/tools/reports/<key>`, manage `AI Models`, and open `Help` (`?` `ai_tools` & `/help/ai_email` / `/help/external_ai` showing account-specific AI email / MCP / Skill URL context). *(AI worker proposal execution blocked locally per `[AI-EDITOR-01]`; Owner configuration & Help surfaces verified.)*
- [ ] *(Mobile)* Verify `390×844` parity across AI drawers, report view, and modals.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across all AI entry points (`CreateToolReport`, `ToolReportList`, `/tools/reports/<key>`, `AutofillUpload`, `generate`, `generateText`, `PagePhoto`) with zero console errors
