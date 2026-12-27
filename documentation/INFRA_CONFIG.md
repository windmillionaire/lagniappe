# Infrastructure Configuration

`config/` is the runtime-safe configuration package uploaded with the Flask
application. It reads fixed YAML/JSON files and validates settings shared by the
application and local tooling. Runtime startup consumes an immutable
`RuntimeSettings` snapshot; installer and runner workflows use mutable
`SettingsDraft` documents through the compatible `SETTINGS` singleton. It never
imports `installer/` or `runner/`; both are local-only packages excluded from
App Engine uploads.

Use the adjacent guides for configuration-producing workflows:

| Guide | Covers |
| --- | --- |
| [INFRA_SETUP.md](INFRA_SETUP.md) | Installer commands and high-level flow. |
| [INFRA_SETUP_CLOUD.md](INFRA_SETUP_CLOUD.md) | GCP resources, IAM, buckets, domains, and runtime identity. |
| [INFRA_SETUP_RECOVERY.md](INFRA_SETUP_RECOVERY.md) | Recovery snapshot, doctor/repair, and checkout recovery. |
| [INFRA_RUNNER.md](INFRA_RUNNER.md) | Repository-local command and gcloud/ADC boundary. |
| [INFRA_DEPLOYMENT.md](INFRA_DEPLOYMENT.md) | Deployment, release preparation, handlers, and update/upgrade. |
| [INFRA_EXPERIMENTS.md](INFRA_EXPERIMENTS.md) | Opt-in experiments settings, account bootstrap, execution and measurements. |

## Fixed files

`config/__init__.py` derives the repository application root from its own path,
not the caller's current directory. `LAGNIAPPE_CONFIG_ROOT` exists only for
isolated tests.

| File | Role |
| --- | --- |
| `lagniappe.yaml` | Generated App Engine deployment descriptor. |
| `index.yaml` | Generated Datastore indexes. |
| `config/browser_protocol.json` | Versioned browser/service-worker vocabulary. |
| `config/files/lagniappe_settings.yaml` | Secret-bearing runtime settings and recovery snapshot. |
| `config/files/lagniappe_dev.yaml` | Local gcloud target and dev/test overrides. |
| `config/files/application_default_credentials.json` | Optional checkout-local human ADC file (owner-only, ignored by Git and App Engine uploads). |
| `config/files/lagniappe_generation.json` | Generated-file source marker. |
| `package.json` | Application version and frontend toolchain. |
| `lagniappe/web/static/manifest.json` | Generated PWA manifest. |

The deployment descriptor, indexes, and files under `config/files/` are local
to each installation and ignored by Git. Their reusable defaults and builders
are tracked; setup generates the files for each installation. The PWA manifest
is tracked; setup and deployment regenerate both `name` and `short_name` from
the current installation's `APP_NAME` while refreshing icon cache versions.
The checked-in manifest does not select an installation or override its settings.

`Directory` and `File` enums expose the known project paths and parse/save
helpers. Do not add dynamic path discovery or upward searching to runtime
configuration.

## Current installation

For an optional private Cloud operator, the same two YAML files and Redis trust bundle can be published as one Secret Manager version. The task restores them into its own checkout. [Cloud operator setup](INFRA_CLOUD_OPERATOR.md)

The checkout and its saved local configuration together identify the installation
being managed. Separate checkouts can manage unrelated installations while
sharing the same source revision. A branch name or directory name does not
select an application mode or deployment target.

| Needed value | Source in this checkout |
| --- | --- |
| Cloud project and app origin | `GOOGLE_CLOUD_PROJECT`, `CUSTOM_DOMAIN` and `APP_URL` in `config/files/lagniappe_settings.yaml`; use the custom HTTPS domain when configured, otherwise `APP_URL`. |
| Operator account and gcloud configuration | `gcloud_config.NAME`, `ACCOUNT` and `PROJECT` in `config/files/lagniappe_dev.yaml`; the saved project must agree with the application settings. |
| MCP connection | `MCP_NAME` and `MCP_RESOURCE` in the application settings; verify the connected client targets that endpoint. |
| Experiments mode and permissions | `EXPERIMENTS_*`, AI and agent-access settings in the application settings, plus the current app user's permissions. |
| Hosted test resources | This checkout's generated `reports/hosted-e2e/setup.json` and `state.json`, validated against its saved project. |

