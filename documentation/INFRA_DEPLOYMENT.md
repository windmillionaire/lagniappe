# Infrastructure Deployment and Updates

Deployment joins generated configuration, the frontend production build,
Datastore indexes, App Engine handlers, and release metadata. A deployment must
use one reviewed source/build generation.

## Development deploy

`runner/deploy.py` performs:

1. deploy-surface validation for excluded local-package imports and runtime
   dependencies missing from `requirements.txt`;
2. production frontend validation using the same source/artifact freshness
   checks as the test server, running `npm run build` only when the bundle is
   missing, incomplete, corrupt, non-production, or stale;
3. source and artifact manifest validation for one complete production build;
4. PWA manifest update;
5. Datastore index deployment and readiness checks when requested; and
6. `gcloud app deploy` with the generated descriptor.

Managed installs, updates, and upgrades submit `index.yaml` and wait for Google
to report every declared index as `READY` before deploying the app. The installer
shows the ready count while it waits. A failed index or a six-hour timeout stops
deployment. Inspect the target project's Datastore Indexes page, then rerun
`./setup.sh update` once the issue is resolved. Existing ready indexes are reused.

When `SENTRY_AUTH_TOKEN` is set, production source maps are generated, uploaded,
and removed from static output. Without it, no source maps or upload plugins are
enabled.

When MCP is enabled, `run.py deploy` prepares its cloud resources after the
frontend build and before the App Engine confirmation prompt. It announces
preparation before making provider calls and reports completion afterward.
Slow provider lookups and retries can delay that prompt for several minutes;
the MCP commands run non-interactively with captured output.

`installer/deploy.py` owns the interactive deployment workflow and calls the
same runner helper in publish-only mode for ordinary owner installations. Python
installs the verified production archive from the local cache or GitHub Release.
Branch upgrades can retrieve a candidate archive by its full frontend input digest.
Manifest verification finishes before deployment. Every App Engine deploy command also names the saved target project
explicitly. Interactive setup replaces gcloud's verbose successful-deployment
transcript with one long-running progress line, retains the provider output on
failure, and finishes with Lagniappe's exact saved application URL.
MCP build/deploy messages respect that quiet progress mode; its ready/disabled
summary is printed only after the deployment spinner has finished. Success is
a standard green checked “MCP server is ready” line, without the endpoint URL;
connection details remain available in the app's external-AI instructions. Routine
service-account reconciliation and individual restored-image filenames are
silent; provider retries and restore warnings remain visible.

The installer workflow also reconciles monitoring, verifies custom-domain TLS,
and prints the requested completion summary and upgrade maintenance steps.
Generic gcloud execution belongs to `installer/commands.py`; saved deployment
settings remain in `installer/deployment.py`. Update/upgrade reloads the command
module before its configuration/provider consumers and reloads the deployment
workflow before offering deployment from the replaced checkout.
The old `installer.utils.deploy_to_app_engine` entry point forwards lazily for
upgrade processes that retain their old caller after replacing source.

## Release preparation

Once the branch's Frontend bundle workflow publishes the current frontend,
freeze its archive digest along with the reviewed source.

```bash
venv/bin/python -m runner.frontend_bundle pin
git add config/frontend-release.json
git commit -m "Release Candidate X.Y.Z"
venv/bin/python run.py release-check --base origin/main
```

`release-check` verifies the source digest and archive pin from the exact Git
index, the production mode and version, and every file in the archive's
manifest. Backend and documentation changes can reuse the same archive.
The release workflow enforces the `next/*` or `hotfix/*` branch requirement
using the pull request/event context and verifies the exact candidate commit.
Passing the local tree check alone does not establish release eligibility.

Hosted E2E exports that exact commit for both its App Engine version and Cloud
Run runner image and never rebuilds it. `hosted-e2e create` runs source-quality,
both Python type checks, tooling tests, template/style/mutation checks, and release checks before gcloud
activation or provider mutation. The GitHub workflow then requires the prepared
Cloud Run job to identify the exact release candidate. Manual diagnostic runs
cannot publish release attestation. See
[TESTING_HOSTED_E2E.md](TESTING_HOSTED_E2E.md).

## App Engine upload boundary

