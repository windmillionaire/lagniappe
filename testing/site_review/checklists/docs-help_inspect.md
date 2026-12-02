# Manual, Reference, Help & Privacy — Code-First Inspection Checklist

- **Slug:** `docs-help`
- **Routes:** `/manual/`, `/manual/<section>`, `/manual/section/<section>`, `/reference/section/<section>`, `/reference/environment-variables`, `/reference/download-settings`, `/help/<topic_id>`, `/privacy-policy`, `/reporting_privacy` (`lagniappe/web/routes/manual/main.py`, `lagniappe/web/routes/reference/main.py`, `lagniappe/web/routes/help.py`, `lagniappe/web/routes/home/site.py`)
- **Templates:** `manual/index.html`, `manual/macros.html`, `manual/content/ai.html`, `manual/content/collaboration.html`, `manual/content/forms.html`, `manual/content/installation.html`, `manual/content/overview.html`, `manual/content/permissions.html`, `manual/content/personalization.html`, `manual/content/quickstart.html`, `manual/content/search.html`, `manual/content/security.html`, `manual/content/tasks.html`, `manual/content/under-the-hood.html`, `reference/topic.html`, `reference/macros.html`, `reference/env_variables.html`, `reference/site_configuration.html`, `help/page.html`, `help/macros.html`, `home/privacy_policy.html`, `home/reporting_privacy.html`
- **TypeScript Modules:** `src/script/views/manual.ts`, `src/script/views/base/shell.ts` (`viewRegistry.ts` `help` entry & `copyCommand`)
- **Fixture URLs:** `http://127.0.0.1:5050/manual` (`manual_index`), `http://127.0.0.1:5050/manual/ai`, `http://127.0.0.1:5050/manual/quickstart`, `http://127.0.0.1:5050/help/ai_tools`, `http://127.0.0.1:5050/help/external_ai`, `http://127.0.0.1:5050/reference/section/site_settings`, `http://127.0.0.1:5050/reference/environment-variables`, `http://127.0.0.1:5050/reference/download-settings`, `http://127.0.0.1:5050/privacy-policy`, `http://127.0.0.1:5050/reporting_privacy`
- **Last Updated:** `2026-11-27`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] **`CONFIG.PUBLIC_MANUAL` production vs. testing toggle:** `config/__init__.py:L422` sets `"PUBLIC_MANUAL": True` in testing mode, while `config/files/lagniappe_settings.yaml:L53` sets `PUBLIC_MANUAL: 'False'`. Verify production behavior matches the intended `PUBLIC_MANUAL` deployment setting (`manual_permission()`, `auth.py:L527-543`), including `X-Robots-Tag` and `/sitemap.xml` inclusion (`public.py:L85`).
> - [x] **`help_context` external AI/email production URLs:** On `/help/ai_email`, `/help/external_ai`, and `/manual/ai`, `CONFIG.CUSTOM_DOMAIN` / `CONFIG.APP_URL` / `CONFIG.MCP_RESOURCE` / `CONFIG.AI_EMAIL_PUBLIC` resolve from deployment config (`reference/__init__.py:L155-174`, `manual/content/ai.html:L108,134-145`). *(Verified live as Owner on prod `/help/external_ai` and `/manual/ai`: resolved `https://lagniappe-mcp-tphrultl5a-uc.a.run.app/mcp` and `https://lagniappe-experiments.uc.r.appspot.com/api/v1/client-skill.md` cleanly across Desktop & Mobile.)*

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Nested `<main>` landmark on `/help/<topic_id>` (`help/page.html:L7`):** `help/page.html` extends `layouts/base.html` (which renders `<main class="{{ styles.layout.main }}">` at `base.html:L94`) AND renders `<main lp-view data-kind="help">` inside `{% block content %}` (`help/page.html:L7`), producing TWO `<main>` landmarks (`REVIEW_GUIDE.md` a11y violation)!
> - [ ] **Missing `list-disc` bullets across 8 Manual topics:** `manual/content/overview.html` (`L53,67,105`) and `installation.html` (`L299+`) include `list-disc` on `<ul>`, whereas `forms.html`, `tasks.html`, `permissions.html`, `ai.html`, `collaboration.html`, `search.html`, `security.html`, and `under-the-hood.html` use `<ul class="text-base-medium space-y-2">` without `list-disc` / `pl-5` (`manifest.json` explicitly flags `list-disc bullets`).
> - [ ] **Disclosure icon inconsistency in `manual/content/quickstart.html:L16-32`:** `quickstart.html`'s custom `disclosure()` macro uses `render_icon("expand")` + `group-open/disclosure:rotate-180` instead of `styles.disclosure.{summary,chevron}` (`keyboard_arrow_down`, used in `manual/content/ai.html:L121` and `installation.html:L26,600`).
> - [ ] **Actual Privacy routes vs. `/privacy`:** `home/site.py:L516-523` registers `/privacy-policy` and `/reporting_privacy` (not `/privacy` or `/reporting-privacy`).
> - [ ] **Authenticated vs. Anonymous/Public context leaks:** `manual/content/ai.html:L108,134-151` and `help/macros.html:L7-22` (`reference/__init__.py:L155-174`) expose installation AI email (`ai_email`) and MCP/Skill URLs (`external_ai`) ONLY when authenticated (and `not is_public` for MCP/Skill).
> - [ ] **Permission ladder on `/reference/*`:** `/reference/section/<section>` and `/help/<topic_id>` require `@logged_in` (all authenticated users); `/reference/environment-variables` requires `Resource.SITE` (Admin/Owner only, `403` for viewer/editor/creator); `/reference/download-settings` requires `@owner_only` (`403` for Admin and lower tiers).

