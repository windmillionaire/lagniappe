# Admin Settings & Backups — Code-First Inspection Checklist

- **Slug:** `admin`
- **Routes:** `/admin`, `/l/site-settings`, `/l/rebuild-cache`, `/l/site-update`, `/l/set-deployment-settings`, `/l/set-ai-settings`, `/l/site-settings/public-pages`, `/l/set-site-image`, `/l/set-site-image/direct-upload`, `/l/site-administrators`, `/l/site-administrators/<key>`, `/l/site-configuration`, `/reference/download-settings` (`lagniappe/web/routes/home/admin.py`, `lagniappe/web/routes/home/site.py`, `lagniappe/web/routes/reference/main.py`)
- **Templates:** `home/admin.html`, `home/site_settings.html`, `delete/site_administrator.html`, `reference/site_configuration.html` (via `/l/site-configuration`), `home/ingress.html` (embedded `ingress` tab)
- **TypeScript Modules:** `src/script/views/admin.ts`, `src/script/widgets/siteSettings.ts`, `src/script/widgets/siteSettings/base.ts`, `src/script/widgets/siteSettings/administrators.ts`, `src/script/widgets/siteSettings/aiModels.ts`, `src/script/widgets/siteSettings/deployment.ts`, `src/script/widgets/siteSettings/image.ts`, `src/script/widgets/siteSettings/installationAccess.ts`, `src/script/widgets/siteSettings/maintenance.ts`, `src/script/widgets/siteSettings/providers.ts`, `src/script/widgets/siteSettings/publicPages.ts`
- **Fixture URLs:** `http://127.0.0.1:5050/admin` (`admin_index`), `http://127.0.0.1:5050/l/site-settings`, `http://127.0.0.1:5050/l/site-configuration`
- **Last Updated:** `2026-11-27`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [x] **Data Protection / Google Cloud Backups metadata:** `responses.admin_page()` (`lagniappe/web/responses.py:L722-736`) loads `data_protection_status()`; locally without live GCP Firestore/Datastore backup admin metadata this may show `data_protection_error` (`home/admin.html:L132-133`) or empty schedules/native backups. Verify real schedules, PITR timestamp, and automatic/manual backup lists on deployed App Engine. *(Verified live on deployed `https://lagniappe-experiments.uc.r.appspot.com/admin` -> `Backups & Archives`: `Database (default) · Enabled (7-day point-in-time window)`, earliest recoverable point, Weekly/Daily retention schedules, 23 Ready automatic backups disclosure, `Copy` feedback, and clean `390×844` mobile layout.)*
> - [ ] **Direct GCS Upload for Site Image:** `POST /l/set-site-image/direct-upload` (`site.py:L496-499`) uses signed GCS URLs in production and `BaseUpload` multipart fallback locally.
> - [ ] **Delegated Installation Access panel:** `home/site_settings.html:L148-150` (`current_user.is_owner and saved_installer and saved_installer != permanent_owner`) and `site.py:L351-354` (`installation_access["delegated"]`) only render when `INSTALLER_EMAIL` differs from `ADMIN_EMAIL`.
> - [ ] **Cloudflare DNS card & external provider URLs:** `Cloudflare DNS` card (`site.py:L316-329`) only appears when both `CLOUDFLARE_ACCOUNT_ID` and `CUSTOM_DOMAIN` are configured.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Owner vs. Non-Owner Admin boundary:** Non-owner Admins (`review-admin`) have `Resource.SITE` access (`permissions.py:L87-99`), so they CAN access `/admin` and save Maintenance, Public Pages, Deployment, AI Models, and Site Image, but MUST NOT see `Configuration` (`site_settings.html:L57`), `Add Administrator` form (`administrators.ts:L87` -> `data-visible="false"`), `Remove Administrator` buttons (`administrators.ts:L120`), or `Installation Access` (`site_settings.html:L150`), and get `403` on `/l/site-administrators*`, `/l/site-configuration`, and `/reference/download-settings` (`@owner_only`).
> - [ ] **Remove Administrator modal initial focus:** `SiteAdministrators._click()` (`administrators.ts:L160-191`) opens `delete/site_administrator.html` via `new Modal(this.view, button)` (NOT `DeleteModal`) and does NOT call `.focus()` on `[lp-control="close"]` (`Cancel`) — verify keyboard focus behavior against `REVIEW_GUIDE.md`.
> - [ ] **Maintenance button disabled states:** `SiteMaintenance._renderMigrationStatus()` (`maintenance.ts:L277-288`) disables `Apply Updates` unless `status` is `"pending"` or `"failed"`, and disables `Refresh Cache` unless `cache_refresh_allowed` is `true`; verify disabled visual styling (`REVIEW_GUIDE.md`).
> - [ ] **Deployment dynamic constraints:** `SiteDeployment` (`deployment.ts:L173-270`) dynamically filters `DEPLOY_INSTANCE_CLASS` options (`B*` vs `F*`), toggles `[data-role="basic-instance-count"]` vs `[data-role="automatic-instance-counts"]`, and clamps `DEPLOY_WORKER_COUNT` max (`3` for `F2`/`B2`, `20` otherwise).
> - [ ] **Persistence of active accordion & tab:** `SiteSettings` persists open section in `localStorage["lagniappe:site-settings-section"]` (`siteSettings.ts:L6,58-64`), defaulting to `"maintenance"`.
> - [ ] **Sub-toggle visibility across tabs:** `+ Import` button (`home/admin.html:L52-62`, `lp-show="ingress:IngressFileUpload"`) must stay `data-visible="false"` on `Site Settings` and `Backups & Archives`, and appear only when `Import Data` tab is active (`nav.ts:L129-138`).
> - [ ] **Backups & Archives `<details>` & code copy:** Automatic backups disclosure uses `styles.disclosure` (`home/admin.html:L157-164`); CLI blocks use `manual/macros.html:code()` with `Copy` button (`shell.ts:L419-469`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Admin nav item MUST NOT appear:** `nav.html:L192-200` gates the `Admin` menu link inside `[data-role="nav-menu-panel"]` on `Resource.SITE.allowed(Action.EDIT)` (`permissions.py:L87-99` requires `is_admin` or `is_owner`); open the top-left workspace menu and verify `Admin` is absent.
- [ ] **Direct `/admin` visit MUST return 403:** `GET /admin` (`home/admin.py:L15-18`) is decorated with `@permission(Resource.SITE, no_store=True)` (`auth.py:L386-390`); navigating directly to `http://127.0.0.1:5050/admin` must render `errors/403.html` with HTTP `403`.
- [ ] **Admin JSON/mutation endpoints MUST return 403:** Direct requests to `/l/site-settings`, `/l/site-settings/public-pages`, `/l/site-configuration`, `/l/site-administrators`, and `/reference/download-settings` must all return `403` (`site.py:L241,359,449,470`, `reference/main.py:L39`).

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Visiting `http://127.0.0.1:5050/admin` shows `Error 403` (`errors/403.html`) cleanly with stripped navbar and no leaked `Admin` markup or settings JSON.
- [ ] *(Mobile)* Visiting `http://127.0.0.1:5050/admin` at `390×844` renders `Error 403` cleanly with zero horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`
- [ ] Error page typography, single `<main>` landmark (`layouts/stripped.html:L38`), and spacing match `REVIEW_GUIDE.md`
- [ ] Zero uncaught JS console errors (note expected `403` HTTP status for the direct `/admin` probe)

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Admin nav item MUST NOT appear:** `nav.html:L192-200` (`Resource.SITE.allowed(Action.EDIT)` is `False` because `is_admin=False` and `is_owner=False`).
- [ ] **Direct `/admin` and admin APIs MUST return 403:** `GET /admin` (`home/admin.py:L16`), `GET /l/site-settings` (`site.py:L241`), and `GET /l/site-configuration` (`site.py:L470`) must return `403`.

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `http://127.0.0.1:5050/admin` displays `Error 403` (`errors/403.html`) with zero leaked admin controls.
- [ ] *(Mobile)* Direct navigation to `http://127.0.0.1:5050/admin` at `390×844` renders `Error 403` cleanly without overflow.

### 2C. Consistency, Visual Polish & A11y
- [ ] Top workspace menu omits `Admin` cleanly with no broken separator or layout gap (`nav.html:L148-208`)

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Admin nav item MUST NOT appear:** `nav.html:L192-200` (`Resource.SITE.allowed(Action.EDIT)` checks `_admin_resource_allowed`, which ignores `MODELS/FORMS/USERS=CREATE` and requires `is_admin`/`is_owner`).
- [ ] **Direct `/admin` and admin APIs MUST return 403:** `GET /admin` (`home/admin.py:L16`), `GET /l/site-settings` (`site.py:L241`), and `GET /l/site-configuration` (`site.py:L470`) must return `403`.

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Direct navigation to `http://127.0.0.1:5050/admin` displays `Error 403` (`errors/403.html`).
- [ ] *(Mobile)* Direct navigation to `http://127.0.0.1:5050/admin` at `390×844` displays `Error 403` with zero horizontal overflow.

### 3C. Consistency, Visual Polish & A11y
- [ ] Confirm `creator` (`AI=CREATE`) receives no leaked Site Settings or Admin nav links anywhere in `nav.html`

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **Admin nav link MUST appear:** `nav.html:L192-200` (`Resource.SITE.allowed(Action.EDIT)` is `True` for `is_admin=True`) renders `Admin` in `[data-role="nav-menu-panel"]` linking to `/admin`.
- [ ] **`/admin` shell and all 3 tabs MUST appear:** `home/admin.html:L20-50,244-258` renders `Site Settings` (`lp-show="settings:active"`), `Import Data` (`lp-show="ingress:active"`), and `Backups & Archives` (`lp-show="backups:active"`).
- [ ] **Admin-accessible Site Settings sections MUST appear:** `home/site_settings.html` renders `Maintenance` (`L36`), `Administrators` (`L91`), `Public Pages` (`L122`), `Deployment` (`L250`), `AI Models` (`L355`, when `CONFIG.AI_ENABLED`), `Service Providers` (`L436`), and `Site Image` (`L439`).
- [ ] **`Configuration` button MUST NOT appear for Admin:** `home/site_settings.html:L57-67` gates `[data-role="configuration"]` on `current_user.is_owner`, and maintenance grid uses `sm:grid-cols-2` (`L38`); direct `GET /l/site-configuration` and `GET /reference/download-settings` must return `403` (`@owner_only`, `site.py:L470`, `reference/main.py:L39`).
- [ ] **`Add Administrator` form and `Remove Administrator` buttons MUST NOT appear for Admin:** `site.py:L348` sets `can_manage_administrators = current_user.is_owner` (`false` for Admin); verify `[data-role="administrator-form"]` has `data-visible="false"` (`administrators.ts:L87`) and no `[data-role="demote-administrator"]` buttons render (`administrators.ts:L120`), while direct `POST /l/site-administrators` and `GET /l/site-administrators/<key>` return `403` (`@owner_only`, `site.py:L359,381`).
- [ ] **`Installation Access` section MUST NOT appear for Admin:** `home/site_settings.html:L150` gates the section on `current_user.is_owner` and `site.py:L351-354` omits `installation_access` from `/l/site-settings` JSON.

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Tab switching & sub-toggles:** Default tab is `settings` (`data-default-tab="settings"`, `admin.ts:L6`); switching to `Import Data` reveals `[lp-show="ingress:IngressFileUpload"]` (`+ Import`), and switching to `Site Settings` or `Backups & Archives` hides it (`nav.ts:L129-138`).
- [ ] *(Desktop)* **Accordion persistence & controls (`siteSettings.ts`):** Only one `data-role="site-settings-section"` is open at a time (default `maintenance` if no `localStorage` key); clicking section header or `[data-role="expand"]` toggles `data-open` and `aria-expanded`; clicking `?` (`controls.help`) opens the contextual Help modal (`site_settings`, `site_maintenance`, `site_administrators`, `site_public_pages`, `site_deployment`, `site_ai_models`, `site_service_providers`, `site_image`) and closes via `×` / `Escape`.
- [ ] *(Desktop)* **Maintenance (`maintenance.ts`):** `[data-role="migration-status"]` is `data-visible="true"` showing version/catalog status and release `<details>` groups; `Apply Updates` is disabled when status is `current` (`L278`); `Refresh Cache` is enabled when `cache_refresh_allowed` (`L284`) and shows `[data-role="cache-status"]` summary (`X records processed; Y skipped.`) on click.
- [ ] *(Desktop)* **Administrators read-only roster (`administrators.ts`):** Lists Primary Owner (`<name> — Primary Owner`, email, last signed in) and additional Admins (e.g. `[Review] Admin`), plus link `"Open Users to create or permanently delete an account"` (`/users`).
- [ ] *(Desktop)* **Public Pages (`publicPages.ts`):** Loads `/l/site-settings/public-pages` on init, reflects `PUBLIC_PAGE_INDEXING` checkbox and section summary (`Search discovery is on` / `off`), opens `/robots.txt` (`200` text/plain) and `/sitemap.xml` (`404` when off, `200` XML when on), and saves state with button feedback (`Save Public Page Settings` -> `Saving...` -> `Saved`).
- [ ] *(Desktop)* **Deployment (`deployment.ts`):** Changing `Scaling` (`basic` ↔ `automatic`) updates `Instance Class` options (`B1`/`B2`/`B4`/`B4_1G`/`B8` vs `F1`/`F2`/`F4`/`F4_1G`), switches `Max` input vs `Min Idle` + `Max` inputs (`L221-243`), updates `Workers` max (`3` for `F2`/`B2` vs `20` otherwise, `L245-270`), updates section summary, and persists via `Save Deployment Settings`. *(`Instance Class` trigger label clears on `Basic` switchback, see `[ADM-ADMIN-02]`.)*
- [ ] *(Desktop)* **AI Models (`aiModels.ts`):** Populates `AI_MODEL`, `AI_UTILITY_MODEL`, `AI_IMAGE_MODEL` custom `SelectBox` dropdowns, shows readonly `AI_LOCATION="global"`, toggles `AI_AUTO_EXECUTE`, verifies `Pricing` external link (`L421-428`), and saves via `Save AI Model Settings`.
- [ ] *(Desktop)* **Service Providers (`providers.ts`):** Renders 3-column grid (`lg:grid-cols-3`) of provider cards (11 GCP/Redis cards, or 12 with Cloudflare) with icon, title, `next` arrow, description, and `target="_blank"`.
- [ ] *(Desktop)* **Site Image (`image.ts`):** Shows current icon preview (`size-20`), generated icon links grid (excluding `splash-*`), and `BaseUpload` dropzone + `Update Site Image` button when opened.
- [ ] *(Desktop)* **Backups & Archives (`admin.html:L120-232`):** Renders `Data protection` card (or `data_protection_error` notice), `Automatic backups` `<details>` disclosure (`styles.disclosure`) or empty message, `Manual backups` CLI commands + `recovery_sets` or empty message, and `Portable archives and restores` validation card; test CLI `Copy` button (`shell.ts:L419-469`) transitions `Copy` -> `Copied!`.
- [ ] *(Mobile)* At `390×844`, `#tabs > [lp-nav]` hides in favor of `mobile_nav` (`admin.html:L64-85`) showing current tab title, icon-only `+` import sub-toggle (when on `ingress`), and flipper button (`[data-role="flipper"]`) switching between tab title and tab icons (`Site Settings`, `Import Data`, `Backups & Archives`).
- [ ] *(Mobile)* All Site Settings grids (`maintenance-actions`, `deployment-settings`, `ai-settings`, `service-providers`, `site-image`) collapse cleanly to 1 column (`grid-cols-1`) without clipping, and `Backups & Archives` `<pre data-role="manual-command">` scrolls horizontally inside its `overflow-hidden` shell (`styles.manual.codeShell`) without widening the page.

### 4C. Consistency, Visual Polish & A11y
- [ ] Admin header, card styling, and tab pills match `REVIEW_GUIDE.md` across desktop and mobile
- [ ] Disabled `Apply Updates` / `Refresh Cache` buttons clearly look non-interactive (`cursor-not-allowed`, muted opacity) *(Disabled `Apply Updates` keeps active blue cursor-pointer style, see `[ADM-ADMIN-01]`.)*
- [ ] Every icon-only tab/sub-toggle/help/expand/flipper button has `aria-label` and ≥ `36×36px` touch target on mobile; hidden `<select>` backing controls inside `SelectBox` are `aria-hidden="true"` and `tabIndex="-1"`
- [ ] Zero horizontal overflow on `390×844` across all 3 tabs and all expanded Site Settings sections; zero console errors or failed requests

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **All Admin tabs and sections MUST appear**, plus Owner-only controls:
- [ ] **`Configuration` button MUST appear:** `home/site_settings.html:L38,57-67` switches Maintenance actions grid to `sm:grid-cols-3` and renders `[data-role="configuration"]` (`Configuration`).
- [ ] **`Add Administrator` form and `Remove Administrator` buttons MUST appear:** `site.py:L348` sets `can_manage_administrators = True`; `[data-role="administrator-form"]` has `data-visible="true"` (`administrators.ts:L87`) with `Add Administrator` enabled only when non-admin candidates exist (`L89`), and each non-owner admin row renders `[data-role="demote-administrator"]` (`Remove Administrator`, `L120-131`), while the Primary Owner row NEVER renders a remove button (`!administrator.is_owner`). *(`Add Administrator` starts enabled with empty combobox, see `[ADM-OWNER-01]`.)*
- [ ] **`Installation Access` conditional gate:** Renders ONLY when `CONFIG.INSTALLER_EMAIL` is non-empty and differs from `CONFIG.ADMIN_EMAIL` (`home/site_settings.html:L148-150`, `site.py:L351-354`); verify it is hidden on owner-installed setups (`INSTALLER_EMAIL == ADMIN_EMAIL` in `lagniappe_settings.yaml`) and populated when delegated. *(Verified hidden when deployer == installer; delegated state not seeded locally.)*

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Configuration modal (`maintenance.ts:L218-240`, `reference/site_configuration.html`):** Clicking `Configuration` loads `GET /l/site-configuration` into `#modal` (`role="dialog"`, `aria-modal="true"`, `aria-labelledby="modal-title"`), displays `site_configuration` help summary, horizontally scrollable YAML `<pre>` with redacted secrets, and `Download Settings File` link (`/reference/download-settings` returning `lagniappe_settings.yaml` attachment); modal closes via `Close` button, backdrop click, or `Escape`.
- [ ] *(Desktop)* **Promote & Demote Administrator (`administrators.ts:L135-192`, `delete/site_administrator.html`):** Selecting a candidate in `FacetsBox` `[data-role="managed-user-selector"]` enables `Add Administrator`; submitting calls `POST /l/site-administrators` and updates the roster and section summary (`N administrators`). Clicking `Remove Administrator` loads `GET /l/site-administrators/<key>` (`delete/site_administrator.html`), confirms via `DELETE`, updates roster without page reload, and displays `[data-role="administrator-error"]` if an error occurs. *(Candidate search + modal open/Cancel verified cleanly without mutating seeded admins.)*
- [ ] *(Desktop)* **Remove Administrator modal initial focus check:** Verify which element receives initial focus when `delete/site_administrator.html` opens (check whether `Cancel` `[lp-control="close"]` or `Remove Administrator` gets focus per `REVIEW_GUIDE.md`). *(Zero elements focused on open; see `[ADM-OWNER-02]`.)*
- [ ] *(Desktop)* **Installation Access (when delegated):** Verify status banner (`application-complete` / `pending` / `owner-managed`), 6 metadata `<dl>` tiles, conditional `[data-role="authentication-email-details"]`, `[data-role="handoff-instructions"]`, `[data-role="installer-email-warning"]`, and `Review project IAM` link. *(Verified under temporary `INSTALLER_EMAIL` override in local dev.)*
- [ ] *(Mobile)* At `390×844`, verify 3 Maintenance buttons stack cleanly (`grid-cols-1`), `[data-role="administrator-form"]` stacks (`grid-cols-1`), and `Configuration` YAML `<pre>` + `Remove Administrator` modal fit within viewport without horizontal page overflow.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across all 3 `/admin` tabs, every Site Settings section, Configuration modal, and Delete Administrator modal on Desktop (`1280×800`) and Mobile (`390×844`) with zero console/network errors
