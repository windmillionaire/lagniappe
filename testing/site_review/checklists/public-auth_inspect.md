# Public, Auth, OAuth & Errors — Code-First Inspection Checklist

- **Slug:** `public-auth`
- **Routes:** `/public/`, `/public/<public_id>`, `/public/<public_id>/images/<asset_name>`, `/users/login`, `/users/logout`, `/users/demo-login`, `/users/agent-login`, `/users/google-signin`, `/users/login-identity`, `/users/check-user-status`, `/users/send-password-reset-email`, `/users/send-verification-email`, `/oauth/authorize`, `/oauth/connection`, `/oauth/token`, `/oauth/revoke`, `/.well-known/oauth-authorization-server`, `/offline`, `/l/delete/<key>` (DNE), plus error handlers `400/401/403/404/418/500` (`lagniappe/web/routes/home/public.py`, `lagniappe/web/routes/pages/main.py`, `lagniappe/web/routes/users/login.py`, `lagniappe/web/routes/oauth/main.py`, `lagniappe/web/routes/home/site.py`, `lagniappe/web/start/errors.py`)
- **Templates:** `public/index.html`, `public/nav.html`, `public/public.html`, `users/login.html`, `users/logged_in.html`, `users/agent_login.html`, `oauth/connection.html`, `home/offline.html`, `errors/400.html`, `errors/403.html`, `errors/404.html`, `errors/418.html`, `errors/500.html`, `delete/dne.html`, `layouts/login.html`, `layouts/error.html`, `layouts/stripped.html`
- **TypeScript Modules:** `src/script/public.ts`, `src/script/login.ts`, `src/script/login/error.ts`, `src/script/login/forms.ts`, `src/script/login/identity.ts`, `src/script/login/tools.ts`, `src/script/shared/publicShare.ts`, `src/script/shared/logout.ts`
- **Fixture URLs:** `http://127.0.0.1:5050/public` (`public_index`), `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY_LvOCww` (`page_public` -> resolve `/public/<public_id>` from page share link), `http://127.0.0.1:5050/users/login`, `http://127.0.0.1:5050/users/agent-login`, `http://127.0.0.1:5050/oauth/connection`, `http://127.0.0.1:5050/offline`
- **Last Updated:** `2026-11-27`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [x] **Google Sign-In (GIS) & Identity Platform password/verification emails:** `login.py:L439` sets `google = CONFIG.production and google_signin_enabled` (hidden/omitted when `not CONFIG.production`); live Google One Tap/button (`#g_id_onload`, `/users/google-signin`), Identity Platform `accounts:signUp` / `accounts:signInWithPassword`, email verification links (`mode=verifyEmail`), and password-reset emails (`mode=resetPassword`) require deployed HTTPS + configured Identity Platform & SMTP. *(GIS Google Sign-In verified live by Owner on prod; `?mode=resetPassword&oobCode=bad` & `?mode=verifyEmail&oobCode=bad` verified live on prod.)*
> - [x] **Remote MCP OAuth host guard (`oauth/main.py:L57-62`):** `guard()` aborts `404` unless `request.host_url.rstrip("/") == mcp_issuer(vars(CONFIG))` (`APP_URL` / `CUSTOM_DOMAIN`), so `/oauth/authorize` and `/oauth/connection` return `404` on `127.0.0.1:5050` unless tested on the matching host or with matching `APP_URL`! *(Verified HTTP `200` on `https://lagniappe-experiments.uc.r.appspot.com/oauth/connection` for `Agent` and `Owner`.)*
> - [x] **Production error traceback redaction (`errors/500.html:L14`, `errors.py:L96-97`):** `show_debug` is `True` when `CONFIG.local` and `False` on deployed App Engine; verify stack traces/entity dumps never leak in production. *(Verified clean `Error 404` without tracebacks on `/pages/public/nonexistent999` and static `/nonexistent-route` on prod.)*
> - [ ] **Demo Guest (`demo_guest_enabled`) & `LOGIN_NOTICE`:** Visible on `/users/login` only when `DEMO_GUEST_EMAIL` / `LOGIN_NOTICE` are set in environment config (`login.py:L139-145,477-478`).

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Public Directory empty state when signed in (`public/index.html:L67-74`):** When `has_content` is `False`, signed-out visitors redirect (`302`) to `/users/login` (`public.py:L33-34`), whereas authenticated visitors see `"No public pages yet"` with a `<a href="{{ login_url }}">Sign in</a>` CTA (`public/index.html:L71-72`) even though they are already signed in!
> - [ ] **Public Navbar (`public/nav.html:L11-41`):** `/public/` passes `login_url` (showing `Home` when authenticated or `Sign in` when signed out); `/public/<public_id>` passes `share` (showing `Share` + hidden `[data-role="share-fallback"]` popover, no `Home`/`Sign in` text button — logo links to `/`).
> - [ ] **`errors/418.html` layout override bug:** `errors/418.html:L7-9` overrides `{% block content %}` instead of `{% block message %}`, stripping `layouts/error.html`'s `max-w-5xl mx-auto` wrapper and `<h1>Error 418</h1>` heading!
> - [ ] **Debug mode on `errors/500.html:L20-47`:** Debug `<details>` accordions use custom `.error-debug-section summary` (`content.css:L327`) rather than `styles.disclosure` (`keyboard_arrow_down`).
> - [ ] **Login route dual behavior (`login.py:L395-433`):** In `CONFIG.testing`, `GET /users/login?test_user=<email>` signs in and redirects `302`, while `GET /users/login` without `test_user` renders `users/logged_in.html` if authenticated or `users/login.html` (`#authMethod`) if signed out.
> - [ ] **`users/agent-login` vs `CONFIG.AGENT_ACCESS_ENABLED`:** Returns `404` if disabled (`login.py:L529-530`); in `lagniappe_settings.yaml:L5`, it is enabled (`'True'`), so `/users/agent-login` renders `Agent access` for any visitor.