---

## 0. Public / Signed Out (`public` — unauthenticated)

### 0A. Permission & Visibility Gate
- [ ] **Manual `/manual` public gate (`auth.py:L527-543`, `responses.py:L1113,1143`):** When `CONFIG.PUBLIC_MANUAL` is `True`, signed-out visitors can read `/manual`, `/manual/<section>`, and `/manual/section/<section>` with `public_page=True` (`nav.html:navbar(public=True)` shows ONLY the favicon home link — no `nav_menu()`, Search, Offline icon, or Notifications); when `CONFIG.PUBLIC_MANUAL` is `False`, `/manual` aborts `401` and redirects to `/users/login?next=/manual`. *(Verified `PUBLIC_MANUAL=False` locally: `/manual/`, `/manual/ai`, `/manual/installation` redirect `302 -> /users/login?next=...`.)*
- [ ] **Account-specific AI details MUST NOT appear in `/manual/ai` when signed out:** `manual/content/ai.html:L108` hides `[data-role="ai-email-account-details"]`, `L134-145` hides `[data-role="external-ai-account-details"]`, and `L146-151` shows generic `[data-role="external-ai-generic-details"]` (`https://YOUR-LAGNIAPPE-SITE/...`, `https://MCP-ENDPOINT/mcp`). *(Verified via offline HTTP test `test_signed_out_manual_ai_hides_account_details`.)*
- [ ] **Privacy Policy & Error-Reporting Privacy MUST be publicly accessible:** `GET /privacy-policy` and `GET /reporting_privacy` (`site.py:L516-523`) render inside `layouts/stripped.html` without auth.
- [ ] **Help & Reference routes MUST redirect signed-out visitors (`401` -> `/users/login`):** `/help/<topic_id>` (`help.py:L19`), `/reference/section/<section>` (`reference/main.py:L23`), `/reference/environment-variables` (`L30`), and `/reference/download-settings` (`L39`) require authentication.

