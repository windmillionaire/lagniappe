# Lagniappe Site UI Review Framework

A repeatable, permission-aware, page-by-page UI audit and visual polish framework for Lagniappe. Every Jinja template partial and JS-created UI surface in the app is mapped to one of **17 page-type folders** (plus shared chrome) in [`manifest.json`](manifest.json) so nothing slips through the cracks.

Framework inputs, rubrics, prompts, templates, and reusable code-first checklists live in `testing/site_review/`. Per-cycle run outputs (`fixtures.json`, screenshots, issue/polish logs, and generated HTML viewers) default to the gitignored `reports/site-review/` directory.

## How It Works (4-Step Loop)

1. **Seed Review Users & Fixtures (once per cycle):**
   ```bash
   # Preview what will be created in the local dev environment (no writes)
   venv/bin/python testing/site_review/tools/seed_review_fixtures.py --dry-run

   # Create the 4 review users + all-field-types forms + multi-state tasks + pages/files/messages
   venv/bin/python testing/site_review/tools/seed_review_fixtures.py --apply

   # Optional: remove all [Review] entities when done
   venv/bin/python testing/site_review/tools/seed_review_fixtures.py --cleanup
   ```
   Running `--apply` writes `reports/site-review/fixtures.json` with resolved keys and local URLs for every fixture.

2. **Initialize a Fresh Review Cycle & Verify Manifest Coverage:**
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --init-folders --init-polish --check-coverage
   ```
   `--init-folders` copies the tracked code-first checklists from `checklists/<slug>_inspect.md` into `reports/site-review/pages/<slug>/` and initializes empty `<slug>_issues.md` logs. `--check-coverage` validates 100% template and UI TypeScript module coverage in `manifest.json`.

3. **Phase 1 & 2 — Refresh Checklists (if routes/UI changed) & Run Live Inspection:**
   - Use [`prompts/01_build_inspect_checklist.md`](prompts/01_build_inspect_checklist.md) to refresh a tracked `testing/site_review/checklists/<slug>_inspect.md` checklist when a page type's templates or widgets change.
   - Use [`prompts/02_run_page_review.md`](prompts/02_run_page_review.md) against `http://127.0.0.1:5050` (via `run.py dev`) to walk Desktop (`1280×800`) and Mobile (`390×844`) across personas (`GET /users/login?test_user=<email>`), saving screenshots to `reports/site-review/pages/<slug>/screenshots/` and logging findings in `reports/site-review/pages/<slug>/<slug>_issues.md`.

4. **Phase 3 — Build HTML Viewers & Triage:**
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --check-coverage
   ```
   Generates static viewers under `reports/site-review/` (open directly via `file://`, no server required):
   - `reports/site-review/index.html` — root dashboard across all 17 page types.
   - `reports/site-review/pages/<slug>/index.html` — side-by-side **Screenshot | Problem | Suggested Solution** triage viewer.

   Then feed approved issues into [`prompts/03_triage_and_fix.md`](prompts/03_triage_and_fix.md).

## Visual Polish Pass (`reports/site-review/polish/`)

A companion three-view design craft pass reuses [`manifest.json`](manifest.json), [`personas.json`](personas.json), and `reports/site-review/fixtures.json`:

1. Initialize polish folders (idempotent):
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --init-polish --track polish
   ```
2. Run [`prompts/04_run_polish_pass.md`](prompts/04_run_polish_pass.md) against [`POLISH_GUIDE.md`](POLISH_GUIDE.md) using **3 authenticated views** — **`viewer`** (read-only balance), **`editor`** (edit-without-create spot-check), and **`owner`** (full UI), plus **`public`** where applicable — saving notes into `reports/site-review/polish/<slug>/<slug>_polish.md` and screenshots into `reports/site-review/polish/<slug>/screenshots/`.
3. Rebuild the polish viewer track:
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --track polish
   ```

## Directory Layout

| Path | Tracked? | Purpose |
|---|---|---|
| `testing/site_review/manifest.json` | Yes | Master registry mapping every route, template, and TS UI module to a page type |
| `testing/site_review/personas.json` | Yes | 5 authenticated personas (+ `public`) and `?test_user=` login URLs |
| `testing/site_review/REVIEW_GUIDE.md` | Yes | Canonical UI consistency, icon, mobile, and a11y audit rubric |
| `testing/site_review/POLISH_GUIDE.md` | Yes | Three-view visual craft, spacing, token, and focus-ring rubric |
| `testing/site_review/checklists/` | Yes | Reusable code-verified `<slug>_inspect.md` checklists across all 17 page types |
| `testing/site_review/prompts/` | Yes | Reusable prompts for checklist refresh, audit, fix, and polish passes |
| `testing/site_review/templates/` | Yes | Canonical Markdown schemas for inspect, issues, and polish logs |
| `testing/site_review/tools/build_site.py` | Yes | Validates coverage and compiles Markdown logs into static HTML viewers |
| `testing/site_review/tools/seed_review_fixtures.py` | Yes | Idempotent seeder (`--dry-run` / `--apply` / `--cleanup`) for local dev |
| `reports/site-review/` | No | Per-cycle `fixtures.json`, `pages/`, `polish/`, screenshots, and HTML viewers |