Use the installer or runner's target validation before provider operations. A
browser login, connected MCP server, or active gcloud configuration may belong
to another installation. If the local configuration is missing or inconsistent,
resolve it through setup or the operator before choosing a live target.

Read only the settings needed for the task and decode their saved values through
the configuration helpers. Keep credentials out of logs and tracked files.
Installation-specific notebook links and operator instructions belong in that
installation's app or ignored local notes. Public project links, fixture values
and historical run provenance do not select the current installation or confer
authority to change it.

## Settings writes

`from config import SETTINGS` lazily creates one `SettingsDraft` for setup and
deployment workflows. Importing the configuration package or loading runtime
settings does not construct that draft. Explicit `SettingsDraft()` instances
load their own documents, including independent nested containers; `Settings`
remains a compatibility alias for this class. Within a draft, dictionary
identities remain stable while builders apply changes in place.

`SETTINGS.save()` writes the generated set; passing a specific `File` writes
only that target. Unchanged documents are not replaced. Saving affects future
runtime loads, while existing snapshots retain their original values. The
existing `reload(config)` source-upgrade boundary discards the lazy singleton;
subsequent `SETTINGS` imports load the current saved files. As before, helpers
holding old imported objects must be refreshed by the upgrade workflow.

Installer generation uses `installer/config_builders.py` with explicit settings
mappings, package version, and generated secret defaults. Builders return new
document mappings; `installer/create_config.py` owns secret creation, applying
those results in place, and persistence. This preserves the existing installer
dictionary identities without sharing mutable documents with runtime startup.

Writes use UTF-8/LF, a same-directory temporary file, flush/fsync,
`os.replace`, and a parent-directory fsync where supported. Empty documents are
rejected. Secret-bearing files receive owner-only POSIX mode and a restricted
Windows ACL where available.

The application settings file stores booleans/numbers as text and structured
values as JSON strings. `decode_app_settings` provides the shared conversion
used by `File.load()` and doctor; native YAML values also remain supported.
Diagnostics must decode this persisted format before applying runtime
validation, rather than passing raw YAML strings to feature-policy checks.

After all generated files exist, `lagniappe_generation.json` records the
SHA-256 generation of `config/constants.py`, excluding the random `BUILD_ID`
line. Deploy verifies the marker and every generated document. Frontend builds
write `BUILD_ID` to `config/constants.py`; it is not an application setting.

## Runtime projections

`load_runtime_settings(environment)` reads saved application settings once and,
for development/testing, reads the matching saved overrides. Production does
not load local development settings, package metadata, deployment descriptors,
indexes, or PWA metadata. The returned `RuntimeSettings` owns recursively frozen
containers; `as_dict()` returns independent plain containers for a consumer.
Its representation omits configuration values.

`Config(settings=None)` loads a snapshot at normal application startup, or uses
an explicitly supplied snapshot and its environment. Validation and
normalization operate on an independent dictionary copy. The `CONFIG`
attribute API, credential caches, and live Datastore settings remain unchanged.
File edits do not hot-reload an existing application process.

`SettingsDraft.snapshot(environment)` uses the same projection rules with the
draft's current in-memory application settings and overrides. Its compatible
`app_config`, `dev_config`, and `test_config` properties return fresh mutable
copies. There are no projection caches to clear: draft edits appear in the next
projection without a save, and editing a returned projection cannot change the
draft. In particular, dev/test previews now consistently use the current draft
application settings rather than mixing saved application settings with draft
overrides.

Draft documents and convenience projections:

| Projection | Source |
| --- | --- |
| `APP` | Application settings YAML. |
| `DEPLOY` | App Engine YAML. |
| `DEV` | Local development YAML. |
| `GCLOUD_CONFIG` | Saved name, account, project, and billing account. |
| `DEV_CONFIG`, `TEST_CONFIG` | Environment-specific overrides. |
| `app_config`, `dev_config`, `test_config` | Fresh projections of current draft values. |
| `BROWSER_PROTOCOL` | Shared versioned browser protocol JSON. |

Environments are `development`, `testing`, and `production`. Precedence is
application settings, built-in testing defaults, explicit environment overrides,
then validated hosted-test overrides. Testing enables agent access,
analytics, AI observability, and the public manual for deterministic E2E
contracts. Local and hosted tests default experiments mode, execution, and
request diagnostics to off, independently of the installation's settings;
targeted experiments tests can opt in with explicit test overrides, which
still take precedence. Production and development retain the installation's
experiments settings. Local test URLs use
the final server name and port; hosted tests retain their validated HTTPS URL.

Configuration display and recovery exports use `read_saved_app_settings()`.
This reads fresh persisted YAML values without decoding their string format,
excludes `BUILD_ID`, and does not construct a draft. The compatible
`SettingsDraft.app_settings` property delegates to this reader. Existing
owner/admin access checks and live-setting recovery overlays remain in their
route and recovery-service owners.

### Runtime secrets backend (`SECRETS_BACKEND`)

Installations default to `SECRETS_BACKEND: local_yaml` (preserving existing
installations without migration) or may opt into
`SECRETS_BACKEND: secret_manager` (`config/secrets.py`), which keeps runtime
secrets out of `config/files/lagniappe_settings.yaml` and stores them in one
GCP Secret Manager JSON secret (`lagniappe-runtime-secrets`, version alias
`current`) with least-privilege `roles/secretmanager.secretAccessor` granted to
`RUNTIME_SERVICE_ACCOUNT_EMAIL` on that secret only.

- **Stored in Secret Manager when `SECRETS_BACKEND: secret_manager`:**
  top-level `SECRET_KEY`, `GIBBERISH`, `AGENT_ACCESS_CODE`, `REDIS_PASSWORD`,
  and `SENTRY_DSN`, plus nested `AUTH_EMAIL_CONFIG.password` and
  `AI_EMAIL_CONFIG.resend.{webhookSecret,inboundApiKey,sendingApiKey}`.
- **Kept in `config/files/lagniappe_settings.yaml`:** all non-secret settings
  and non-secret sibling fields (`AUTH_EMAIL_CONFIG` host/port/sender/username,
  `AI_EMAIL_CONFIG` domain/ids/sender, `IDENTITY_PLATFORM_CONFIG`, `SENTRY_JS_DSN`,
  and `SECRETS_BACKEND` / `SECRETS_SECRET_NAME` / `SECRETS_VERSION`).
- **Persistence & hydration boundary:** `SettingsDraft.save()` writes extracted
  secrets to Secret Manager first and strips them before writing YAML while
  keeping `SETTINGS.APP` unified in memory; `load_runtime_settings()` hydrates
  secrets once per process startup into immutable `RuntimeSettings`.
  `./setup.sh doctor` verifies that no runtime secrets leaked onto disk and
  probes Secret Manager metadata and IAM without reading secret values.

## Identity and credentials

Configuration names distinct responsibilities:

| Setting | Responsibility |
| --- | --- |
| `ADMIN_EMAIL` | Singleton application Owner. |
| `INSTALLER_EMAIL` | Human who provisioned the project. |
| `DEPLOYER_EMAIL` | Human authorized to deploy and run operator data workflows. |
| `BOOTSTRAP_ADMIN_EMAIL` | Exact temporary application bootstrap identity, or empty. |
| `RUNTIME_SERVICE_ACCOUNT_EMAIL` | App Engine attachment and runtime Google client identity. |
| `INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL` | Expected Cloud Tasks/Scheduler OIDC subject. |

