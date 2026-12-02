# Infrastructure Setup

Disposable development and experiments tasks can restore a configured installation from a private settings bundle. [Codex Cloud operator setup](INFRA_CLOUD_OPERATOR.md)

`installer/` is the interactive operator CLI for installation, repair, focused
provider configuration, and source/configuration updates. Platform launchers
create and invoke this checkout's `venv`; the installer process must run from
that interpreter.

Run setup from the checkout that manages the intended installation. Its
untracked settings select the cloud project, operator and application mode;
see [Current installation](INFRA_CONFIG.md#current-installation). Separate
installations keep separate local configuration even when they use the same
source branch.

```bash
./setup.sh
```

Use `setup.cmd` in Windows PowerShell. Direct POSIX invocation after the
environment exists is `venv/bin/python -m installer ...`.

## Commands

| Command | Purpose |
| --- | --- |
| no arguments | Install or recover a complete instance. |
| `--agent [--answers FILE] [--json]` | Non-interactive agent-assisted mode for initial install and every setup subcommand (accepted before or after the subcommand), using GCP Secret Manager, structured `needs_input`/`needs_action` JSON, and the localhost one-shot browser secret vault; see [INSTALL_WITH_AI.md](INSTALL_WITH_AI.md). |
| `--experiments` | Enable experiments mode during creation of a dedicated installation, with an admin agent, MCP execution and request measurements; see [INFRA_EXPERIMENTS.md](INFRA_EXPERIMENTS.md). |
| `auth` | Refresh the saved gcloud account and align human ADC. |
| `doctor` | Read-only local/provider audit. |
| `repair` | Explicit full reconciliation, followed by validation. |
| `development` | Add test buckets and the local Python/Node/Playwright toolchain. |
| `url` | Configure an App Engine custom domain and DNS. |
| `email` | Replace Gmail/Workspace or custom-domain authentication-email delivery. |
| `oauth` | Configure the Google Sign-In Web client. |
| `ai` | Configure AI and external-agent policy, observability and optional provider cache settings; offer deployment. |
| `mcp` | Confirm app deployment, then build/reconcile the selected MCP component and publish its app configuration. |
| `ai-email` | Configure Resend receiving and the AI email webhook. |
| `security` | Configure verified Redis TLS. |
| `secrets migrate` | Migrate an existing `local_yaml` installation's runtime secrets into GCP Secret Manager, strip them from disk, and offer deployment. |
| `jobs` | Reconcile deferred-job Cloud Scheduler infrastructure. |
| `handoff` | Transfer a delegated installation to the permanent Owner/deployer. |
| `update` | Regenerate configuration and restore app-saved settings without replacing source. |
| `upgrade [--branch BRANCH]` | Replace tracked source from the selected remote branch, collect missing AI choices, then update and offer deployment. |

Only one mode may be selected. Cancellation, validation failure, provider
failure, and incomplete required work return nonzero. Helpers raise typed
`SetupError` values; the CLI boundary maps them to exit codes.

## Authority boundaries

The installer separates inspection from mutation:

- `validate_installation()` and `verify_installation()` read local/provider
  state;
- `activate_installation()` selects the checkout's saved gcloud target;
- `initialize_installation()` owns first-time project/settings work;
- `prepare_existing_installation()` validates local setup for focused mutating
  commands after the CLI has activated the target and verified CLI access and
  ADC; it does not repeat that activation; and
- `repair_installation()` is the explicitly authorized reconciliation path.

`doctor` activates the saved target at the CLI boundary and remains read-only.
It does not acquire the mutation journal or call repair. `update` and `upgrade`
activate the target without requiring the current generated-file set to be
valid because rebuilding it is their purpose.

Setup holds `config/files/.lagniappe_setup.lock` and writes an owner-only,
secret-free operation journal. An interrupted operation reports its last
completed step and safe resume command. Concurrent setup operations stop before
provider mutation.

## Installation flow

The default flow is deliberately ordered:

1. verify Python, project virtualenv, pip, gcloud, exact installer pins, and
   `pip check`;
2. display the account marked active by gcloud CLI authentication and require
   default-no confirmation instead of silently trusting an ambient
   configuration; verify that account can mint a token, then choose the
   installation mode; delegated setup lists only active projects with a direct,
   unconditional Owner binding for the installer and derives the application
   name from the selection, while ordinary setup asks whether the project
   already exists, offers a visible-project picker when it does, and asks for a
   name/project ID only when creating a project; for an existing project,
   verify the CLI account's permissions before ADC, then collect the permanent
   Owner and Google sign-in intent and align ADC;
3. save a non-secret resume draft and show a default-no mutation summary;
4. create or verify the project, link billing, and enable required APIs;
5. create App Engine, the runtime service account/IAM, Storage buckets, Cloud
   Tasks queue, and Document AI processor;
6. configure domain/DNS and authentication email;
7. initialize Identity Platform and configure Google Sign-In (automatic for a
   delegated installation, optional otherwise);
8. configure Redis and optional TLS;
9. choose error reporting, whether AI is enabled, external AI/MCP and AI observability;
   show the default models once, with instructions to change them in Admin,
   and ask for the installation's MCP connection name when external AI is selected;
10. write generated settings, indexes, and PWA metadata;
11. optionally configure AI email when its prerequisites are present;
12. prepare optional MCP resources, deploy App Engine, then activate/update MCP; and
13. create the deferred-job Scheduler contract after a successful deployment.

Setup re-reads provider state after create/update calls and accepts success only
when the resulting resource matches the saved target. Ambiguous timeouts stop
with rerun guidance; rerunning discovers and reuses completed resources.

Backup, archive, and restore operate through provider APIs using the checkout's
validated ADC and target project. They do not run application data migrations;
those remain an explicit Owner action under **Admin → Site Settings →
Maintenance**. Installer commands must not cross into application migrations,
Flask, request authorization, or broad package export façades.

Source upgrade fetches and inspects the selected remote commit's canonical
`package.json` version before replacing tracked files. A major-version crossing
is carried to the deployment prompt. Before App Engine changes, setup explains
that the Owner must apply application updates and refresh cache after deployment
and requires a default-no confirmation. The deployed application remains
unchanged when that confirmation is declined.

## Focused architecture guides

| Guide | Read before changing |
| --- | --- |
| [INFRA_SETUP_CLI.md](INFRA_SETUP_CLI.md) | Setup presentation, prompts, colors, progress, and terminal layout. |
| [INFRA_SETUP_CLOUD.md](INFRA_SETUP_CLOUD.md) | Projects, billing, APIs, App Engine, IAM, buckets, Scheduler, domain/DNS. |
| [INFRA_SETUP_RECOVERY.md](INFRA_SETUP_RECOVERY.md) | Recovery snapshots, doctor/repair, delegated handoff. |
| [INFRA_DATA_LIFECYCLE.md](INFRA_DATA_LIFECYCLE.md) | Backup, archive, restore, safety clone, queue handling. |
| [INFRA_SETUP_DEVELOPMENT.md](INFRA_SETUP_DEVELOPMENT.md) | Launchers, supported platforms, dependencies, and developer setup. |
| [INFRA_DEPLOYMENT.md](INFRA_DEPLOYMENT.md) | Deploy, release preparation, update, and source upgrade. |
| [AUTHENTICATION.md](AUTHENTICATION.md) | Identity Platform, Google Sign-In, authentication email, and login trust boundary. |
| [AI_EMAIL.md](AI_EMAIL.md) | Resend receiving, webhook, durable report handoff, and feedback. |

## Module map

| Module/package | Responsibility |
| --- | --- |
| `installer/install.py` | Ordered installation orchestration. |
| `agent_mode.py`, `secret_vault.py`, `agent_subcommands/` | Non-interactive `--agent` install/subcommand orchestration, structured JSON handoffs, and the one-shot localhost browser secret vault. |
| `create_config.py` | Installation/recovery orchestration, settings persistence, regeneration, and configuration validation. |
| `config_builders.py` | Deterministic application, deployment, development/test, index, and manifest documents from explicit inputs. |
| `credentials.py` | Explicit ADC transaction, authentication, identity inspection, and quota-project alignment. |
| `setup_target.py` | Account/project selection, immutable `SetupTarget`, and read-only CLI authority checks. |
| `project_bootstrap.py` | Project/billing/API preflight and separately invoked, confirmed bootstrap mutations. |
| `commands.py` | Generic gcloud execution, prerequisite checks, and provider-error translation. |
| `gcloud/` | Required APIs, runtime service account, App Engine, buckets, Firestore protection, Tasks, Scheduler, and OCR. |
| `identity.py`, `admin.py`, `auth_email.py` | Identity Platform, Owner/OAuth and delegated application bootstrap, authentication email. |
| `domain/` | App Engine mapping and Cloudflare/manual DNS. |
| `ai.py`, `ai_email.py` | AI settings and AI email provider setup. |
| `redis.py`, `security.py` | Redis discovery, connection test, and TLS. |
| `development.py` | Additive developer toolchain and test buckets. |
| `upgrade.py` | Configuration update and source replacement workflow. |
| `deploy.py` | Installer deployment, post-deploy checks, and completion output. |
| `deployment.py` | Restore and normalize app-saved deployment settings. |
| `handoff.py` | Delegated identity and IAM transfer. |
| `data_lifecycle/` | Backup, archive, restore, and operator journals. |
| `verify.py`, `doctor.py` | Focused validation and broader read-only audit. |
| `package_install.py` | Bootstrap dependency transaction. |

Import generic gcloud helpers from `installer.commands` and deployment
orchestration from `installer.deploy`. `installer.utils` retains input validation
and dependency guards, plus a lazy deployment forwarding function for upgrade
processes started on older checkouts. New callers must use `installer.deploy`.
The deployment workflow keeps its configuration and provider imports lazy so
bootstrap command checks can run before setup dependencies are installed.

`create_config` retains the public `set_application_defaults()`,
`update_config()`, `verify_application_config(upgrade=False)`, and
`validate_project_id()` entrypoints. It passes the selected application name,
gcloud configuration, account, and project as an immutable `SetupTarget` to
credential and provider preparation. Helpers do not rediscover that target from
mutable settings. The preflight result remains explicit, and the orchestrator
controls when the credential-alignment callback runs during project preparation.

ADC helpers receive a transaction explicitly. The orchestrator commits it after
operator permission confirmation; cancellation or interruption before that
commit restores prior credentials or removes unconfirmed credentials. Later
installation failure does not undo a confirmed credential. The separate
`setup auth`/runner authentication workflow retains its own behavior.

## Generated configuration

Setup writes `lagniappe.yaml`, `index.yaml`, the PWA manifest, and the ignored
files under `config/files/`. Writes are atomic and generated-file completeness
is committed through `lagniappe_generation.json`. Only
`lagniappe_settings.yaml` and optional `redis_ca.pem` enter the App Engine
upload. See [INFRA_CONFIG.md](INFRA_CONFIG.md).

Builders return mappings without reading or mutating `SETTINGS`, prompting,
creating secrets, or writing files. The orchestrator generates missing secrets,
applies the results to the existing settings dictionaries in place, and saves
through the normal atomic writer. During update/upgrade, `update_config()`
reloads the builders and their shared manifest helper's deployment module so
an older running upgrade process uses the replaced checkout's implementations.

Ordinary setup and software upgrades install the production frontend using
Python and GitHub Releases. An upgrade checks the exact target commit's bundle
before replacing tracked source. Release tags and branches use the same ZIP
format. A cached, pinned ZIP also supports offline frontend installation.
See [Frontend build](INFRA_BUILD.md#release-boundary).

## Development installation

Developer onboarding is two-stage:

```bash
./setup.sh
./setup.sh development
```

The second command is additive and idempotent. It also provisions the
repository-pinned, digest-verified `uv` executable used only for the standalone
MCP package build/test environment; ordinary owner setup and deployment build
selected MCP images in Cloud Build without installing MCP dependencies locally. Unsupported host tuples fail closed with WSL guidance
for Windows. See [INFRA_SETUP_DEVELOPMENT.md](INFRA_SETUP_DEVELOPMENT.md).

## Operator output

Follow [INFRA_SETUP_CLI.md](INFRA_SETUP_CLI.md) for the presentation contract.
`runner/console.py` owns layout; `runner/presentation.py` owns semantic styles
and Rich progress. Both use `runner/terminal.py` for literal styling and lazy
Rich console construction. Bootstrap remains usable before Rich is
installed. The shared renderer preserves literal values and existing input
semantics, respects `NO_COLOR`, and uses static progress where animation is
unavailable. Windows validation targets PowerShell running `.\setup.cmd`.
