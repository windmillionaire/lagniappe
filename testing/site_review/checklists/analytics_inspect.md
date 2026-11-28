# Analytics — Code-First Inspection Checklist

- **Slug:** `analytics`
- **Routes:** `/analytics/`, `/analytics/events/<prefix>`, `/analytics/clear/<retention>`, `/analytics/ai/clear/<retention>`, `/analytics/ai/operations/<job_id>.json`, `/analytics/track` (`lagniappe/web/routes/analytics/main.py`, `lagniappe/web/start/blueprints.py`)
- **Templates:** `analytics/index.html`, `analytics/events.html`
- **TypeScript Modules:** `src/script/views/analytics.ts`
- **Fixture URLs:** `http://127.0.0.1:5050/analytics` (`analytics_index`), `http://127.0.0.1:5050/analytics/?period=today`, `http://127.0.0.1:5050/analytics/?period=7d`, `http://127.0.0.1:5050/analytics/?period=30d`, `http://127.0.0.1:5050/analytics/?period=all`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] **Live `ANALYTICS` vs. `AI_OBSERVABILITY` dataset population:** Local/seeded runs may have sparse events or zero in-flight AI generations (`config/files/lagniappe_settings.yaml:L13` enables `ANALYTICS: 'True'`, while `AI_OBSERVABILITY` defaults to `False` via `config/constants.py:L41` unless set in config/test mode `config/__init__.py:L421`). Verify both sections populated and `404` behavior when both flags are disabled (`analytics/main.py:L386-387`).
> - [ ] **1,000-record truncation notice & multi-page visitor aggregation:** Verify `Showing the latest 1000 events for this period.` (`analytics/index.html:L392-394`) and `>= 1,000` comma formatting under production traffic.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Comma-formatting inconsistencies (`REVIEW_GUIDE.md`):** `stat()`, `ai_groups()`, `run_metric()`, `top_pages()`, and `route_groups()` use `"{:,}".format(...)`, whereas `analytics/events.html:L18` (`{{ activity.count }}`), `analytics/index.html:L256` (`{{ tool.count }}`), `L297` (`{{ generation.requests }}`), and `L308,393` (`{{ query_limit }}`) render raw unformatted integers! Flag any unformatted integers `>= 1000`.
> - [ ] **No confirmation modal on Retention Clear buttons:** Clicking any `[data-role="analytics-clear"]` button (`7d`, `30d`, `90d`, `all`) inside `Delete Activity Records` or `Delete AI Generation Records` immediately triggers `DELETE` (`analytics.ts:L145-180`) without a modal prompt — check spacing, `data-kind="delete"` emphasis on `Delete All Records`, and post-delete open `<details>` state preservation (`analytics.ts:L210-216`).
> - [ ] **Own-report privacy boundary in `Recent Runs` (`analytics/main.py:L413-423`, `analytics/index.html:L154-157`):** Admins/Owners see all recent AI deferred operations (`operation.actor`), and can cancel active `report-ai` runs (`L147-153`, redirecting to `analytics.index` for other users' runs via `tools/main.py:L75-76`), but `Open report` (`[data-role="ai-run-report"]`) renders ONLY when `report.id in own_report_keys` (`parent == current_user.key`).
> - [ ] **Disclosure chevron consistency (`REVIEW_GUIDE.md`):** `retention_controls`, `ai_runs`, `ai_groups` wrapper, and `route_groups` use `styles.disclosure.{summary,chevron}`, while `job_id()` (`analytics/index.html:L60-72`) uses a bare `<details><summary>…{12}</summary>` without a chevron.
> - [ ] **Admin/Owner page views are excluded from tracking:** `POST /analytics/track` (`analytics/main.py:L528-531`) ignores `"view"` and `"public_view"` events from Admin/Owner sessions; non-admin personas generate tracked views.

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Analytics nav link MUST NOT appear:** `nav.html:L183-191` gates `Analytics` on `(CONFIG.ANALYTICS or CONFIG.AI_OBSERVABILITY) and Resource.SITE.allowed(Action.EDIT)` (`permissions.py:L87-99` requires `is_admin`/`is_owner`).
- [ ] **Direct `/analytics` and subroutes MUST return 403:** `GET /analytics/`, `GET /analytics/events/<prefix>`, `GET /analytics/ai/operations/<job_id>.json`, `DELETE /analytics/clear/<retention>`, and `DELETE /analytics/ai/clear/<retention>` all require `@permission(Resource.SITE, Action.EDIT)` (`analytics/main.py:L382,457,471,487,503`).

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Visiting `http://127.0.0.1:5050/analytics` displays `Error 403` (`errors/403.html`).
- [ ] *(Mobile)* Visiting `http://127.0.0.1:5050/analytics` at `390×844` displays `Error 403` with zero horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); zero leaked analytics UI or uncaught JS console errors

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Analytics nav link MUST NOT appear:** `nav.html:L183-191` (`Resource.SITE.allowed(Action.EDIT)` is `False`).
- [ ] **Direct `/analytics` and subroutes MUST return 403:** `analytics/main.py:L382,457,471,487,503`.

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `http://127.0.0.1:5050/analytics` renders `Error 403`.
- [ ] *(Mobile)* Direct navigation to `http://127.0.0.1:5050/analytics` at `390×844` renders `Error 403` cleanly.

