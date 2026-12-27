# Authentication

Lagniappe uses standalone Google Cloud Identity Platform for provider identity
and Flask-Login for application sessions. Provider accounts never grant
application access by themselves: the server verifies the credential, applies
Lagniappe's account and permission rules, and only then creates a session.

Key implementation areas:

| Area | Location |
| --- | --- |
| Provider setup | `installer/identity.py`, `installer/admin.py` |
| Authentication email | `installer/auth_email.py` |
| Runtime settings | `config/files/lagniappe_settings.yaml` |
| Provider service | `lagniappe/core/tools/services/identity_platform.py` |
| Session routes | `lagniappe/web/routes/users/login.py` |
| Login interface | `lagniappe/web/templates/users/login.html`, `src/script/login/` |

See [INFRA_SETUP_CLOUD.md](INFRA_SETUP_CLOUD.md) for provisioning and recovery
commands.

## Provider configuration

Email/password authentication is always enabled through standalone Identity
Platform. Setup initializes the service, confirms the live subtype, enables
the provider, preserves authorized domains, and adds the application host. It
stores only the project ID and public Web API key in
`IDENTITY_PLATFORM_CONFIG`.

The browser key identifies the project and attributes API quota. It is not a
Google Cloud credential, application session, or authorization to Lagniappe
data. Administrative setup is authorized by the installer's ADC identity and
the enabled Identity Toolkit service.

Google sign-in is optional. `GOOGLE_SIGNIN_ENABLED` records the operator's
choice and defaults to enabled; an absent value is normalized to enabled. When
disabled, email/password remains available and setup skips OAuth and Google
provider reconciliation without deleting provider resources.

For Google sign-in, the operator creates a Web application client using the
origin and `/users/google-signin` callback printed by setup. Setup verifies the
downloaded client JSON before updating Identity Platform. Lagniappe stores the
public client ID; Identity Platform stores the client secret.

## Authentication email

Lagniappe sends verification and password-reset mail through its configured
SMTP provider. `AUTH_EMAIL_CONFIG` contains the host, port, TLS mode,
credentials, sender address, and sender name. New settings replace the active
sender only after a successful test message, and TLS certificate validation is
always enabled.

The server requests an action code from Identity Platform, embeds it in the
local `/users/login` action URL, and sends that URL through SMTP. Provider
access tokens and SMTP credentials never reach the browser.

Custom-domain setup validates the sender and guides SPF, DKIM, and DMARC
configuration. AI email uses the same sender but separate receive and send
credentials; see [AI_EMAIL.md](AI_EMAIL.md).

On an existing installation, `./setup.sh email` replaces the active delivery
configuration transactionally. Without a custom application domain it guides
a new Gmail or Google Workspace App Password, defaults the sender to the
permanent Owner, tests delivery before saving, and then offers to deploy. With
a custom domain it uses the configured SMTP-provider path instead. A failed or
cancelled test leaves the deployed sender unchanged.

## Browser/server trust boundary

`GET /l/identity-config` returns the public project ID and Web API key. The
browser uses the Identity Platform REST endpoints for account creation,
password sign-in, and action-code application, then sends the short-lived ID
token to `POST /users/login-identity`. It does not persist provider refresh
tokens.

Immediately before session handoff, the client refreshes the Flask-WTF token
from `GET /l/token`. A response explicitly identified as a CSRF failure is
refreshed and retried once.

The server verifies:

- Secure Token signature;
- exact project audience and issuer;
- subject and email;
- verification state; and
- the matching Lagniappe account and access policy.

Unknown and returning addresses receive the same ordinary password failure so
the sign-in route does not enumerate accounts. Identity Platform account
creation on a public-registration site still does not create a Lagniappe
session until the application rules pass.

## Google sign-in path

Google Identity Services initially renders a local fallback button, then
replaces it with Google's iframe. Its SDK injects the fallback button's styles
inline, copying the nonce from its script element. The login response generates
a fresh nonce and authorizes those styles in its CSP. The `/gsi/style` resource
only contains container styles; loading it early does not style the fallback
button and cannot prevent an oversized logo when inline styles are blocked.
The CSP allows only the required Google `/gsi/` script, style, connection, and frame
paths; `frame-ancestors 'self'` controls who may embed Lagniappe.

The GIS credential is posted to `POST /users/google-signin`. The server:

1. verifies the Google double-submit CSRF token;
2. verifies the credential for the configured OAuth client;
3. enforces private-site provisioning;
4. exchanges it through Identity Platform `accounts:signInWithIdp`;
5. verifies the resulting Identity Platform token; and
6. applies the same Lagniappe account rules used by password sign-in.

Lagniappe does not store Google provider refresh tokens.

Flask-WTF exemption ownership is centralized in
`lagniappe/web/start/blueprints.py`. It exempts only the
`users.login_google` view, not the whole `users` blueprint. The route therefore
must retain `verify_google_csrf` as its separate cookie/body double-submit
boundary before reading or verifying a provider credential.

