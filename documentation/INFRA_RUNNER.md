# Infrastructure Local Runner

`run.py` and `runner/` provide repository-local orchestration for development,
tests, builds, deployment, hosted tests, versioning, and dependency upgrades.
They are excluded from App Engine uploads.

## Process and path boundary

`runner/context.py` resolves the repository root, project virtualenv, supported
platform commands, and exact external executables. Its `UV_CLI` is derived
only from the version in `mcp/uv-bootstrap.json` and resolves
to `venv/tools/uv/<version>/uv`; it never consults `PATH`. Paths do not depend
on the caller's current directory. `runner/process.py` runs argument-list
subprocesses and provides the shared error/exit boundary.

`runner/uv_bootstrap.py` is a standard-library-only install/check boundary for
that executable. Developer and CI provisioning explicitly run:

```bash
venv/bin/python -m runner.uv_bootstrap install --non-interactive
venv/bin/python -m runner.uv_bootstrap check
```

Adapter-dependent commands do not download or repair this tool implicitly. A
missing, byte-mismatched, or wrong-version managed copy stops with the exact
`./setup.sh development` repair command.

## Gcloud and ADC

`runner/gcloud.py` activates the complete gcloud configuration saved in
`lagniappe_dev.yaml`. It verifies configuration name, account, and project as a
unit and exports the selected project for child pytest/Flask processes.
After verification, it pins `CLOUDSDK_CORE_ACCOUNT` and `CLOUDSDK_CORE_PROJECT`
for child gcloud commands. Another checkout changing the same named gcloud
configuration cannot switch an in-flight deployment to a different operator.
These process-local pins do not change ADC; re-activation clears them before
verifying the next saved target.
Successful activation prints one grouped target summary and lists the credential
checks completed. Internal callers may suppress repeated success announcements;
configuration, token, and ADC verification still run normally.

An unconfigured checkout may run offline tooling. A partial saved target fails
before collection or app startup instead of using ambient gcloud state.

`runner/adc.py` verifies that ADC belongs to the saved human source and project,
or already represents the runtime account. Each checkout stores its own
owner-only ADC file at `config/files/application_default_credentials.json`
(ignored by Git and App Engine uploads), so multiple local checkouts can target
different Google accounts or projects without overwriting the global
`~/.config/gcloud/application_default_credentials.json`. When no external
`GOOGLE_APPLICATION_CREDENTIALS` override is set, `activate_repository_gcloud()`
pins `GOOGLE_APPLICATION_CREDENTIALS` to that file for child processes, and
`run.py auth` / `./setup.sh` write or refresh it inside an isolated temporary
`CLOUDSDK_CONFIG` working copy of the active `gcloud` CLI state. External
`GOOGLE_APPLICATION_CREDENTIALS` overrides (such as Cloud operator OIDC) always
take precedence and are never overwritten. Development and test commands do not
modify credentials. Use the explicit flow when alignment is needed:

```bash
venv/bin/python run.py auth
```

Application initialization turns verified human ADC into a short-lived runtime
credential. Installer commands keep using the human operator identity for
provider provisioning.

## Main command families

| Command | Owner |
| --- | --- |
| `run.py test ...` | `runner/pytest_routing.py`, `runner/testing.py`, and pytest configuration. |
| `run.py test-server ...` | Managed Flask server and test-data lifecycle. |
| `run.py browser-review ...` | Browser evidence and curated report tools. |
| `run.py style-contracts ...` | Style and icon checks, including test evidence. |
| `run.py template-contracts ...` | Jinja/selector contracts. |
| `run.py hosted-e2e ...` | Hosted App Engine/Cloud Run lifecycle. |
| `run.py release-check ...` | Frozen release-tree validation. |
| `run.py version ...` | Coordinated package/settings/release-note version. |
| `run.py icons` | Material Symbols registry subset refresh. |
| `run.py upgrade-dependencies` | Maintainer dependency upgrade. |
| deployment command | `runner/deploy.py`. |

## MCP service environment

`runner/mcp_environment.py` is the one-way bridge from repository tooling into
the MCP service environment. It verifies the manifest-selected managed `uv`, runs
the exact locked synchronization command