`.gcloudignore` root-anchors local directories such as `/testing/`,
`/installer/`, `/runner/`, and the MCP `/mcp/` source tree. Keep
those patterns root-anchored so nested runtime packages are not excluded.
`config/files/` is
excluded, then only `lagniappe_settings.yaml` and optional `redis_ca.pem` are
included.

Cloud Build images use their own explicit ignore files. The hosted-E2E image
includes the shared adapter source and installs its locked environment; its final
stage does not contain uv or pipx. The remote MCP image uses a smaller allowlist
containing only the adapter libraries, package inputs, and container definition.
Neither build context includes private workflow artifacts or application secrets.

`config/constants.py` is the template source for App Engine handlers. Keep
specific static handlers before broad ones:

- versioned `/chunks/*.js` before general JavaScript;
- CSS with the correct UTF-8 content type;
- PDF.js auxiliary assets before general JavaScript; and
- registered dynamic blueprint/root prefixes before the terminal static 404.

The final unknown-path handler serves the authored no-store/no-index 404 page
without starting Gunicorn. Because App Engine static handlers cannot set 404
status, Flask routes requiring exact status must remain in the dynamic
allowlist. Tooling checks keep route prefix constants aligned with blueprint
registration.

## Remote MCP service

MCP is an optional component of the installation, managed by `installer/mcp.py`
through the ordinary `runner.deploy.deploy` path. Select it in the AI section
of setup, during source upgrade when no external-AI choice has been saved, or
later with `./setup.sh ai`. Selecting external AI enables both
MCP and the direct API/skill; disabling external AI closes both. Disabling AI
closes built-in generation and external access together.

### Installation and update order

1. Validate the normal app build and generated configuration. If MCP is selected,
   check the deployer's provisioning permissions and reconcile the dedicated
   service/build accounts, Artifact Registry repository, private build-source
   bucket, OAuth TTL and App Engine authorization-request log exclusion.
2. Compute the MCP source fingerprint. Reuse a matching image or build it with
   Cloud Build. On first installation, create a **disabled** Cloud Run service
   and read its canonical `status.url`; this does not require a running app.
3. Save that URL plus `/mcp` as `MCP_RESOURCE`, the runtime identity as
   `MCP_SERVICE_ACCOUNT`, and desired `MCP_VERSION` in application settings.
   The issuer derives from `CUSTOM_DOMAIN` or `APP_URL`. Publish App Engine normally.
4. Only after App Engine succeeds, enable/update the Cloud Run revision and
   verify its readiness, traffic, runtime identity, image version and environment.
   An unchanged service skips both the build and revision deployment.

This ordering is shared by normal installation, `setup.sh update`, source
upgrade, recovery/repair, handoff, and `run.py deploy`. The main app is deployed
once. Cloud Build builds an image; the installer then deploys that image. A
failed app deployment leaves the prepared MCP service disabled, or the previous
service revision in place. A failed MCP activation returns an error even though
the app may already be available. Retry with `./setup.sh mcp`; completed resources
and images are reused. That focused command asks `Deploy app now [y/N]`, then
publishes the matching app configuration using the normal prebuilt-app path.
Declining skips deployment and MCP reconciliation.
If initial setup defers app deployment, its final instructions include this
command after manual app setup.

`MCP_VERSION` is a SHA-256 fingerprint (first 32 hexadecimal characters) of the
service source, container/locked build inputs and managed runtime arguments. It is desired state,
not a claim that deployment succeeded. Cloud Run's `lagniappe-mcp-version` label
and current ready revision provide deployed state. App-only changes do not
change this fingerprint. `setup.sh doctor` checks the selected endpoint and
version without changing cloud resources. There is no wheel release or manual
version bump.

### Resources, identity and build boundary

An existing MCP service may predate the managed build-source bucket and build
identity. A normal upgrade provisions missing build resources without changing
the canonical MCP endpoint. A confirmed bucket-not-found response is eligible
for creation; permission failures and ambiguous provider errors stop deployment.
The running service uses its deployed image, not the build-source bucket.
Bucket ownership checks request raw Storage API metadata because gcloud's
default display omits the project number. Missing ownership metadata stops
deployment separately from a confirmed project mismatch.