---

## 0. Public / Signed Out (`public` — unauthenticated)

### 0A. Permission & Visibility Gate
- [ ] **Signed-out `/` redirects to `/public/` (`home/main.py:L39-40`, `auth.py:L423-428`):** Anonymous `GET /` redirects (`302`) to `/public/` (and `/public/` redirects to `/users/login` if `not has_content`, `public.py:L33-34`).
- [ ] **Public Directory (`/public/`, `public/index.html`) MUST appear without private chrome:** Shows `public_nav` (`logo` + `Sign in` CTA, `public/nav.html:L15-18`) and ONLY published public pages grouped by category (plus `Manual` group if `CONFIG.PUBLIC_MANUAL`), with zero search bar, notifications, or workspace nav menu. *(Prod has `PUBLIC_PAGE_INDEXING=False` / `PUBLIC_MANUAL=False`, so signed-out `/public/` redirects to `/users/login`; verified empty directory as `Agent` on prod with `Home` CTA, and full category `<details>` directory locally as `viewer`/`creator` with `PUBLIC_PAGE_INDEXING=True`.)*
- [ ] **Public Page (`/public/<public_id>`, `public/public.html`) MUST appear read-only:** `pages/main.py:L684-694` renders sanitized `#content.html-content` (`document|safe_html`) and `public_nav(share=...)` (`Share` button, no `Home`/`Sign in` button, no Edit/Tasks/Files/Info chrome); unpublished or invalid `<public_id>` returns `404`. *(`/pages/public/nonexistent999` verified `404` on prod and locally; `/pages/public/45b053f0` verified read-only locally for `viewer`/`creator` while prod `PUBLIC_PAGE_INDEXING=False`.)*
- [ ] **Login screen (`/users/login`, `users/login.html`) MUST appear:** When signed out without `test_user`, shows `#authMethod` (`Sign in to your account`, `Sign in with email`, optional Google button if `google_available` and `CONFIG.production`, optional `Explore read-only demo`, optional `login-notice`) — NOT `users/logged_in.html`. *(Verified live on deployed `https://lagniappe-experiments.uc.r.appspot.com/users/login` with GIS Google Sign-In + `Sign in with email`; `DEMO_GUEST_EMAIL` and `LOGIN_NOTICE` not enabled on prod.)*
- [ ] **Agent Login (`/users/agent-login`, `users/agent_login.html`) MUST appear when `AGENT_ACCESS_ENABLED`:** Renders `Agent access` form (`code` password input + `Sign in`).
- [ ] **Authenticated/protected routes MUST NOT expose content when signed out:** `/admin`, `/analytics`, `/forms`, `/tasks`, `/users`, `/messages`, `/tools/reports/...`, `/oauth/connection` (`login_url` redirect `302` via `errors.py:L48-56` or `oauth/main.py:L205-206`).