```bash
venv/tools/uv/<version>/uv sync --project mcp --locked --group test \
  --python <current-project-python> --no-managed-python --no-python-downloads --no-config
```

and invokes only `mcp/.venv/bin/python -I` for adapter code.
The bridge removes inherited `UV_*` configuration, pins the current project
interpreter explicitly, disables managed-Python downloads, and ignores ambient
uv configuration files. Local preparation checks that the environment shares
that interpreter's base prefix and that Python 3.14, the MCP SDK, pytest, `uv-build`, and
the editable adapter source resolve from that isolated environment. The hosted check instead
requires the adapter itself to be installed inside the prebuilt environment,
so copied images do not depend on an editable source path. Both container builds
first install the locked test group without the project, then install the copied
first-party source offline with build isolation disabled. That second layer can
therefore use only the exact `uv-build` backend installed from `uv.lock`.
The production MCP image then synchronizes without the test group, removing
pytest and the build backend. The hosted E2E image retains them to run tests.
Adapter pytest runs use
the shared `testing/pytest.ini` with `--noconftest`, disabled plugin
autodiscovery, and only the explicit AnyIO plugin, keeping Lagniappe application
imports and the root virtualenv out of the package suite. The sync also sets
uv's no-build policy for third-party source distributions while still allowing
the first-party editable project build. A stale lock, failed sync, unexpected
interpreter, missing binary dependency, or ambient dependency resolution is a
hard failure with development-setup repair guidance.

The default and `unit` test selections split MCP coverage into that locked
environment: the five `testing/tests_unit/test_033*.py` files cover the API
adapter, file boundary, HTTP server, ChatGPT attachments and terminal uploads.
They run exactly once there, while the root pytest process explicitly ignores
them. Focused paths or nodeids take the same bridge. The runner validates and
merges the isolated outcomes into the tracked test-result manifest and combines
the two pytest exit statuses without treating an empty companion selection as
a failure.

When both processes are selected with `--junitxml` (or `--junit-xml`), each
writes a fresh partition report. The runner atomically publishes their combined
test suites at the requested path; a missing or malformed partition is an
error, never a silently incomplete report. Single-process runs retain normal
pytest report behavior.

The package environment is an internal test/container dependency. The local
`mcp` and `mcp-artifact` commands, public wheel ledger and release checks have
been removed. Cloud Run deployment remains separate from this runner.

Testing commands and server concurrency rules are in [TESTING.md](TESTING.md).
Hosted infrastructure is in [TESTING_HOSTED_E2E.md](TESTING_HOSTED_E2E.md).

`run.py test` resolves targets with pytest's configured built-in and installed
plugin parser while suppressing conftest loading during this preflight parse.
The resulting immutable target selection drives alias expansion, strict-load
policy, frontend preparation, ADC requirements, and the final pytest command.
Project CLI options that must participate in routing are registered by the
lightweight `runner.pytest_routing` plugin rather than suite conftests.

## Development server

`runner/development.py` activates the saved gcloud target, verifies ADC, and
starts Flask with `FLASK_ENV=development`. It never opens an authentication
browser. Google clients run as the runtime service account. The command is
intentionally long-lived with no fixed timeout. The runner starts Flask and its
debug reloader in an owned process group, forwards SIGINT/SIGTERM, and cleans up
that group if the foreground runner exits exceptionally.

## Test server

E2E startup validates `build.json` against all declared frontend sources and
every recorded generated artifact, then consults
`reports/test-frontend-bundle.json`. It preserves a coherent current production
build; missing, partial, corrupt, or stale output is replaced with
`npm run dev`, including an old production build after source changes. It
performs this check before pytest imports application configuration so the test
and Flask processes share one `BUILD_ID`.

Local E2E and the managed server acquire `reports/test-session.json` plus the
shared Redis data lease before frontend, artifact, or test-data mutation. The
record includes nonce-bound process start identities; Flask publishes the same
nonce and PID from testing-only health. The managed keeper and server log live
under `reports/`. Teardown signals only a fully verified recorded process group
before cleaning test-prefixed provider/cache state. `test-server --status` is
read-only and `--recover` is the fail-closed stale-owner path.

## Development deployment

