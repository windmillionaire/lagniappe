# Prompt 04 — Run Three-View Visual Polish Pass (`<slug>_polish.md`)

Use this prompt to run a focused visual craft, spacing, alignment, design-consistency, and focus/keyboard polish review for **`<slug>`** (`polish/<slug>/<slug>_polish.md`).

Unlike the full 5-tier functional/permission audit (`02_run_page_review.md`), you inspect **3 views** — **`viewer`** (read-only balance), **`editor`** (edit-without-create/delete spot-check), and **`owner`** (full UI), plus **`public`** where `include_public: true` — across **Desktop (`1280×800`)** and **Mobile (`390×844`)**.

---

## Inputs to Read First
1. `testing/site_review/POLISH_GUIDE.md` — canonical visual design tokens, spacing/alignment standards, focus-ring expectations, and polish categories.
2. `testing/site_review/personas.json` — `viewer` (`review-viewer@example.com`), `editor` (`review-editor@example.com`), `owner` (`Email` from `reports/site-review/fixtures.json`), and `?test_user=` login URLs.
3. `reports/site-review/fixtures.json` — exact local URLs for `<slug>` fixtures.
4. `testing/site_review/templates/polish_template.md` — exact parseable output schema.

---

## Execution Protocol
1. Confirm the local dev server is running at `http://127.0.0.1:5050` (and check `/users/login?test_user=...` switches cleanly).
2. Walk **`viewer` → `editor` *(spot-check)* → `owner`** *(plus `public` first on `public-auth` / `docs-help` via `/users/logout` or signed-out deployed checks)*.
   - For **`editor`**: focus specifically on surfaces where edit-without-create/delete changes headers, action bars, tables, or AI forms (e.g. Edit enabled without `+ New` / Delete / Publish, inline table edit without Delete column, `AI Ask` without `Create Plan`). On screens where `editor` doesn't differ visually from `viewer`/`owner` (e.g. `admin` 403 or static help pages), simply record `_No editor-specific polish deltas beyond viewer/owner._`.
3. For each view at **Desktop (`1280×800`)** and **Mobile (`390×844`)**:
   - **Resting layout inspection:** Check visual hierarchy, kind-token colors (`bg`/`light`/`default`/`dark`), card/section padding rhythm, icon-to-text vertical centering, header alignment when controls are absent (`viewer`/`editor`), and mobile stacking.
   - **Keyboard & focus inspection (`Tab` / `Shift+Tab`):** Step through interactive controls (header links, comboboxes, tabs, primary/secondary buttons, `<details>` summaries, checkboxes, modals/drawers) and confirm `:focus-visible` outlines are clear and **unclipped** by ancestor containers (`overflow-hidden`).
   - **Interactive state inspection:** Open expandable panels, drawers, forms, dropdowns, popovers, inline edit fields, and dialogs (such as `Schedule` inside task forms, inline editors, filter bars, and modals — without making permanent destructive edits; click `Cancel` after inspecting modals) to evaluate elevation, anchoring, border stacking, transition smoothness, disabled/loading states, and empty states.
   - **Visual screenshot inspection:** For every open form, drawer, popover, or complex composite widget, **visually inspect the rendered viewport/captured screenshot** (not just DOM bounding boxes) against the Calibration Patterns in `POLISH_GUIDE.md` Section 2.6 (asymmetric inner padding, competing/double nested borders, sibling control width alignment, and surface/tint harmony).
4. **Screenshot Convention:**
   Save every screenshot into `reports/site-review/polish/<slug>/screenshots/` named:
   `<perm>_<viewport>_<nn>_<short-slug>.png`
   For focus-ring or hover/open-overlay observations, capture the screenshot *while* that focus ring or open overlay is visible.

---

## Structured Output Schema (`reports/site-review/polish/<slug>/<slug>_polish.md`)
Set header metadata `- **Status:** \`inspected\`` and `- **Last Inspected:** \`YYYY-MM-DD\``, then fill `## 1. View Only (viewer)`, `## 2. Edit — No Create (editor)`, and `## 3. Owner / Full UI (owner)` (plus `## 0. Public / Signed Out (public)` if present). Either keep `_No polish issues noted._` / `_No editor-specific polish deltas beyond viewer/owner._` or log items matching this exact schema:

```markdown
### [<PREFIX>-P-<PERM>-<NN>] Concise descriptive title
- **Permission:** viewer | editor | owner | public
- **Viewport:** desktop | mobile | both
- **Category:** spacing-alignment | visual-hierarchy | design-consistency | focus-interaction | states-copy
- **Severity:** high | medium | low
- **Route:** /path/inspected
- **Screenshot:** screenshots/<perm>_<viewport>_<nn>_<short-slug>.png
- **Status:** open

#### Observation
Concrete visual/UX note explaining what looks uneven, cramped, off-baseline, inconsistent with sibling surfaces/OKLCH tokens, or clipped on focus — include selector, viewport, and state details.

#### Suggested Polish
Specific, tasteful CSS/template/widget refinement grounded in Lagniappe's `styles.yaml` and `main.css` tokens.
```

---

## Wrap-Up Steps
1. Re-run:
   ```bash
   venv/bin/python testing/site_review/tools/build_site.py --track polish
   ```
2. Reply with polish item counts by view (`viewer` / `editor` / `owner` / `public`), category, and impact level, plus the link to `reports/site-review/polish/<slug>/index.html`.