### 0B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* On `/manual` (when `PUBLIC_MANUAL=True`), sidebar (`nav_column`, `hidden sm:block sm:w-64`) highlights `Overview` (`data-active="true"`, `aria-current="page"`); clicking all 12 topics updates `[data-role="manual-content"]` via `/manual/section/<key>`, updates `data-active`, `aria-current="page"`, document `<title>`/meta, `history.pushState`, and scrolls to top (`manual.ts:L135-166`). Test browser Back/Forward (`popstate`, `L65-69`) and `Previous:` / `Next:` footer buttons (`manual/macros.html:L70-89`). *(Verified under temporary `PUBLIC_MANUAL=True` override.)*
- [ ] *(Desktop)* On `/manual/installation` and `/manual/ai`, test `Copy` button (`[data-role="manual-command-copy"]`, `shell.ts:L419-469`) -> `"Copied!"` (`aria-label="Command copied"`) -> reverts to `"Copy"` after 2s; test `<details>` disclosures (`ai-assisted-install`, `delegated-installer-checklist`, `external-ai-help`, `quickstart` disclosures).
- [ ] *(Desktop)* On `/privacy-policy` and `/reporting_privacy`, verify `layouts/stripped.html` navbar logo, typography, `list-disc` bullets, and `/reporting_privacy` cross-link (`privacy_policy.html:L140-141`).
- [ ] *(Mobile)* At `390×844` on `/manual`, sidebar hides (`hidden sm:block`) and `#manual-nav-button` (`"Navigate to section..."`, `sm:hidden`) opens `Dropdown` (`manual.ts:L94-124`) listing all 12 topics with icons; selecting a topic updates content and closes dropdown. Verify command blocks `<pre data-role="manual-command">` scroll inside `[data-role="manual-command-shell"]` (`overflow-hidden`) without page-level horizontal overflow. *(Verified under temporary `PUBLIC_MANUAL=True` override plus `[DOCS-EDITOR-02]` touch-target fix.)*

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Authenticated `/manual` navbar MUST appear:** `responses.py:L1113` sets `public_page=False` for authenticated users, so `Manual` renders full `navbar(public=False)` (`nav_menu()`, Search, Notifications) and `nav_menu` includes `Manual` (`nav.html:L201-207`) + Home has `Manual` link (`home/home.html:L59-67`).
- [ ] **`/manual/ai` account details gate (`manual/content/ai.html:L108,134-145`):** `[data-role="ai-email-account-details"]` renders if `CONFIG.AI_EMAIL_PUBLIC.enabled`, and `[data-role="external-ai-account-details"]` renders when `not current_user.is_public and CONFIG.AI_ENABLED and CONFIG.EXTERNAL_AI_ENABLED`.
- [ ] **`/help/<topic_id>` and `/reference/section/<section>` MUST appear:** `@logged_in` (`help.py:L19`, `reference/main.py:L23`) grants access to `viewer`; invalid topic returns `404`. Also verify `help_context` (`reference/__init__.py:L155-174`) on `/help/ai_email` and `/help/external_ai`.
- [ ] **`/reference/environment-variables` and `/reference/download-settings` MUST return 403:** `reference/main.py:L30` (`@permission(Resource.SITE)`) and `L39` (`@owner_only`) deny `viewer`.

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Spot-check all 12 `/manual/<topic>` sections (`overview`, `quickstart`, `forms`, `tasks`, `permissions`, `search`, `collaboration`, `installation`, `security`, `personalization`, `ai`, `under-the-hood`) — verify active sidebar highlight, `Previous:` / `Next:` buttons, `<details>` accordions, `Copy` command buttons, and list bullet rendering (`list-disc` vs missing bullets).
- [ ] *(Desktop)* Open `/help/navigation` (or `/help/ai_tools`, `/help/external_ai`): verify summary callout card, detail section cards, `[data-role="help-context"]` / `[data-role="external-ai-account-details"]`, `<nav aria-label="Related help">` links (`help/macros.html:L23-31`), and `Close` link (`href="/"`, `help/page.html:L14-16`). Also test `?` `HelpModal` (`lp-help`) via `GET /reference/section/search` (`reference/topic.html`).
- [ ] *(Mobile)* At `390×844`, verify `#manual-nav-button` mobile section switcher (and resize transition desktop ↔ mobile destroying/creating `mobileDropdown`, `manual.ts:L71-76`), `/help/<topic_id>`, `/privacy-policy`, and `/reporting_privacy` have zero horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] **Check nested `<main>` on `/help/<topic_id>` (`help/page.html:L7` inside `layouts/base.html:L94`)** — flag as `a11y` defect per `REVIEW_GUIDE.md` ("Only one `<main>` landmark per document").
- [ ] **Check `list-disc` bullet consistency across all 12 manual topics** and disclosure chevron consistency (`quickstart.html:L28` `expand` vs `styles.disclosure` `keyboard_arrow_down`).
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`; zero console errors or failed requests.

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **`/manual/*`, `/help/*`, `/reference/section/*`, `/privacy-policy`, `/reporting_privacy` MUST appear identically to `viewer`** (with authenticated navbar).
- [ ] **`/reference/environment-variables` and `/reference/download-settings` MUST return 403:** `@permission(Resource.SITE)` and `@owner_only` deny `editor` (`reference/main.py:L30,39`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify contextual `?` Help popover (`HelpModal`) on an editable page/task/home form (`lp-help="page_info"` / `ai_tools`) opens `reference/topic.html` modal (`role="dialog"`) cleanly and dismisses via `Close` (`lp-control="close"`), backdrop click, or `Escape`.
- [ ] *(Mobile)* Verify `HelpModal` (`reference/topic.html`) and `/manual` mobile drawer at `390×844`.

### 2C. Consistency, Visual Polish & A11y
- [ ] `HelpModal` (`reference/macros.html`) header, `Close` button, and embedded `help/macros.html` card spacing match `REVIEW_GUIDE.md`

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **`/manual/*`, `/help/*`, `/reference/section/*`, `/privacy-policy`, `/reporting_privacy` MUST appear** (with authenticated navbar).
- [ ] **`/reference/environment-variables` and `/reference/download-settings` MUST return 403:** `MODELS/FORMS/USERS=CREATE` does not grant `Resource.SITE` or `is_owner` (`reference/main.py:L30,39`).

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `/help/external_ai` shows `[data-role="external-ai-account-details"]` (`Connection name`, `MCP server`, `Skill URL`) and `/manual/ai` shows both `ai-email-account-details` and `external-ai-account-details`.
- [ ] *(Mobile)* Spot-check `/help/external_ai` long `<code>` URL wrapping (`break-words`, `help/macros.html:L15`) at `390×844` for zero horizontal overflow.

### 3C. Consistency, Visual Polish & A11y
- [ ] Verify long `<code>` tags in `/manual/ai`, `/help/external_ai`, and `/privacy-policy` wrap cleanly on narrow viewports

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **All Manual, Help, Reference Topic, and Privacy pages MUST appear**, PLUS Admin-level reference endpoint:
- [ ] **`/reference/environment-variables` MUST appear for Admin:** `reference/main.py:L29-35` uses `@permission(Resource.SITE)` (`is_admin=True` passes) and renders `reference/env_variables.html` (redacted YAML via `redact_settings_for_display`, `responses.py:L1180-1188`).
- [ ] **`/reference/download-settings` MUST NOT be accessible to Admin (403):** `reference/main.py:L38-48` uses `@owner_only`, returning `403` (`errors/403.html`).

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Visit `http://127.0.0.1:5050/reference/environment-variables` -> verify redacted YAML block (`bg-base-dark text-project-light`, `overflow-x-auto`) renders cleanly with secret values redacted. Note `reference/env_variables.html` is a raw HTML fragment (no base layout wrapper!).
- [ ] *(Desktop)* Direct visit to `http://127.0.0.1:5050/reference/download-settings` returns `Error 403`.
- [ ] *(Mobile)* Verify `/manual`, `/help/<topic_id>`, and `/reference/environment-variables` at `390×844`.

### 4C. Consistency, Visual Polish & A11y
- [ ] Confirm `/reference/env_variables.html` redacted YAML does not expose secret credentials

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **All Manual, Help, Reference, and Privacy surfaces MUST appear**, PLUS Owner-only configuration download:
- [ ] **`/reference/download-settings` MUST succeed for Owner:** `reference/main.py:L38-48` (`@owner_only`) returns `200` `application/yaml; charset=utf-8` with `Content-Disposition: attachment; filename="lagniappe_settings.yaml"` and `Cache-Control: no-store` (`responses.py:L1190-1198`).
- [ ] **`reference/site_configuration.html` (`/l/site-configuration`) MUST appear via Admin > Maintenance > Configuration:** Shows `site_configuration` help summary (`embedded=True`), redacted YAML `<pre>`, and `Download Settings File` link (`reference/site_configuration.html:L1-10`).

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `/reference/download-settings` downloads `lagniappe_settings.yaml` (or returns `503` if recovery snapshot unavailable), and spot-check `/manual`, `/help/*`, `/reference/environment-variables`, `/privacy-policy`, and `/reporting_privacy`.
- [ ] *(Mobile)* Verify `390×844` layout across `/manual`, `/help/*`, `/privacy-policy`, `/reporting_privacy`, and Configuration modal.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across all documentation, contextual help, reference, and privacy routes with zero console/network errors