### 2C. Consistency, Visual Polish & A11y
- [ ] Confirm `editor` cannot see `Analytics` in workspace menu (`nav.html:L183-191`)

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Analytics nav link MUST NOT appear:** `nav.html:L183-191` (`MODELS/FORMS/USERS=CREATE` does not grant `Resource.SITE`).
- [ ] **Direct `/analytics` and subroutes MUST return 403:** `analytics/main.py:L382,457,471,487,503`.

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `http://127.0.0.1:5050/analytics` renders `Error 403`.
- [ ] *(Mobile)* Direct navigation to `http://127.0.0.1:5050/analytics` at `390×844` renders `Error 403` cleanly.

### 3C. Consistency, Visual Polish & A11y
- [ ] Confirm `creator` sees zero analytics links or leaked observability metrics

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **Analytics nav link MUST appear:** `nav.html:L183-191` renders `Analytics` (`/analytics/`) when `CONFIG.ANALYTICS or CONFIG.AI_OBSERVABILITY` and `Resource.SITE.allowed(Action.EDIT)` is `True`.
- [ ] **Dashboard & period switcher MUST appear:** `analytics/index.html:L373-399` renders `Analytics` header, `period_nav()` (`Today`, `Last 7 Days`, `Last 30 Days`, `All Time`), activity section (`{% if analytics_enabled %}`), and AI observability section (`{% if ai_observability_enabled %}`).
- [ ] **Other users' private AI report links MUST NOT appear:** `Recent Runs` (`analytics/index.html:L154-157`) renders `Open report` ONLY for `own_report_keys` (`decode_urlsafe_key(report_key).parent == current_user.key`, `analytics/main.py:L413-423`).

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Period Switcher (`analytics/index.html:L13-25`):** Default `/analytics` highlights `Last 7 Days` (`data-selected="true"`, `data-kind="success"`, `aria-current="page"`); switching across `Today`, `Last 7 Days`, `Last 30 Days`, `All Time` updates URL `?period=...`, active pill styling, and summary metrics. Unknown `?period=bogus` falls back to `7d` (`analytics/main.py:L116-117`).
- [ ] *(Desktop)* **Activity Summary, Top Pages & Empty States (`L313-395`):**
  - 5 KPI cards (`Total Events`, `Page Views`, `Public Views`, `Logins`, `Known Users`) in `lg:grid-cols-5` grid with comma-formatted integers.
  - `Top Pages` lists up to 8 pages with truncated title/path and right-aligned comma-formatted counts, or `"No page views in this period."` when empty.
  - `Activity` route groups show `<details data-role="analytics-prefix">` rows (or `"No activity in this period."`).