## Application accounts and roles

Provider identity, Lagniappe roles, and Google Cloud IAM are independent.
`owner` is the singleton application row matching `ADMIN_EMAIL`; `admin` is an
ordinary application role. Neither role follows from a Cloud IAM binding.

Until the owner completes a login, `/users/login` presents owner setup. Google
sign-in is offered when enabled; password setup always uses the email
verification flow.

For a delegated installation, setup enables Google Sign-In and sets
`BOOTSTRAP_ADMIN_EMAIL` to the confirmed installer automatically. On a private
site, that exact address can be provisioned as an
additional Administrator through the Google callback only until the owner has
a `last_login`. The setting is not an address pattern, does not authorize the
password handoff, and does not delete an administrator account when cleared.
The permanent Owner address collected by setup must likewise be the exact
Google account that will sign in, rather than a forwarding alias. Delegated
setup also verifies that account's direct Project Owner binding before setting
the temporary application Administrator. The verified delegated workflow makes
that scoped bootstrap assignment; the IAM binding itself is a handoff
prerequisite, not a general source of Lagniappe application authority. This is
an IAM-policy read performed by the installer session and does not require the
Owner to authenticate on the installer's computer.

After owner initialization:

- a provisioned user without `last_login` enters first-time password setup;
- returning and unknown addresses see the same password screen;
- public sites may offer account creation; and
- Google sign-in on a private site must match a provisioned user.

Adopting a user from the public group applies the owner-defined name, page, AI,
and group settings before subsequent authentication.

## Verification and password reset

Password creation produces an unverified provider credential. After the server
confirms delivery of the verification link, the creation controls are removed.
If delivery fails, the UI returns to ordinary sign-in with safe guidance; the
provider error is reported through the private error path. Signing in with the
created password retries delivery after the sender is repaired.

A user can verify an account and close the page before completing sign-in. If a
later first-time attempt receives `EMAIL_EXISTS`, the client treats the account
as already initialized and opens ordinary password sign-in.

Password reset validates the action code before exposing password controls.
Consumed, invalid, and expired links show a safe message and retain a **Request
a new reset link** action. A successful reset returns to password sign-in.

Before reset lookup, the server checks SMTP availability without using the
submitted address. Sender failure returns the same `503` for every address;
subsequent account lookup and delivery outcomes retain a generic success
response. Provider details go to error reporting, not the browser.

## Availability and failure behavior

Google controls require both explicit operator enablement and usable provider
state. In production, the server reads the live Identity Platform Google
provider configuration. An absent or disabled provider omits the control. A
control-plane read failure leaves an explicitly enabled control available so a
temporary administrative outage does not remove a working sign-in method.

Known provider rejections are normalized whether returned as HTTP errors or an
`errorMessage`. Disabled accounts and providers receive safe UI messages; raw
codes, credentials, and provider text are limited to the privacy-reduced error
path.

Only local post-login destinations survive Google, verification, and reset
handoffs. Authentication routes have focused rate limits. Session and remember
cookies are Secure, HttpOnly, and SameSite=Lax; the non-sensitive remember
preference is separate from authentication state.

Recovery verifies live Identity Platform state and distinguishes absent,
forbidden, mismatched, and unavailable responses. It repairs Lagniappe-managed
configuration without deleting operator-owned APIs, OAuth clients, or provider
resources.

## Agent access

Optional browser-review access uses `AGENT_ACCESS_ENABLED`,
`AGENT_ACCESS_EMAIL`, `AGENT_ACCESS_NAME`, and `AGENT_ACCESS_CODE`. It is off by
default. A successful `/users/agent-login` submission resolves to a normal user
whose permissions remain group-managed in the owner interface.

## External-agent API keys

External-agent API authentication is independent of browser sessions. An
authenticated non-public user can manage up to **10 named active bearer keys**
from their own Settings panel, regardless of the site-funded AI-access level,
with configurable expiration (`30d`, `90d`, `1y`, or `never`) and an independent
per-key `review_only` / `safe_auto_execute` execution policy (legacy single-key
rows remain supported until expired or revoked). Only a SHA-256 digest is
persisted, individual keys can be renamed, toggled, or revoked without affecting
other integrations, and `/api/v1` never falls back to a login cookie. `EXTERNAL_AI_ENABLED` gates
external API access independently of built-in `AI_ENABLED`; normal entity
permissions remain authoritative. See [External Agent API](AI_EXTERNAL_API.md).

## Remote MCP

