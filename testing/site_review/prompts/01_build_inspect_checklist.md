# Prompt 01 — Build Code-First Inspection Checklist (`<slug>_inspect.md`)

Use this prompt to generate or refresh `testing/site_review/checklists/<slug>_inspect.md` **strictly from code** before launching a browser.

---

## Task

You are building the exhaustive, code-verified UI inspection checklist for the **`<slug>`** page type in Lagniappe.

### Inputs to Read First
1. `testing/site_review/manifest.json` — read the `<slug>` entry (routes, templates, TypeScript modules, fixture keys, notes) and `shared_chrome`.
2. `testing/site_review/personas.json` — exact 5 authenticated personas (`viewer`, `editor`, `creator`, `admin`, `owner`, plus `public` if `<slug>` includes signed-out views).
3. `testing/site_review/REVIEW_GUIDE.md` — canonical visual, icon, mobile, and a11y standards.
4. `testing/site_review/templates/inspect_template.md` — required document structure.
5. `reports/site-review/fixtures.json` (if already generated) — resolved fixture URLs.

### Required Code Audit Steps
1. Read **every** Flask route module, **every** Jinja template (including included partials and delete modals), and **every** TypeScript view/widget/element listed under `<slug>` in `manifest.json`.
2. Trace **every conditional visibility branch** in Python, Jinja, and TypeScript:
   - `Resource.*.allowed(Action.*)` / `entity.allowed(Action.*)`
   - `current_user.is_admin`, `current_user.is_owner`, `current_user.is_public`, `is_own_page`
   - `AI.NONE` / `AI.ASK` / `AI.CREATE` / `ai_enabled`
   - `readonly`, `data-visible`, responsive breakpoints (`sm:`, `md:`, `lg:`, `hidden`), and JS-injected DOM controls (toolbars, drawers, popovers, inline edit cells, empty states, confirmation modals).
3. Check for any **newly added partials or TS modules** used by `<slug>` that are missing from `manifest.json` and update `manifest.json` if needed.

### Output Requirements
Write `testing/site_review/checklists/<slug>_inspect.md` following `testing/site_review/templates/inspect_template.md`:
- List exact routes, templates, TS modules, and fixture URLs in the header.
- Fill the **Deployed-Site-Only Checks** callout (anything needing deployed App Engine, GCS, OAuth, inbound email, or production caching) and **Subtle Edge Cases** callout (empty states, long-title wrapping, conditional modals, mobile-only bars, own-vs-other user pages, etc.).
- Populate all 5 permission sections (`1. View Only`, `2. Edit`, `3. Create`, `4. Admin`, `5. Owner`, plus `0. Public / Signed Out` when applicable):
  - **A. Permission & Visibility Gate:** Cite the exact control AND code condition (`template.html:L123` / `widget.ts:L45`) for what MUST appear and what MUST NOT appear at that tier.
  - **B. Interactive Affordances & States:** Every button, link, dropdown, form field, inline editor, filter, sort control, tab, modal, empty state, and error state — explicitly noting **Desktop (`1280×800`)** and **Mobile (`390×844`)** differences.
  - **C. Consistency, Visual Polish & A11y:** Page-specific checks grounded in `REVIEW_GUIDE.md`.
- Keep items concrete and checkable (`- [ ] ...`). Do not invent controls that don't exist in code; do not skip JS-generated DOM affordances.
- Finally, update `<slug>.status` in `manifest.json` to `"checklist_ready"` (if it was `"pending"`) and report a concise summary of total checklist items and any newly discovered edge cases.