The component runs in the owner's existing Google Cloud project and resource
region. Setup creates the MCP runtime and build accounts there, records each
successful creation, and waits with bounded backoff for IAM readback before
applying their roles. A missing readback immediately after creation is retried;
permission failures stop provisioning. Later runs reuse accounts already found.
Standard resource names are:

| Resource | Name / purpose |
| --- | --- |
| Cloud Run service | `lagniappe-mcp` |
| Artifact Registry Docker repository | `lagniappe-mcp` |
| Runtime account | `lagniappe-mcp@PROJECT.iam.gserviceaccount.com`; a saved exact account is preserved |
| Build account | `lagniappe-mcp-build@PROJECT.iam.gserviceaccount.com` |
| Private build-source bucket | `PROJECT-mcp-builds` |
| Firestore TTL | `mcp_oauth.expires_at` |
| `_Default` log-sink exclusion | `remote-mcp-oauth-query`; excludes App Engine OAuth request URLs and referrers |

Account names above are defaults. The app runtime/internal-caller account, MCP
runtime account and MCP build account must remain distinct. If a default name
collides, setup selects a numbered suffix (`-2`, then `-3`, as needed). A saved
MCP runtime account is retained unless it is also an application account; normal
MCP deployment repairs that collision by saving and deploying a separate MCP
identity. It preserves the app's account and permissions and the canonical MCP
URL. The same account selection is used for provisioning, inspection and handoff.