Runtime Google clients use project-bound Application Default Credentials.
App Engine obtains them from the attached service account. Local development
and tests start from the checkout's saved human ADC
(`config/files/application_default_credentials.json` when present and no
external `GOOGLE_APPLICATION_CREDENTIALS` override is set, otherwise ambient
ADC) and impersonate the runtime account through `CONFIG.google_credentials`.
Project mismatch or missing explicit identities fails before provider clients
are used. No service-account key file is part of this contract.

Application roles and AI entitlement live on User entities, not in these
identity settings.

For delegated installations, the Owner-only **Admin / Site Settings /
Installation Access** projection shows these non-secret identities and the
authentication-email service, sender, and SMTP login. The section and its JSON
payload are absent when Installer and Owner are the same account. It reports
application handoff configuration as complete only when
the saved deployer is the distinct permanent Owner and bootstrap access is
empty. That state does not claim live IAM convergence: the Owner must follow
the project-IAM link and verify the historical installer separately. The panel
warns when the authentication-email sender or SMTP login still matches the
installer, because that Workspace mailbox must be reconfigured before it is
suspended or deleted. Additional Administrators likewise receive neither the
panel nor its JSON payload.

## Regions and provider settings

`APP_ENGINE_LOCATION` stores App Engine's immutable spelling, such as
`us-central`. `RESOURCE_REGION` stores the regional service spelling used by
Cloud Tasks and Scheduler, such as `us-central1`. Both are required.

Redis uses `REDIS_TLS`, `REDIS_CA_CERT`, and the normal endpoint/password
settings. Enabled TLS requires a readable CA PEM and hostname verification;
invalid TLS configuration never falls back to plaintext. Setup can embed the
PEM as `REDIS_CA_PEM` in the recovery snapshot and materializes the fixed local
path during recovery. The setup handoff directs operators to create or reuse a
Redis Cloud database on Google Cloud in this same `RESOURCE_REGION`; its free
30 MB Essentials choice is for disposable test installations, while the
installer's configurable TLS flow requires a paid plan. The required
`volatile-ttl` policy is edited on that database page and is not considered
saved until the Redis Cloud **Review changes** confirmation completes.

Authentication settings and their public/secret boundaries are documented in
[AUTHENTICATION.md](AUTHENTICATION.md). AI email configuration is documented in
[AI_EMAIL.md](AI_EMAIL.md).

## AI settings

AI email installation settings contain the provider, enabled flag, receiving
domain, and Resend resources/credentials. Its single `ai` alias and locked limits
are owned by `config/ai_email.py`; they are not operator settings. Runtime
normalization ignores saved policy metadata without editing the generated file,
and source upgrades do not convert a workflow-specific email configuration
version. Only installer workflows generate installation settings. See
[AI_EMAIL.md](AI_EMAIL.md).

Deployed defaults include `AI_MODEL`, `AI_UTILITY_MODEL`, `AI_IMAGE_MODEL`, and
`AI_LOCATION`. The Datastore `site/ai` row is the live authority for new
generations and the Administrator form (including the opt-in boolean
`AI_AUTO_EXECUTE`, which defaults to `false` fail-closed); deployed values are
the fallback for model settings.
Each top-level generation resolves one model and pins it through its calls.
The current defaults are `gemini-4-neon` for primary generation,
`gemini-helium` for utility work, and `gemini-nano-banana-3` for image
generation, using the `global` endpoint. Existing saved `site/ai` choices are
preserved across update and restore operations rather than silently replaced.

`config/ai_models.py` owns the curated model catalog, live discovery, caching,
capability filters, and pricing URL. `config/ai_settings.py` validates saved
choices. `AI_OBSERVABILITY` is an independent default-off operator choice; it
does not enable page-view analytics, and `ANALYTICS` does not enable AI
generation summaries.

Detailed generation and job behavior belongs in [AI_CONTEXT.md](AI_CONTEXT.md)
and [BACKEND_JOBS.md](BACKEND_JOBS.md), not in runtime configuration.

