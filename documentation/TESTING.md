# Testing

For native Node cases, shared fixtures, and troubleshooting, see
[TESTING_JAVASCRIPT.md](TESTING_JAVASCRIPT.md).

This is the command and suite entry point. Read
[TESTING_WRITING_TESTS.md](TESTING_WRITING_TESTS.md) before adding or reshaping
tests, [TESTING_SERVER.md](TESTING_SERVER.md) before starting a managed
Flask/browser session, and [INFRA_EXPERIMENTS.md](INFRA_EXPERIMENTS.md) when
running live agent-driven experiments or fixture trials on an experiments
installation.

## Suites

| Suite | Location | Use it for |
| --- | --- | --- |
| Unit | `testing/tests_unit/` | Deterministic backend entities, properties, permissions, validation, and services. |
| HTTP | `testing/tests_http/` | Offline Flask `test_client()` route, CSRF, header/CSP, OIDC, API envelope, and negative auth/403 contracts (no browser, no cloud services). |
| JavaScript | `testing/tests_js/` | Frontend modules in Node with jsdom and simulated persistence; no live browser/server. |
| E2E | `testing/tests_e2e/` | Browser/server workflows, happy paths, DOM, routing, storage lifecycle, rendering, and multi-user behavior. |
| Tooling | `testing/tests_tooling/` | Setup/config smoke, runner, reporters, and repository health. |

Tooling tests must not import `lagniappe.core` or `lagniappe.web` and must not
execute Node. Unit and JavaScript suites must not import `lagniappe.web`. Only
HTTP (`test_client()`, offline) and E2E may import `lagniappe.web`, and HTTP
tests must not import Playwright or browser-harness modules.

## Dependencies

After completing ordinary installation, install the local toolchain with:

```bash
./setup.sh development
```

It verifies the installation, creates test-prefixed Storage buckets, installs
`requirements-dev.txt`, runs `npm ci`, installs Playwright Chromium, and builds
the development frontend. See
[INFRA_SETUP_DEVELOPMENT.md](INFRA_SETUP_DEVELOPMENT.md).

## Commands

Use the repository virtualenv and runner:

```bash
venv/bin/python run.py test
venv/bin/python run.py test unit
venv/bin/python run.py test http
venv/bin/python run.py test js
venv/bin/python run.py test tooling
venv/bin/python run.py test setup
venv/bin/python run.py test e2e
venv/bin/python run.py test --parallel  # Complete E2E with three coordinated workers

venv/bin/python run.py test testing/tests_unit/test_file.py
venv/bin/python run.py test testing/tests_e2e/003_forms/test_003b_form_builder.py::test_preview_panel
venv/bin/python run.py test -k "category"
venv/bin/python run.py test -v --tb=long
```