### 0B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* **Public Directory (`/public/`):** Expanding/collapsing category `<details>` (`styles.disclosure`) rotates chevron `keyboard_arrow_down`, reveals page titles + descriptions, and navigates cleanly to `/public/<public_id>`. *(Verified locally under `PUBLIC_PAGE_INDEXING=True`; prod has `PUBLIC_PAGE_INDEXING=False`.)*
- [ ] *(Desktop)* **Public Page (`/public/<public_id>`):** Clicking `Share` (`[data-role="share-button"]`, `publicShare.ts:L42-98`) triggers `navigator.share` / clipboard copy (`Share` -> `Copied`) or opens `[data-role="share-fallback"]` with readonly `#public-share-url` input (`w-72` popover) and updates `[data-role="share-status"]`. *(Verified locally on `/pages/public/45b053f0`; prod has `PUBLIC_PAGE_INDEXING=False`.)*
- [ ] *(Desktop)* **Login multi-step flow (`login.ts`, `login/forms.ts`):** *(Verified live on deployed `https://lagniappe-experiments.uc.r.appspot.com/users/login` after `[PUB-ANON-01]` fix.)*
  - Click `Sign in with email` -> transitions to `#emailCheck` and immediately focuses `input[type='email']`; clicking `Continue` with empty/invalid email shows `"Please enter a valid email address"`; clicking `Back` returns to `#authMethod`.
  - Valid email calls `GET /users/check-user-status` and transitions to `#signIn` (`Enter your password` with immediate password focus, `Remember me` checkbox syncing `lagniappe_remember` cookie, `Forgot your password?`, `Use a different email`) or `#firstTimeSetup`.
  - `#forgotPassword` validates empty email and `Back to Sign In` returns to `#signIn`.
  - `?mode=resetPassword&oobCode=bad` activates `#resetPassword` (`Checking Link` -> error + `Request a new reset link`); `?mode=verifyEmail&oobCode=bad` activates `#verifyEmail` (`Forgot your password?`).
