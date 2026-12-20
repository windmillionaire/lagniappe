# Agent Instructions

These instructions apply to the whole repository unless a more specific
`AGENTS.md` exists in a subdirectory.

## Current Installation

- Each checkout manages the installation selected by its own untracked settings.
  Read `documentation/INFRA_CONFIG.md` for the configuration sources before
  working with cloud resources, a deployed app, or an MCP connection.
- Resolve the project, account, app origin, MCP endpoint, and enabled modes from
  this checkout's `config/files/lagniappe_settings.yaml` and
  `config/files/lagniappe_dev.yaml`. Inspect only the fields needed for the task;
  these files contain secrets.
- Use the installer and runner to validate the saved target. Do not infer it
  from the directory name, Git branch, public project website, historical test
  evidence, another checkout, or the ambient gcloud/browser/MCP session.
- Experiments is an optional installation mode. Check the current settings
  before using its workflows; repository membership does not enable the mode
  or authorize app writes, experiments, or deployment.
- Keep tracked source, documentation, and examples reusable across installations.
  Store installation-specific URLs, record IDs, notebook locations, and operator
  instructions in that installation's app or ignored local files. Resolve any
  notebook through the current installation and the user's task authorization.
- Keep generated installation settings and deployment descriptors out of Git.
  Project branding and filenames such as `Lagniappe` and `lagniappe_settings.yaml`
  are shared across installations. Setup and deployment regenerate the tracked
  PWA manifest using the current installation's `APP_NAME`.

## Python

- Use the project virtualenv for all Python commands.
- Prefer `venv/bin/python ...`.
- Prefer `venv/bin/python -m pytest ...`.
- Do not use bare `python` or `pytest` unless the user explicitly asks for it.

## Testing

- Prefer the repo runner for common test commands:
  - `venv/bin/python run.py test`
  - `venv/bin/python run.py test unit`
  - `venv/bin/python run.py test http`
  - `venv/bin/python run.py test e2e`
  - `venv/bin/python run.py test js`
  - `venv/bin/python run.py test tooling`
  - `venv/bin/python run.py test setup`
  - `venv/bin/python run.py style-contracts --check`
  - `venv/bin/python run.py ui-contracts --check`
  - `venv/bin/python run.py mutation-contracts --check`
  - `venv/bin/python run.py template-contracts`
- Run test commands directly, without shell redirection, pipes, or wrapper
  shells. Read ongoing output through the tool session; use runner-generated
  artifacts when saved output is needed.
- The repo runner expects the user's gcloud and Application Default
  Credentials context to be aligned before cloud-aware tests run. If the
  runner reports an authentication or project mismatch, ask the user for
  permission before running `venv/bin/python run.py auth`; do not run that
  interactive, credential-changing command on standing authority or bypass the
  repo runner with a different test command.
- Use the shared pytest config at `testing/pytest.ini`.
- E2E targets automatically enable strict unloaded-relation checks. For other
  suites, use the repo runner flag: `venv/bin/python run.py test --strict
  <target>`. Do not rely on shell env prefixes for this.
- `run.py test` only expands the suite aliases above. For focused checks, pass
  real pytest paths or nodeids such as
  `venv/bin/python run.py test testing/tests_e2e/.../test_file.py::test_name`;
  do not use legacy numeric/domain shorthand like `003b`, `003b::test_name`,
  or `home`.
- Do not combine a suite alias with an explicit path or nodeid in one command;
  the runner rejects that selection as ambiguous. Use the path/nodeid alone for
  focused checks.
- Keep long or risky test runs cancellable: prefer focused real nodeids or one
  file at a time for early feedback, then expand when the affected scope makes
  a broader run useful. Broad runs are allowed, and a task may also hand off
  affected tests for the release-wide validation run instead of rerunning
  everything locally; clearly state what was and was not validated.
- Do not run E2E pytest, `test-server`, or `browser-review` sessions in
  parallel against the managed testing server. The first session to finish will
  run teardown and clear shared test data/server state out from under the
  others.
- Before adding or materially reshaping tests, check
  `documentation/TESTING_WRITING_TESTS.md`.
- For tests that assert rendered markup or styles, check
  `documentation/TESTING_TEMPLATE_CONTRACTS.md` and
  `documentation/INFRA_BUILD_STYLE_REVIEW.md`.
- Keep the `testing/` root clean. Miscellaneous test utilities belong in
  `testing/utility/`; tooling and repository-health tests belong in
  `testing/tests_tooling/`.
- Test placement:
  - backend unit tests belong in `testing/tests_unit/`;
  - offline Flask `test_client()` route/auth/header/API contract tests belong in
    `testing/tests_http/`;
  - browser/server workflow tests belong in `testing/tests_e2e/`;
  - Node-backed JavaScript behavior that does not require a live browser belongs
    in `testing/tests_js/`;
  - setup, config smoke, repository-health, and reporter tests belong in
    `testing/tests_tooling/`.