The optional Cloud Run service uses existing browser login to authorize the
supported ChatGPT, Antigravity, Claude, Claude Code, and Pi CIMD clients and
the pre-registered public Codex client.
`EXTERNAL_AI_ENABLED` gates authorization and existing grants independently of
built-in `AI_ENABLED`. Eligible
active non-public Lagniappe users may connect. There is no actor allowlist in
installation configuration. The login email need not
match the agent account's email. See
[Infrastructure Configuration](INFRA_CONFIG.md#ai-policy-and-remote-mcp).

The main app serves authorization-server metadata at
`/.well-known/oauth-authorization-server` and the `/oauth/authorize`,
`/oauth/token`, and `/oauth/revoke` endpoints. Only authorization code with PKCE
S256 and grant-bound refresh tokens are supported. Client ID, redirect URI,
issuer, and resource are checked exactly. OAuth does not advertise or request
scopes: each request uses the connected user's current workspace permissions.
New OAuth records and token responses omit scope. Previously issued credentials
and clients still sending the former `mcp:use` scope remain compatible; other
explicit scopes are rejected. There is no dynamic client registration or client
secret. Login continuation stores the validated request in a short-lived
server-side record, then uses the clean
`/oauth/authorize` URL through login and consent. Only its opaque reference is
held in a dedicated Secure, HttpOnly, SameSite=Lax cookie scoped to `/oauth`.
Keeping this separate from the main session lets the pending authorization
survive Google's cross-site sign-in POST creating a new session. Consent also
binds its submitted pending reference and actor to the current request, so a
stale form cannot authorize a different attempt or account. Consent and connection
revocation use ordinary session authentication and CSRF protection; only token
exchange and token-possession revocation are exempt views.
CSRF failures on the consent endpoint show the AI connections error page with
sign-in-session mismatch and client-restart guidance. They still return HTTP 400
with `X-Lagniappe-CSRF: invalid`, without issuing a code or redirecting to a client.

Opaque codes and tokens have digest-addressed records in the `mcp_oauth`
Datastore kind. Pending requests last ten minutes, codes five minutes, access
tokens eight hours, and grants at most thirty days. Refreshing mints a new
access token while keeping the grant's refresh token reusable until the grant
expires, is replaced by a new connection, or is revoked, so concurrent
multi-terminal clients sharing local OAuth state do not revoke each other.
Per RFC 8707, `refresh_token` grants may omit `resource` and inherit the
resource already bound to the stored grant (an explicit mismatched `resource`
is still rejected with `invalid_target`).
There is one active grant per Lagniappe user **and client**. Reconnecting
ChatGPT replaces that user's ChatGPT grant; reconnecting Codex replaces only
Codex. **Manage AI connections**
in Settings opens `/oauth/connection`, with separate revoke controls. Browser
logout or switching the browser user does not revoke either connection.

The pre-registered public Codex client is `lagniappe-codex`. Its redirect is `http://127.0.0.1/callback`, allowing only
an optional valid numeric port for Codex's local listener (RFC 8252). Host,
path, query absence, and the actual callback reused at token exchange remain
exact. Claude Code (`https://claude.ai/oauth/claude-code-client-metadata`) and
Pi (`https://pi.dev/oauth/client.json`) are supported native loopback CIMD
clients whose published metadata documents authorize `http://127.0.0.1/callback`
and `http://localhost/callback` with an optional valid RFC 8252 ephemeral port,
and Claude (`https://claude.ai/oauth/mcp-oauth-client-metadata`) uses its fixed
HTTPS callback `https://claude.ai/api/mcp/auth_callback`. No dynamic
registration or client secret is introduced. Authorization responses include
`iss`, as required by public-client flows. OAuth responses also allow the
supported client origins and loopback callbacks in their CSP `form-action`
directive:
browsers apply that directive to the native consent POST's redirect chain.
Other pages retain the ordinary same-origin policy. Consent and revocation use
the shared login button spinner while preserving native POST values and CSRF.
Client identities and callback rules are application constants, not installation
settings. All supported clients are available when MCP and external AI are
configured.

Cloud Run authenticates every MCP request through `/api/v1`, including requests
such as ping that need no domain data. The API requires both the dedicated
service account's Google ID token in `Authorization` and the opaque access token
in `X-Lagniappe-MCP-Token`. It verifies the Google signature, exact service
identity, and audience the canonical app origin plus `/api/v1` before resolving the user
token and current grant. Google's public verification certificates use a
bounded five-minute cache; token signatures, claims, and current user grants
are still verified on every request. Ordinary user permissions still apply.
An OAuth token sent directly as a public API bearer key is rejected; API-key
and OAuth grant revocation are independent.

Disabling `EXTERNAL_AI_ENABLED` stops the OAuth routes and
envelope authentication (independently of built-in `AI_ENABLED`). The saved `MCP_RESOURCE` and `MCP_SERVICE_ACCOUNT`
remain available for re-enabling; the issuer derives from the canonical app URL. Expiry and revocation are enforced during reads, independently
of eventual expired-record cleanup. Application error reporting redacts opaque
secrets and OAuth context. Platform request logs require separate deployment
handling because the initial authorization URL contains query parameters; see
the [deployment lifecycle](INFRA_DEPLOYMENT.md#remote-mcp-service).