## Public-page discovery settings

`PUBLIC_PAGE_INDEXING` defaults to `false`. The deployed value is a recovery
and setup fallback; the Datastore `site/public_pages` row is the live authority
used by the public directory, `robots.txt`, the sitemap, public metadata, and
Site Settings. Saving the Administrator setting takes effect immediately. The normal setup update,
upgrade, and recovery paths copy the live value into generated application
configuration for the next deployment.

App Engine handler definitions are owned by `config/constants.py`. The dynamic
`public`, `robots.txt`, and `sitemap.xml` prefixes are declared there and the
old static robots handler is intentionally absent. Do not hand-edit
`lagniappe.yaml` to change this surface; regenerate it through the normal
configuration workflow.

Publishing a page and allowing search discovery are separate decisions. Public
links work while site discovery is off. Each Page stores a versioned,
Datastore-unindexed `public_settings` object. Schema version 2 contains an
indexing opt-out, optional public title, description, embedded-document preview
image, and nullable `directory_category` URL-safe key. The route accepts that
key only when it identifies a Category currently attached to the Page. A null,
missing, or no-longer-valid selection uses the generic `Public Pages` group.
Internal page descriptions, page photos, and unselected Category labels are
not automatic public metadata.

## Error reporting and agent access

Backend `SENTRY_DSN` and browser `SENTRY_JS_DSN` destinations are independent
settings. At runtime, a missing, null, or blank browser DSN disables browser
reporting; it never falls back to the backend destination. Explicit browser DSNs
are whitespace-trimmed, and the backend setting is left unchanged. Setup still
supplies both destinations when monitoring is configured, including an explicitly
shared destination for an operator's own project.

Both paths remove request payloads and identity context, allowlist structural
request metadata, redact recognized credentials, and bound nested context. Error
messages and stack traces remain diagnostic content.

Backend tracing and profiling use the optional `SENTRY_TRACES_SAMPLE_RATE` and
`SENTRY_PROFILE_SESSION_SAMPLE_RATE` settings. Each accepts a finite value from
`0.0` through `1.0`; both default to `1.0` for backward-compatible reporting.

Optional agent access uses `AGENT_ACCESS_ENABLED`, `AGENT_ACCESS_EMAIL`,
`AGENT_ACCESS_NAME`, and `AGENT_ACCESS_CODE`. Successful login resolves to a
normal User and normal group permissions.

The bearer-authenticated external planning API follows the AI policy below.
Setup removes the retired `EXTERNAL_AGENT_API_ENABLED` key from generated
settings. User AI eligibility, credential revocation, and ordinary workspace
permissions also apply; external access does not invoke the site’s AI provider.

## AI policy and remote MCP

`AI_ENABLED` and `EXTERNAL_AI_ENABLED` are independent strict booleans in
application settings. `AI_ENABLED` controls owner-billed built-in provider calls
and on-site AI controls throughout the UI, including Admin model selection,
Automations, AI Email, and per-user AI tiers. `EXTERNAL_AI_ENABLED` controls
both Remote MCP OAuth and direct REST API/skill/connector access (including
existing credentials) without requiring built-in Vertex AI. When
`EXTERNAL_AI_ENABLED` is enabled with `AI_ENABLED: false`, Home keeps **Plans &
Reports** visible without the on-site AI composer, and Admin Site Settings shows
only the **Allow automatic plan execution** control without Vertex AI model
pickers. These are installer policy, separate from per-user AI entitlement and
live settings in Admin → Site Settings.

