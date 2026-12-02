# Prompt 02 — Run Live Multi-Persona Page Review (`<slug>_issues.md`)

Use this prompt to execute the live browser review for **`<slug>`** using its code-verified checklist (`<slug>_inspect.md`).

---

## Task

Inspect the **`<slug>`** page type live across all 5 permission tiers (plus `public` if applicable) on **Desktop (`1280×800`)** and **Mobile (`390×844`)**, capture screenshots for every visual or layout finding, and write `reports/site-review/pages/<slug>/<slug>_issues.md`.

### Inputs to Read First
1. `reports/site-review/pages/<slug>/<slug>_inspect.md` (seeded from `testing/site_review/checklists/<slug>_inspect.md` via `--init-folders`) — your complete checklist.
2. `testing/site_review/personas.json` — persona emails and `?test_user=` login switch URLs.
3. `reports/site-review/fixtures.json` — exact local URLs for `<slug>` fixtures.
4. `testing/site_review/REVIEW_GUIDE.md` — grading rubric (Priority 1: Permission gating; Priority 2: Consistency, visual polish, mobile ergonomics, a11y).
5. `testing/site_review/templates/issues_template.md` — exact parseable output schema.

### Execution Protocol
1. Confirm the local dev server is reachable at `http://127.0.0.1:5050` (or the specified target URL).
2. Walk the permission tiers **in ascending order**:
   `viewer` → `editor` → `creator` → `admin` → `owner` *(+ `public` first if applicable)*.
   Switch accounts in one navigation via:
   `http://127.0.0.1:5050/users/login?test_user=<email>`
   (or `/users/logout` for `public`).
3. For each persona:
   - Check **Desktop (`1280×800`)** and **Mobile (`390×844`)**.
   - Exercise every interactive affordance listed in `<slug>_inspect.md` (tabs, dropdowns, modals, inline editors, filters, drawers, empty states).
   - **Non-destructive rule:** Open Delete confirmation modals to inspect their layout, copy, and initial safe focus (`Cancel`), then click `Cancel` — only confirm deletion on explicitly named `[Review] Disposable ...` fixtures.
   - Check the browser console for JS errors and failed network requests (`4xx`/`5xx`).
   - Check mobile horizontal overflow (`document.documentElement.scrollWidth <= window.innerWidth`).
4. **Screenshot Convention:**
   Save every screenshot into `reports/site-review/pages/<slug>/screenshots/` named:
   `<perm>_<viewport>_<nn>_<short-slug>.png`
   Examples:
   - `viewer_desktop_01_leaked-edit-button.png`
   - `editor_mobile_02_task-header-wrap.png`
   - `admin_desktop_01_empty-ingress-panel.png`
   Crop or frame the viewport so the issue is immediately legible; if helpful, open the offending dropdown/modal before capturing.

### Structured Output Schema (`<slug>_issues.md`)
Write `reports/site-review/pages/<slug>/<slug>_issues.md` with the 5 permission sections (`## 1. View Only (`viewer`)` ... `## 5. Owner (`owner`)`, plus `## 0. Public (`public`)` if applicable).

Under each section, either write `_No issues found._` or add one subsection per issue matching this exact format so `tools/build_site.py` parses it cleanly:

```markdown
### [<PREFIX>-<PERM>-<NN>] Concise descriptive title
- **Permission:** viewer | editor | creator | admin | owner | public
- **Viewport:** desktop | mobile | both
- **Category:** permission-leak | visual | consistency | interaction | a11y
- **Severity:** high | medium | low
- **Route:** /path/inspected
- **Screenshot:** screenshots/<perm>_<viewport>_<nn>_<short-slug>.png

#### Problem
Clear, concrete description of what is wrong, who sees it, and how to reproduce it (include exact selector, viewport width, or code reference if known).

#### Suggested Solution
Specific, actionable fix grounded in Lagniappe's existing patterns/styles (e.g., template condition, CSS class, `styles.disclosure`, or TS widget adjustment).
```

### Wrap-Up Steps
1. Check off completed items in `reports/site-review/pages/<slug>/<slug>_inspect.md` (leaving deployed-only items unchecked if run locally) and set header metadata `- **Status:** \`inspected\`` and `- **Last Inspected:** \`YYYY-MM-DD\`` in `reports/site-review/pages/<slug>/<slug>_issues.md`.
2. Run:
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --track audit
   ```
3. Reply with a brief summary of issue counts by permission tier and severity, plus the link to `reports/site-review/pages/<slug>/index.html`.