The OAuth exclusion checks both request-URL fields (`protoPayload.resource`,
`httpRequest.requestUrl`) and referrer fields (`protoPayload.referrer`,
`httpRequest.referer`). Navigation to an ordinary page can carry authorization
parameters in its referrer even though that page's own URL contains none.
Reconciliation upgrades the named exclusion in place, re-enables it if needed,
and preserves unrelated exclusions. Keep the consent endpoint's same-origin
referrer policy for CSRF validation; the logging exclusion provides protection
before entries are stored by the default sink. Updating this filter affects new
log entries, not entries already retained. Verify with synthetic OAuth referrers and ordinary control
requests without copying real authorization parameters into diagnostic output.
[Sink changes can take a few minutes to apply](https://docs.cloud.google.com/logging/docs/export/configure_export_v2).
Confirm the saved filter, then send fresh probes after propagation; retained
ordinary controls distinguish exclusion from missing or delayed request logs.

The installer uses the existing project Owner/delegated-installer convention.
It checks the additional Cloud Run, Cloud Build, Artifact Registry, service
account, bucket, logging and TTL provisioning permissions before creating
resources. Scope `serviceAccountUser` to the two accounts, repository management
to the image repository, bucket management to the build bucket, and Run
management to the service. Owner handoff grants those exact resources to the
permanent Owner and removes the installer's direct bindings before removing
the installer's project role. No service-account keys are generated.

The build account gets Artifact Registry writer and staging-bucket object viewer
on those resources, plus project log writer. Cloud Build uses
`CLOUD_LOGGING_ONLY`, as required for this
[user-managed build identity](https://docs.cloud.google.com/build/docs/securing-builds/configure-user-specified-service-accounts).
The runtime account needs no direct Datastore or Storage role: every request
carries the user's OAuth token and the runtime Google identity to the main API,
which checks both. Upload sessions authorize individual transfers.

`mcp/gcloudignore` allows only the service source and build inputs into the
build bucket; application settings, keys, tests, local environments and workflow
fixtures are excluded. The container uses its locked Python/uv dependencies,
runs as non-root, and strips test/build dependencies. It does not contain the
Flask app or its configuration. The Cloud Run service scales to zero, with a
maximum of two instances, concurrency four, and 1 GiB for temporary upload spools.
It is publicly invokable at the network layer; application OAuth protects tools.
Its health path is `/health`. Use the canonical `status.url` for OAuth even if
another Cloud Run hostname also works.

### Disabling and clients

After the app is deployed with `AI_ENABLED: false` or
`EXTERNAL_AI_ENABLED: false`, its API, API-key issuance, OAuth metadata and
OAuth requests reject access, including previously issued credentials. The
normal deploy then disables an existing Cloud Run endpoint. Resources and
credentials are retained, so re-enabling can reuse them; use account-level
revocation when credentials must remain revoked. Saved reports and ordinary
workspace editing remain available within normal permissions.

Users add the MCP URL shown in the signed-in AI manual, then authorize with an
eligible Lagniappe account. The account's workspace permissions still apply;
its email need not match the agent account. Eligible active non-public users
may connect without an installation-specific actor list. No local
MCP package or upload helper is installed.

The AI Integration manual includes ChatGPT desktop/web plugin setup: enable
Developer mode in Settings → Security and login, open Plugins, add a connection
with the installation's saved `MCP_NAME` and full `MCP_RESOURCE`, and authorize
with an eligible Lagniappe account. Availability follows the ChatGPT account
and workspace policy. See OpenAI's
[connection instructions](https://developers.openai.com/plugins/deploy/connect-chatgpt).

For Codex, use this installation's saved `MCP_NAME` and `MCP_RESOURCE` with the
fixed public client. Replace the two uppercase placeholders with those values:

```bash
codex mcp add MCP_NAME --url MCP_RESOURCE --oauth-client-id lagniappe-codex
codex mcp login MCP_NAME
```

The AI Integration manual gives signed-in non-public users the setup command
using `MCP_NAME` and `MCP_RESOURCE` when external AI and MCP are configured, so
the copied command needs no edits. Public readers see placeholders
and must obtain the installation's MCP URL and an eligible account. The add
command can start sign-in automatically; use login if needed or to reconnect,
then restart existing Codex sessions. OAuth uses current workspace permissions
without scope negotiation; no `--scopes` option is needed.
The name is the local Codex registration key; the fixed OAuth client ID remains
`lagniappe-codex`. `./setup.sh ai` can change the saved name used for future
connections. Codex in the ChatGPT desktop app shares the CLI's local MCP
configuration; ChatGPT web uses its separately authorized plugin connection.

A `tool_timeout_sec` of 300 and `startup_timeout_sec` of 60 accommodate uploads
and startup. `required = true` makes missing initialization visible; it does not
force the model to choose MCP tools. Restart a client after changing its tool
catalog. See the [official MCP guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

The [implementation overview](EXTERNAL_AI_IMPLEMENTATION.md) records the
development history and remaining verification boundary.

## Scaling and runtime settings

`config/deployment.py` normalizes values shared by setup-generated YAML and the
Administrator deployment-settings form. Automatic scaling includes the
constants-owned warmup service; basic scaling removes only that managed entry.
The one-hour Gunicorn timeout monitors the worker heartbeat. Each request
thread relies on its I/O deadlines. Redis uses a five-second connect timeout
and ten-second socket timeout. The GenAI client defaults to 120 seconds per
request and SMTP uses 15 seconds. Deferred jobs also have an attempt deadline.

Gunicorn uses the `gthread` worker with four request threads per process.
B2 and F2 run two processes (8 concurrent slots). B4, F4 and B8 run four
(16 concurrent slots). Automatic scaling sets `max_concurrent_requests` to match
the configured Gunicorn slot count (8 on F2, 16 on F4) so App Engine admission
aligns with the instance's request threads. Threads can serve a page while
another request waits on I/O. Each process shares one runtime Redis pool of up
to eight connections.
The application pool limit is 16 connections per B2/F2 instance and 32 per
B4/F4/B8 instance. Budget for all running instances and other database clients.

Admin offers B2, B4 and B8 for basic scaling and F2 and F4 for automatic
scaling. Setup manages the worker configuration. Existing
B1/F1 settings resolve to B2/F2 when used, and the former B4_1G/F4_1G
settings resolve to B4/F4, which have the same CPU and less RAM.

`config/ai_settings.py` and `ai_models.py` similarly normalize live model
settings used by setup and Site Settings. Provider discovery is cached and
falls back to the curated catalog on failure.

## Outbound network boundary

The generated App Engine descriptor does not create a VPC connector, NAT,
egress firewall, or all-traffic routing. Application-level outbound URL policy
is therefore the default SSRF boundary for user-directed metadata and image
fetches. App Engine also intentionally exposes its metadata service to each
runtime instance, including service-account credential endpoints; see Google's
[Python runtime metadata contract](https://docs.cloud.google.com/appengine/docs/standard/python3/runtime#metadata_server).

Operators who need defense in depth can separately provision VPC connectivity,
route `all-traffic`, and apply DNS, routing, and firewall controls. That setup
is not generated or reconciled by Lagniappe and has separate capacity and cost
implications. In particular, Serverless VPC connectors can incur charges even
while disconnected. Review Google's
[Serverless VPC egress guidance](https://docs.cloud.google.com/appengine/docs/standard/connecting-vpc#manage_your_connector)
before opting in, and preserve runtime access required by Google credential
libraries.

## Configuration update

`./setup.sh update` keeps tracked source in place and:

1. verifies the saved gcloud credential can mint a fresh token;
2. rebuilds generated configuration, indexes, and manifest defaults;
3. validates required settings and the runtime dependency/upload surface;
4. reconciles runtime IAM and managed buckets;
5. restores app-saved deployment settings, AI settings, public-page discovery,
   and site images; and
6. optionally deploys.

Site-image restoration is best-effort. Setup ignores Datastore metadata fields,
restores each available object independently, and keeps existing local images
when an object is missing or malformed. A site-image warning does not abort an
otherwise valid update or upgrade.

The runtime deploy-surface preflight runs before provider reconciliation, so a
missing runtime requirement or excluded local import stops an update before it
changes remote resources.

Use it for maintained forks and local source changes.
Declining deployment after update or upgrade prints
`Deploy when ready: ./setup.sh update`. That managed deployment includes jobs and monitoring;
separate follow-up commands are only needed for a manual publish or a reported
reconciliation failure.

## Source upgrade

`./setup.sh upgrade [--branch BRANCH]` records tracked local changes in a
report, fetches the remote, replaces tracked files with `origin/main` or the
selected remote branch, reconciles setup dependencies, reloads installer
modules from the new source, and runs the same configuration/update flow.

The command resolves the exact remote commit, reads its package version and
verifies its matching frontend bundle before replacing source. An unreleased
branch can use its published frontend prerelease. It names that exact replacement target and requires confirmation.
Ignored installation configuration and untracked files remain. Maintained
forks should merge the desired release themselves and run `update`.

When the installation has no saved `EXTERNAL_AI_ENABLED` choice, source upgrade
runs the AI feature questions before offering deployment. Choosing external AI
provisions MCP as part of that deployment; no separate AI command is needed.
Saved choices are preserved on subsequent upgrades. Ordinary `update` does not
introduce these questions or implicitly opt a legacy installation into MCP.

When the target crosses a major-version boundary, the deployment prompt states
that setup does not run application migrations and lists the required
Maintenance workflow. Declining that default-no prompt leaves the deployed
application unchanged. A compatibility check at the deployment boundary gives
installations upgrading directly from a pre-1.0 orchestrator the same final
stop before App Engine deployment.

## Data migrations and jobs

Setup does not transform application data. After deploying a release with
pending migrations, use **Admin → Site Settings → Maintenance → Apply Updates**,
resolve any reported rows, then **Refresh Cache**. See
[DATA_MIGRATIONS.md](DATA_MIGRATIONS.md).

Setup-managed deployments reconcile deferred-job Scheduler infrastructure after
the route exists. For a manual deployment, run:

```bash
./setup.sh jobs
./setup.sh monitoring
```

The monitoring command reconciles the managed per-instance App Engine memory
warning. Installer-managed deployments run it automatically; a monitoring
failure is reported with this retry command but does not invalidate a
successful application deployment.

## Change checklist

- Keep one source version, build ID, service worker, and build metadata set.
- Validate runtime imports against `.gcloudignore` and `requirements.txt`.
- Preserve handler ordering and dynamic route allowlists.
- Do not rebuild inside hosted test creation.
- Keep setup update and source replacement as distinct commands.
- Document any command, generated-file, handler, or release workflow change.


## Report contract 10 cutover

For `next/2.2.1`, pause report/email intake and drain existing work before
`upgrade --branch next/2.2.1`. Deploy the application and MCP service from the
same candidate. Report format 2 makes older reports unavailable and deletable;
it does not delete or migrate their workspace records. No legacy execution or
Undo compatibility path remains. Resume intake after the coordinated upgrade,
then validate native/MCP planning, approval, cancellation, linked corrections,
and retry against isolated live fixtures. Inline document editing remains an
editor operation; AI/MCP document append is unchanged.