- [ ] *(Desktop)* **Lazy-loaded Route Group Events (`analytics.ts:L20-31,66-86`, `analytics/events.html`):** Expanding a `<details data-role="analytics-prefix">` shows `"Loading events..."` spinner once (`data-loaded="true"`), fetches `/analytics/events/<prefix>?period=<period>`, and replaces content with activity items (title, uppercase action label, path, top 4 visitors + `+N more`, and right-aligned count) or `"Unable to load events."` on fetch failure.
- [ ] *(Desktop)* **Activity & AI Retention Controls (`analytics/index.html:L27-58`, `analytics.ts:L145-221`):** Opening `Delete Activity Records` or `Delete AI Generation Records` exposes 4 retention buttons (`7d`, `30d`, `90d`, `all` styled `data-kind="delete"`). Clicking disables the clicked button (`aria-busy="true"`), shows `"Clearing records..."`, performs `DELETE`, refreshes dashboard keeping that retention `<details>` open, and shows `"Deleted N analytics/AI generation record(s)."`. *(Panel styles inspected non-destructively without clicking retention buttons; see `[ANAL-ADMIN-01]` for neutral white styling.)*
- [ ] *(Desktop)* **AI Generations Observability (`analytics/index.html:L226-311`, when `ai_observability_enabled`):**
  - 6 summary stats + 8 detail stats + optional `Known Tool Usage` chips.
  - `Recent Runs` (`ai_runs()`, `L123-224`): expanding `<details data-role="ai-run">` shows `Cancel generation` (for non-terminal `report-ai` runs), `Open report` (own runs only), `Copy run JSON` (`[data-role="ai-run-copy"]` -> `"Loading run JSON…"` -> `"Run JSON copied."` or opens `[data-role="ai-run-json-fallback"]` textarea), `View JSON` link (`target="_blank"`), operation metrics `<dl>`, per-generation stage breakdown (`normalized`/`local_repair` notes, metrics, `Tools used` list), and `job_id` expandable `…last12` `<details>`.
  - `Breakdowns by workflow, model, and contract` `<details>` renders `overflow-x-auto` tables (`By Workflow`, `By Model`, `By Contract`).
  - `In-flight AI Generations` renders `overflow-x-auto` table or `"No AI generations are currently in flight."`.
- [ ] *(Mobile)* At `390×844`, verify `period_nav()` wraps cleanly, summary stat grids (`grid-cols-2`) align cleanly, `Top Pages` / `Activity` titles and paths truncate without pushing counts off-screen, `ai_groups()` and `ai_inflight` tables scroll strictly within their `overflow-x-auto` wrappers, and `Recent Runs` action row (`flex-wrap`) + `dl` (`grid-cols-2`) wrap without page-level horizontal overflow.

### 4C. Consistency, Visual Polish & A11y
- [ ] Verify comma-formatted integers across stats, tables, tool usage chips (`L256`), in-flight request counts (`L297`), event row counts (`analytics/events.html:L18`), and query limit banners (`L308,393`)
- [ ] Verify `styles.disclosure` rotating chevrons (`keyboard_arrow_down`) on all `<details>` sections (including `job_id` `<details>` updated under `[ANAL-OWNER-01]`)
- [ ] Verify active period pill uses `aria-current="page"` and `Delete All Records` clearly signals destructive styling (`data-kind="delete"`) *(`Delete All Records` uses neutral white styling, see `[ANAL-ADMIN-01]`.)*
- [ ] Zero horizontal overflow on `390×844`; touch targets ≥ `36×36px`; zero console errors or failed requests

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **All Admin `/analytics` surfaces MUST appear identically** (`@permission(Resource.SITE, Action.EDIT)` grants identical access to `is_admin` and `is_owner`).

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Spot-check `/analytics`, period switching, event group expansion, `Copy run JSON` / `View JSON`, and `Own report` links on Desktop (`1280×800`).
- [ ] *(Mobile)* Spot-check `390×844` layout, table scroll containment, and touch targets.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop and Mobile with zero console or network errors