- [ ] *(Desktop)* **Agent Login (`/users/agent-login`, `login.ts:L27-73`):** Submitting an invalid access code shows inline `[data-role="error"]` (`"Invalid access code"` on 401, or rate-limit 429 message) and re-enables button (`Signing In` -> `Sign in`). *(Verified live on deployed `lagniappe-experiments` with wrong code -> `401` and valid access code sign-in.)*
- [ ] *(Desktop)* **Offline (`/offline`, `home/offline.html`) & Error pages (`400/403/404/418/500`):** Visit `/offline` (`Page Not Available`) and `/nonexistent-route` (`Error 404`: `"That page was not found on this server."`) — check stripped navbar (`logo` linking to `/`), copy, and layout.
- [ ] *(Mobile)* At `390×844`, verify `/public/`, `/public/<public_id>` (including `[data-role="share-fallback"]` popover positioning `right-0 w-72` — check for clipping/overflow!), `/users/login` (all sub-forms), `/users/agent-login`, `/offline`, and `/404` have zero horizontal overflow and ≥ `36×36px` touch targets. *(Verified live on deployed `lagniappe-experiments` after `[PUB-ANON-02]` fix for `/users/login`, `/users/agent-login`, `/offline`, and static `404.html`; public directory & `/pages/public/45b053f0` verified locally with `PUBLIC_PAGE_INDEXING=True`.)*

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **`public/nav.html` on `/public/` MUST show `Home` instead of `Sign in`:** `public/nav.html:L12-14` (`current_user.is_authenticated` is `True`).
- [ ] **`/users/login` (without `?test_user=`) MUST render `users/logged_in.html`:** `login.py:L396-397` shows `"You are logged in"`, `"Signed in as [Review] Viewer"`, `Home` button, and `Sign out` button (`POST /users/logout`).
- [ ] **`Error 403` (`errors/403.html`) MUST appear on restricted routes:** Navigating to `/admin` or `/analytics` renders `Error 403` with `layouts/stripped.html` navbar (`logo` -> `/`) and user-friendly 403 copy (`"You do not have access to this page. If you think that is a mistake, ask the site owner to update your permissions."`).
- [ ] **OAuth `/oauth/connection` gate (`oauth/main.py:L57-62,203-217`):** Locally on `127.0.0.1:5050` returns `404` due to `mcp_issuer` host check; on matching host, `viewer` (active, non-public) is eligible (`remote_mcp.py:L154-161`) and renders `oauth/connection.html`. *(Verified HTTP `200` `AI connections` live on deployed `https://lagniappe-experiments.uc.r.appspot.com/oauth/connection` across Desktop & Mobile after `[PUB-ANON-02]` fix.)*

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* On `/public/`, verify `Home` link in `public/nav.html` returns to `/`, and if `not has_content`, note `public/index.html:L71-72` empty state `Sign in` button behavior.
- [ ] *(Desktop)* On `/users/login` (`logged_in.html`), clicking `Sign out` (`shared/logout.ts`) posts `/users/logout` and redirects back to `/users/login` (login screen). *(Verified live on deployed `https://lagniappe-experiments.uc.r.appspot.com/users/login`.)*
- [ ] *(Desktop)* On `/403` (`/admin`), `/404` (`/does-not-exist`), and `/offline`, verify `layouts/stripped.html` brand logo navigates to `/`.
- [ ] *(Mobile)* At `390×844`, verify `logged_in.html`, `/public/`, `/public/<public_id>`, `/403`, `/404`, and `/offline` fit cleanly without horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`
- [ ] `public/index.html` disclosures use `styles.disclosure` (`keyboard_arrow_down`); `errors/403.html` & `errors/404.html` have single `<main>` (`layouts/stripped.html:L38`)
- [ ] Zero uncaught JS console errors

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **`public/nav.html` on `/public/` MUST show `Home`**, `/users/login` MUST show `users/logged_in.html` (`Signed in as [Review] Editor`), and `/admin` / `/analytics` MUST render `Error 403`.
- [ ] **`delete/dne.html` gate (`site.py:L198-208`, `responses.py:L1076-1077`):** Verify missing entity delete URL behavior returns `404` (from `@permission` before `delete_entity`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `/public/`, `/public/<public_id>` Share flow, `/users/login` (`logged_in.html`), and `/403` (`/admin`) match `viewer`.
- [ ] *(Mobile)* Verify `390×844` parity on `/public/`, `/public/<public_id>`, `/users/login`, and `/403`.

### 2C. Consistency, Visual Polish & A11y
- [ ] Consistent `Home` CTA and `Share` popover styling across Desktop and Mobile

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **`public/nav.html` on `/public/` MUST show `Home`**, `/users/login` MUST show `users/logged_in.html` (`Signed in as [Review] Creator`), and `/admin` / `/analytics` MUST render `Error 403`.

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `/public/`, `/public/<public_id>`, `/users/login` (`logged_in.html`), and `/403` (`/admin`).
- [ ] *(Mobile)* Verify `390×844` parity across `/public/`, `/public/<public_id>`, `/users/login`, and `/403`.

### 3C. Consistency, Visual Polish & A11y
- [ ] Confirm `Share` button, `logged_in.html` `Home` / `Sign out` buttons, and error layouts follow `REVIEW_GUIDE.md`

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **`public/nav.html` on `/public/` MUST show `Home`**, `/users/login` MUST show `users/logged_in.html` (`Signed in as [Review] Admin`), and Owner-only routes (`/l/site-configuration`, `/l/site-administrators`) MUST render `Error 403` (`errors/403.html`).

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `/public/`, `/public/<public_id>`, `/users/login` (`logged_in.html`), `/offline`, and `/403` (on `/l/site-configuration`) + `/404`.
- [ ] *(Mobile)* Verify `390×844` parity across all `public-auth` routes.

### 4C. Consistency, Visual Polish & A11y
- [ ] Confirm `errors/500.html` (if triggered locally with `CONFIG.local=True`) debug `<details>` sections don't overflow mobile viewports

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **`public/nav.html` on `/public/` MUST show `Home`**, `/users/login` MUST show `users/logged_in.html` (`Signed in as Caleb`), and `/oauth/connection` (when host matches `mcp_issuer`) shows `AI connections` with `auto_execute` status (`oauth/connection.html:L46-50`). *(Signed in as `Owner`; `/oauth/connection` returns `404` locally when host does not match `mcp_issuer`.)*

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Full check of `/public/`, `/public/<public_id>`, `/users/login` (`logged_in.html` + `Sign out` -> login page), `/users/agent-login`, `/offline`, and `/404`.
- [ ] *(Mobile)* Full `390×844` check across all `public-auth` surfaces.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop and Mobile with zero console or network errors (aside from deliberate 403/404 error-page tests)
