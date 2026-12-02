# Prompt 03 — Triage & Fix Approved Issues

Use this prompt after reviewing `reports/site-review/pages/<slug>/index.html` and deciding which issues to fix.

---

## Task

Fix the approved UI issues from **`reports/site-review/pages/<slug>/<slug>_issues.md`** (listed by ID below) in the Lagniappe repository, keeping changes clean, consistent with `testing/site_review/REVIEW_GUIDE.md`, and verified live in the browser.

### Approved Issue IDs
- *(Paste issue IDs here, e.g. `PAGE-VIEW-01`, `PAGE-EDIT-02`, or paste exported triage JSON from `index.html`)*

### Execution Rules
1. Read each approved issue in `reports/site-review/pages/<slug>/<slug>_issues.md` and inspect its screenshot(s).
2. Group related fixes cleanly (e.g., permission leaks vs. shared component/style polish) and apply fixes following `AGENTS.md`:
   - Never hand-edit generated bundles; edit source under `src/` and `lagniappe/web/templates/` and rebuild via `npm run build`.
   - Keep `styles.disclosure`, icon choices, mobile touch targets, and accessibility semantics consistent with `testing/site_review/REVIEW_GUIDE.md`.
3. Run the standard validation checks:
   - `npm run format`, `npm run build`, `npm run typecheck`, `npm run check`
   - `venv/bin/python run.py style-contracts --check --fail-on warning`
   - `venv/bin/python run.py template-contracts --changed --check`
   - `venv/bin/python -m ruff check .` and `venv/bin/python -m basedpyright --warnings`
   - `venv/bin/python run.py test js` and `venv/bin/python run.py test http`
4. Live-verify every fixed issue in the browser at the exact persona (`?test_user=...`) and viewport (`desktop` / `mobile`) where it was originally captured.
5. Mark fixed issues in `reports/site-review/pages/<slug>/<slug>_issues.md` by adding `- **Status:** fixed` (or updating existing `Status`), and re-run `venv/bin/python testing/site_review/tools/build_site.py`.