- Only `testing/tests_http/` (offline `test_client()`) and `testing/tests_e2e/`
  may import `lagniappe.web`. Tooling tests also must not import
  `lagniappe.core` or execute Node; use the unit and JavaScript suites instead.

## Project Map

- `lagniappe/core/` contains backend entities, properties, definitions, and
  service logic.
- `lagniappe/web/` contains Flask routes, templates, and web integration code.
- `src/script/` contains strict TypeScript frontend modules.
- `installer/` contains interactive install, recovery, repair, and update
  workflows.
- `runner/` contains repository-local orchestration shared by `run.py` and the
  installer; it is excluded from App Engine uploads.
- `config/` contains runtime-safe settings, validation, and configuration
  contracts used by the deployed application.
- `documentation/` contains project docs for humans and agents.
- `reports/` contains generated Markdown reports and other durable local report
  artifacts, including Rollup visualizers and E2E failure/report output.
- `testing/` contains pytest suites plus reusable test helpers.

## Documentation Routing

- Use `documentation/OVERVIEW.md` for the full documentation index and
  quick-reference table.
- Use `documentation/BACKEND_ENTITIES.md` before changing entities,
  properties, mixins, indexes, or task scheduling.
- Use `documentation/FRONTEND_VIEWS.md`,
  `documentation/FRONTEND_ELEMENTS.md`, and
  `documentation/FRONTEND_UI_LANGUAGE.md` (plus the `lagniappe-ui` skill) before
  changing templates, views, widgets, or UI controls: reuse Lagniappe's Jinja
  macros (`common.html`, `badge.html`, `controls.html`, `menus.html`), TS
  primitives (`elements/primitives.ts`, `elements/buttons.ts`,
  `elements/combobox/index.ts`), and semantic styles—never ship raw browser
  `<details>`/`<select>`, `rounded-full` text pills, or raw Tailwind palette
  colors.
- Use `documentation/SYNC_ARCHITECTURE.md` before changing sync routes,
  `SyncManager`, offline replay, or collaborative document/form state.
- Use `documentation/INFRA_SETUP.md` and `documentation/INFRA_CONFIG.md` before
  changing setup, deployment, runtime configuration, or runner behavior.
- Treat deferred decision notes as evidence-gated, not as current feature
  specifications. Re-check evidence and feasibility before promoting an item
  to implementation work.

## Source And Docs

- Require Python 3.15 for setup, development and deployment. Type public APIs,
  shared interfaces and external data at their boundaries. Use local inference
  for implementation details. Explain rule-specific suppressions at the site.
- Run `venv/bin/python -m ty check` for the application.
  After preparing the locked MCP environment, run the same command with
  `--project mcp` for the adapter.
- Author frontend modules under `src/script/` as strict, erasable `.ts`
  (explicit relative file extensions on runtime imports, `import type` for
  type-only imports; only `src/script/generated/*.mjs` remain generated JS).
- Run `venv/bin/python -m ruff check .`, `npm run typecheck`, and
  `npm run check`.
- Check the contracts affected by your changes:
  - `venv/bin/python run.py template-contracts --changed --check` for Jinja and DOM selectors.
  - `venv/bin/python run.py style-contracts --check` for styles, icons, and contract links.
  - `venv/bin/python run.py ui-contracts --changed --check` for UI primitives, macros, badges, disclosures, selects, and semantic colors.
  - `venv/bin/python run.py mutation-contracts --check` for entity mutations.

- Update `documentation/` when changing architecture, commands, invariants,
  ownership boundaries, setup behavior, or workflows another developer/agent
  needs to know.
- Keep documentation guides focused (~150–350 lines) and architectural:
  document boundaries, ownership, invariants, failure modes, and change
  checklists; let tests own UI copy, icon placement, CSS spacing, and one-off
  bug regressions.
- Describe what is true today in live reference guides rather than appending
  migration or retired-feature notes (keep history in `documentation/releases/`
  or dedicated history docs). Split guides that grow past ~450 lines, remove
  guides for retired workflows, and keep `documentation/OVERVIEW.md` in sync.
- Prefer updating an existing focused doc over creating a new one unless the
  topic clearly needs its own page.

## Repository Habits

- Use `rg` or `rg --files` for search when available.
- It is okay to run `npm run dev` to rebuild generated frontend assets after
  source changes.
- Do not hand-edit generated static files as source. Change the corresponding
  source files and run the normal build or test workflow when relevant. Git
  ignores the generated web bundle. Commit updated JS/Python style bindings
  when their definitions change. At release freeze, pin the published archive
  with `venv/bin/python -m runner.frontend_bundle pin`.
- When the user asks to write a version message, write a concise release-note
  style summary of what changed. Prefer short entries like "Fixed category
  ownership sync" or "Added build IDs to asset cache busting"; do not write a
  long commit message, implementation narrative, or exhaustive file list unless
  the user asks for that detail.
- Keep edits narrowly scoped to the user request.
- Do not revert unrelated local changes.