Normal hosted runs and CI use six coordinated browser workers on one B4
candidate; their unit/JavaScript/tooling coverage remains sequential and is
merged with E2E evidence. Local `test e2e` and focused paths stay sequential.
Coordinated protocol and smoke stories resolve their selectors against pytest's
collected Chromium test IDs; missing or ambiguous parameter selections fail.
The browser failure collector retains expected transition cancellations as
diagnostics, including Chromium's exact opt-in-disabled abort; other transition
errors still fail. Static-retry checks count document navigations so module
preload requests cannot hide an extra reload.
Use `test --parallel --workers=6` to override the local parallel default of
three workers. See [hosted testing](TESTING_HOSTED_E2E.md#coordinated-e2e-workers).

Suite aliases expand only the documented suite names. Focused runs use real
pytest paths or nodeids. Multiple aliases may be combined, but an alias and an
explicit path/nodeid in the same command is rejected as ambiguous. Use only the
path when narrowing an alias to one file or test.

The runner asks pytest's configured built-in and installed-plugin parser which
arguments are collection targets, so valued options such as `--color yes`,
`--durations 10`, and `--browser chromium` cannot be mistaken for paths. Short,
long, repeated, and `--name=value` forms follow pytest's normal parsing rules.
An option-only command such as `test -k category` has no explicit target and
therefore uses configured full-suite discovery, including E2E preflight.

One `--` is accepted as the runner-to-pytest separator and is removed before
pytest parsing. Use two (`-- --`) when pytest itself must receive an option
terminator for a dash-prefixed path. Collection targets must be supplied
directly: `--pyargs`, pytest argument files, and targets injected through
`PYTEST_ADDOPTS` or config are rejected because they cannot form a reviewable
runner selection.

E2E targets enable strict unloaded-relation checks automatically. For another
suite:

```bash
venv/bin/python run.py test --strict unit --tb=short
```

The runner activates the checkout's complete saved gcloud target and verifies
ADC before cloud-aware runs (`e2e`, unfiltered full-suite runs, and
`setup_provider` / `provider`). Offline suites (`unit`, `js`, `tooling`, and
ordinary `setup`) skip `gcloud` preflight so they run without cloud CLI access
or writable gcloud config. Use `venv/bin/python run.py auth` when alignment is
needed.

Start with one nodeid or file. Expand after focused probes pass. Local E2E and
`test-server` share one durable checkout session plus a cross-machine data
lease, and conflicting starts fail before mutation. A local browser review may
attach only to a ready managed server. Hosted E2E participates in the shared
data lease but does not create checkout-local process state. Put several E2E
nodeids into one pytest invocation.

## Provider contracts

`testing/pytest.ini` excludes provider-changing markers from ordinary runs.
Run read-only drift checks explicitly:

```bash
venv/bin/python run.py test setup -m setup_drift
```

The live runtime contract audits exact IAM and then exercises the configured
runtime credential against Datastore, the runtime Storage buckets, Cloud Tasks,
Scheduler OIDC, Document AI, Vertex AI, Places, and Identity Platform:

```bash
venv/bin/python run.py test setup -m setup_provider
```

It makes billable provider calls, creates test-prefixed state, and must run
alone. Use `-m provider` to run both opt-in groups in one sequential session.
An ordinary `test setup` remains offline.

Setup targets come from one declarative inventory split into ordinary,
`setup_drift`, and `setup_provider` groups. Repository-health coverage requires
every `testing/tests_tooling/test_*_setup_*.py` module to appear exactly once,
so adding a setup module cannot silently omit it from the alias.

## Markers

| Marker | Meaning |
| --- | --- |
| `unit`, `http`, `js`, `e2e`, `tooling` | Suite ownership. |
| `ai` | Live-LLM behavior (opt-in via `-m ai`; excluded from default runs so routine E2E stays deterministic and fast; uses a longer operation budget and result report). |
| `setup_drift` | Read-only provider/config audit. |
| `setup_provider` | Sequential live-provider runtime contract. |
| `unfinished` | Explicit backlog stub, excluded by default. |

An `ai` E2E test receives `request.node.ai_results`. Record prompts, safe
responses, entity snapshots, and generated output there so real provider calls
leave a reviewable artifact.

## Test layout

| Directory | Contents |
| --- | --- |
| `testing/definitions/` | Durable scenario data and expected values. |
| `testing/resources/` | Page/domain resources, navigation, and focused selectors. |
| `testing/elements/` | Reusable UI operations for stable components. |
| `testing/utility/` | Harness protocols, reporters, fakes, and support code. |
| `testing/files/` | Schemas, CSVs, and other test assets. |

Keep the `testing/` root clean. Place test files by suite, not by the location
of a helper they happen to import.

## Static typing, linting, and cross-boundary contracts

The application and installer target Python 3.14. The root type check covers
config, the application, runner, installer and entry points. The adapter shares
the standard-mode policy and resolves dependencies against its locked `mcp/.venv`.

```bash
venv/bin/python -m basedpyright --warnings
venv/bin/python -m runner.uv_bootstrap install --non-interactive
venv/bin/python -c 'from runner.mcp_environment import prepare_environment; prepare_environment()'
venv/bin/python -m basedpyright --warnings --project mcp/pyrightconfig.json
venv/bin/python -m ruff check .
npm run check
venv/bin/python run.py template-contracts --check
venv/bin/python run.py style-contracts --check
venv/bin/python run.py mutation-contracts --check
```

Declare the inputs and results of public and shared functions. Describe stored
records, request bodies, service results and dynamic properties at the boundary
where callers rely on their shape. Ruff enforces its selected bug-risk,
modernization and simplification rules across the repository. Each local
exception should explain the supported behavior it preserves.

Template checks resolve tagged tests to Jinja macros and inspect selectors used
by JavaScript. Style checks match styles and icons to their consumers and
recorded test evidence. Mutation checks verify declared entity relationships
and save requirements. In a checkout without an installation, CI loads the
real entity registry with `FLASK_ENV=testing` and
`LAGNIAPPE_CONFIG_ROOT="$PWD/testing/fixtures/offline-runtime"`.
For a behavioral change, find the entry point and its
callers and run tests that exercise the changed behavior. See
[writing tests](TESTING_WRITING_TESTS.md),
[template contracts](TESTING_TEMPLATE_CONTRACTS.md) and
[style review](INFRA_BUILD_STYLE_REVIEW.md).

## Artifacts and evidence

Generated artifacts live under `reports/`:

- browser screenshots/HTML: `reports/test_failures/`;
- rich test reports: `reports/test_reports/`;
- curated UI reviews: `reports/browser_reviews/`;
- managed/local E2E ownership: `reports/test-session.json` and
  `reports/test-session.lock`;
- managed server log: `reports/test-server.log`;
- hosted bundles: `reports/hosted-e2e/`; and
- template and style reports at their respective report paths.

`testing/evidence/latest.json` is tracked release/contract evidence, not a local
run log. Ordinary local `run.py test` runs leave `testing/evidence/latest.json`
untouched so focused development does not create diff noise or multi-agent merge
conflicts. Pass `--write-test-evidence` (or set `LAGNIAPPE_WRITE_TEST_EVIDENCE=1`)
to update it locally; hosted release validation (`LAGNIAPPE_HOSTED_E2E=true`)
writes it automatically, and `--no-test-evidence` force-skips writing in any mode.
When written, it keeps one result per exact nodeid and only the newest session
invocation metadata. Semantic fingerprints ignore comments, documentation,
generated evidence, GitHub workflow files, and the random build ID while retaining
behavior-bearing source/template dependencies. Review failed tracebacks before
commit because diagnostics must not contain credentials or private data.

Hosted release testing imports evidence from the exact committed production
candidate. See [TESTING_HOSTED_E2E.md](TESTING_HOSTED_E2E.md).