Normal installation asks for built-in AI and external API/MCP independently,
printing the three default models only when built-in AI is enabled. Legacy
configurations with `AI_ENABLED: false` and no saved `EXTERNAL_AI_ENABLED`
default external access to `false` so upgrades do not enable it implicitly.
Existing choices are preserved by update/recovery. Source upgrade asks for AI
choices when `EXTERNAL_AI_ENABLED` has not yet been recorded; selecting external
API/MCP provisions Remote MCP during that upgrade's deployment. Later upgrades
preserve the saved choice. `./setup.sh ai` changes either switch independently
and offers to deploy them.
When external AI is selected, setup also asks for an MCP connection name and
saves it as `MCP_NAME`. The default is the installation's saved `GCLOUD_CONFIG`
name plus `-mcp`; an existing choice is offered unchanged. Source upgrade asks
only for this name when external AI is already selected but the name is absent.
Updates and recovery retain it, including while AI is disabled.
Legacy configurations lacking the flags retain their existing built-in and REST
API behavior on ordinary update; missing external policy does **not** implicitly
install a Cloud Run service. A previously enabled remote service
continues to be selected through its saved `MCP_RESOURCE`. New installations
always save explicit choices. Normal config generation also writes the
`AI_ENABLED` default explicitly when it was absent.

MCP connection and deployment details are flat application settings, validated
by `config/remote_mcp.py`. Setup collects the connection name and discovers the
endpoint and runtime identity from the selected project and verified Cloud Run service:

| Field | Contract |
| --- | --- |
| `MCP_NAME` | Installation's connection name for manual commands and ChatGPT plugin setup. 1–64 ASCII letters, digits, hyphens or underscores, starting with a letter or digit. |
| `MCP_RESOURCE` | Exact canonical Cloud Run `status.url` plus `/mcp`, on a different origin from the application. |
| `MCP_SERVICE_ACCOUNT` | Exact MCP runtime identity in this project. |
| `MCP_VERSION` | Desired 32-character hexadecimal source fingerprint. |

The endpoint and service account must be present together. Without them, MCP
OAuth is unavailable. Disabling external AI retains both values for re-enabling.
There is no separate MCP or per-client switch, and no actor list in CONFIG.
Eligible active non-public users may connect within their workspace permissions.
The name is a client-facing alias, independent of the Cloud Run service,
service accounts and OAuth client IDs. Changing it updates the manual for new
connections; existing client registrations keep their local names. Runtime
configuration without a saved name uses `lagniappe-remote` until setup collects
the installation's choice.

The issuer is derived from `CUSTOM_DOMAIN` when configured, otherwise `APP_URL`.
It is a canonical HTTPS origin without a path or trailing slash. The upstream
API and Google ID-token audience use that origin plus `/api/v1`. URLs reject
credentials, query strings, fragments, ports and noncanonical host spelling.
Changing the canonical app origin or MCP resource requires reconnection.

Supported client identities and callback rules live in application code:
ChatGPT uses its fixed metadata URL and callback; Codex uses `lagniappe-codex`
and an exact loopback callback with an optional valid port. Incoming OAuth
requests must match those rules; they do not choose the server’s trust policy.

The installer compares the actual ready Cloud Run revision and its matching
label, image and environment before deciding whether a redeploy is necessary.
It does not equate a locally saved version with deployment success. Recovery
validates and retains these settings; doctor reports component drift.

Cloud Run reads only `LAGNIAPPE_MCP_ENABLED`, `LAGNIAPPE_MCP_ISSUER` and
`LAGNIAPPE_MCP_RESOURCE`; Google identity comes from runtime metadata. No app
settings file, user API key, client secret or service-account key is copied
there. Disabled bootstrap permits reading the canonical URL before publishing
the app configuration and activating the service.

See [Authentication](AUTHENTICATION.md#remote-mcp) and
[Deployment](INFRA_DEPLOYMENT.md#remote-mcp-service) for authorization and lifecycle.

## Runtime-safe exports

Runtime code imports only configuration surfaces:

```python
from config import SETTINGS, Directory, Environment, File
```

Local commands import `runner/` directly. Installer modules import their
concrete orchestration owners. Do not re-export local runner or installer
functions from `config`.

`config.deployment` owns `DeploymentSettingsError`, a `ValueError` subclass,
alongside deployment normalization. Validation does not import the application.
`lagniappe.core.exceptions` re-exports the same class for runtime callers.