`run.py deploy` is the developer shortcut for the current generated
configuration. It validates the production frontend against its declared
sources and complete artifact inventory, preserving a current bundle and
running `npm run build` only when that validation reports stale or incomplete
output. Installation and configuration changes should still use
`setup.sh update`; installer deployment consumes a validated prebuilt bundle
and does not require Node.js or npm.

## Version and dependency commands

`run.py version set X.Y.Z` updates `package.json`, the lockfile's root version,
generated application settings, the matching release note, and the applicable
version in the error-reporting privacy notice. It does not change that notice's
effective date unless its substance changes.

Both `version set` and `version note` require the same stable `X.Y.Z` form as
`release-check`. Invalid values, including an invalid current version used by
`version note`, are rejected before writing settings or release files.

`run.py upgrade-dependencies` updates Node, npm, and the direct Python requirement
sets to their latest releases, including major versions. Python resolution
includes `build/font-requirements.txt` alongside installer, runtime, and
development requirements. Transitive Python packages update when required by
the selected direct upgrades. The separate locked MCP environment remains
managed by the MCP tooling.

The command enters through `runner.upgrade.upgrade_all`. Within
`runner/upgrade/`, `node.py` updates the runtime and its version declarations,
`npm.py` updates package ranges and the lockfile, and `python_packages.py`
resolves and pins Python requirements. All three use `commands.py` to run
subprocesses and `reporting.py` to record version changes and command output.

Development follows the latest stable releases. The Node upgrade records that
resolved version in `.nvmrc`, updates the minimum engine in `package.json` and
the lockfile, and resolves the matching official `node:<version>-bookworm-slim`
image digest for hosted E2E. The installer reads the same `.nvmrc` floor.
An unavailable or invalid image stops this declaration update before files
are changed. No Docker installation or image-layer download is required.
The declaration update stages all changed files and recovery copies beside
their destinations before publication, preserving existing file permissions.
A caught publication error or Ctrl+C restores the previous files and removes
any newly created pin. If restoration fails, the command reports the affected
paths and retains recovery copies for manual repair; resolve that partial state
before retrying. Cleanup failures leave the aligned files in place and report
the staging directories that need removal. This is exception recovery, not a
crash-atomic transaction across files. It does not undo the already-installed
Node runtime or other completed dependency updates.
At release freeze, `run.py release-check` validates the staged `.nvmrc`, both
npm engine declarations, and the hosted image's matching version and digest
pin. It checks recorded versions without making network requests or requiring
an older development compatibility range.

The command prints each step and streams subprocess output, including prompts,
while keeping a report. Quiet machine-readable lookups have closed stdin; npm
version discovery runs once with a 90-second limit. Other commands have a
15-minute limit and print a waiting message every 30 seconds. Timeout and
Ctrl+C stop the command's process tree and retain available output in the report.
The workflow stops on failure and writes a report on cancellation. Completed
updates remain available for review; requirement pins are rewritten only after
Python resolution and `pip check` succeed. npm audit reports issues without
silently running `npm audit fix`.

Use `--only node`, `--only npm`, or `--only python` to resume a particular
ecosystem. `./setup.sh upgrade` continues to own application source upgrades;
the former maintainer command name `run.py upgrade` is no longer accepted.

## Material Symbols

`run.py icons` is the explicit networked maintainer action for refreshing the
official Material Symbols subset from semantic IDs in `src/style/icons.yaml`.
Normal builds use the vendored WOFF2 and do not contact Google Fonts. Reusing an
existing semantic icon needs no refresh.

Refresh validates the complete canonical icon registry before any download,
including when called with `rebuild=False`. The font response must have the
WOFF2 signature; metadata records its SHA-256 digest. Both outputs are staged
before publication. If a file replacement fails, the previous files are
restored; an incomplete restoration reports retained recovery-file locations.
This recovery handles reported write failures, not an atomic two-file commit
across a process or machine crash.

After successful publication, a frontend rebuild failure returns failure and
reports that the refreshed font and metadata remain available for inspection.

## Adding runner behavior

- Keep runtime-safe validation in `config/` when the deployed application also
  needs it.
- Keep local orchestration in `runner/` and provider installation in
  `installer/`.
- Resolve paths through `runner/context.py`.
- Pass subprocess arguments as lists and keep failure messages actionable.
- Add setup/config/repository-health coverage under `testing/tests_tooling/`.
