# Lagniappe Visual Polish Guide & Design Craft Rubric

Whereas [REVIEW_GUIDE.md](REVIEW_GUIDE.md) catches permission leaks, broken interactions, and structural defects across all five tiers, **this Visual Polish Pass inspects three authenticated views (`viewer`, `editor` spot-check, and `owner`, plus `public` on public/docs pages)** on **Desktop (`1280×800`)** and **Mobile (`390×844`)** to elevate visual cohesion, spacing rhythm, alignment, and focus/keyboard ergonomics.

> Reuses the shared 17-page registry in [`manifest.json`](manifest.json), seeded accounts in [`personas.json`](personas.json), and fixture URLs in [`fixtures.json`](fixtures.json).

---

## 1. Three-View Coverage Model

| View | Persona (`personas.json`) | What You Are Polishing |
|---|---|---|
| **View Only (`viewer`)** | `[Review] Viewer` (`review-viewer@example.com`) | Read-only balance: when edit/create/delete controls are hidden, do headers, toolbars, tabs, inline metadata pills, empty states, and cards still look intentional, aligned, and free of awkward gaps or orphaned spacing? |
| **Edit — No Create (`editor`)** | `[Review] Editor` (`review-editor@example.com`) | Edit-without-create/delete balance *(spot-check)*: toolbars/headers with Edit controls enabled but `+ New`/Delete/Publish hidden, inline table editing without a Delete column, and `AI Ask` without `Create Plan`. |
| **Owner / Full UI (`owner`)** | `Existing Site Owner` | Full-control surfaces: edit mode vs. read mode alignment, drawers/modals/popovers, admin panels, builders, icon + action density, hover/focus states, inline forms, loading/saving feedback, and copy cohesion. |
| **Public (`public`)** | Anonymous *(only where `include_public: true`)* | Unauthenticated entry screens (`/public/`, `/public/<public_id>`, `/users/login`, `/users/agent-login`, `/privacy-policy`, `/offline`, `/404`): first-impression polish, card proportions, and clean visual continuity with the main app. |

---

## 2. Core Lagniappe Design Language (`src/style/main.css` & `src/style/styles.yaml`)

Flag visual deviations against Lagniappe's design system as concrete, fixable polish items:

### 1. Color & Semantic Kind Tokens
- Semantic **kind tokens** live in `src/style/main.css`:
  - `project` (green), `page` (blue), `form` (amber-brown), `category` (violet), `task` (warm orange), `user` (teal), `note` (warm yellow), `file` (cool slate-blue), `delete` (red), and `base` (neutral slate).
- Each kind uses four OKLCH luminance tiers: `bg`, `light`, `default`, and `dark`.
- **Look for:**
  - Jarring raw Tailwind/hex colors (`bg-gray-100`, `text-red-500`, `border-blue-400`) where a matching semantic token (`base-*`, `kind-*`, `delete-*`) should be used.
  - Mismatched kind accents (e.g., a Page screen showing a Task/User accent or neutral outline where neighboring components use `kind-*`).
  - Subtle contrast regressions: muted metadata text (`base-medium` vs `base-light`) or borders (`border-base-light/50`) becoming washed out or overly heavy against `bg-white` or `bg-kind-bg`.

### 2. Typography & Visual Hierarchy
- **Font families (`src/style/main.css`):** `Source Sans 3` (`--font-sans`) for workspace UI, `Bitter` (`--font-serif`) for rich document prose, `ui-monospace` (`--font-mono`) for CLI snippets, codes, and JSON payloads.
- **Look for:**
  - Weak or noisy hierarchy: card titles, section headers, subsection headings, form labels, and helper descriptions competing at identical weights/sizes.
  - Number alignment & formatting (`tabular-nums`, comma formatting like `1,234`, consistent metadata separators `·` / alignment).
  - Uncomfortable line lengths (`prose` wrapping edge-to-edge without constraint or excessively narrow columns), orphan wrapped words in tight chips, or clipped breadcrumbs.

### 3. Spacing, Alignment & Rhythm
- **Look for:**
  - **Vertical centering:** Inline icon + text inside buttons, badges, tab pills, alert banners, and list rows sitting 1–3px off baseline.
  - **Header/toolbar balance:** Left title vs. right action buttons (`controls.page_controls`, `+ New`, filters, close `×`) aligned across cards; no double top/bottom padding when banners/toolbars toggle.
  - **Consistent card/drawer padding:** `p-4 sm:p-6` vs. cramped `p-2` in sibling containers; uneven gutter spacing (`gap-2` vs. `gap-3` vs. `gap-4`) between adjacent sections.
  - **Table rhythm:** Cell padding parity across columns, action column right-alignment, sort caret spacing, clean wrapping when titles are long, and clean card layout below `sm:`.
  - **Mobile (`390×844`) breathing room:** Consistent outer margin parity, comfortable vertical rhythm between stacked controls, zero awkward cramped multi-column rows that should stack below `sm:`.

### 4. Focus States, Elevation & Interactive Craft
- **Test keyboard navigation (`Tab` / `Shift+Tab` / arrow keys / `Escape`) on every surface:**
  - Every interactive button, link, tab, input, checkbox, custom `SelectBox`/`FacetsBox` combobox, disclosure `<summary>`, and drawer/modal close button must display an unmistakable, **unclipped** focus ring (`focus-visible:outline-2`, `outline-offset-2` or visible inner ring — never cut off by an ancestor `overflow-hidden`).
  - **Hover / Active / Disabled states:** Consistent subtle background shift (`hover:bg-kind-bg` / `hover:bg-base-bg`), cursor (`cursor-pointer` on clickable rows/buttons, `cursor-not-allowed` + muted appearance on disabled controls), and smooth transitions without layout jump (e.g., spinner/label swaps changing button width abruptly).
  - **Popovers, Menus & Modals:** Clean border/shadow elevation (`ring` / `border-base-light/50` + `shadow`), anchored cleanly without overlapping the triggering label or getting clipped at `390×844` viewport edges.

### 5. States & Microcopy
- **Empty States:** Calm, helpful empty-state messaging with consistent centering, spacing, and muted typography — never blank dead space or raw placeholder styling.
- **Loading / Saving / Feedback:** Skeletons/spinners match container dimensions cleanly (minimal layout shift); inline success/error/copied banners use consistent tone, border weight, and dismiss affordances (`close`).
- **Copy Consistency:** Sentence-case labels (`"Save Changes"` vs `"Save changes"`, `"Sign in"` vs `"Sign In"` — flag glaring inconsistencies across sibling screens), concise helper copy, clear button verbs.

### 6. Calibration Patterns (Look Specifically For These)
Real-world multi-control widgets like an expanded `Schedule` panel inside `Create Personal Task` often pass structural/bug checks while still showing visual seams like these:
- **Asymmetric container padding:** First child or top row (`Due Date` + quick chips) jammed tightly against the panel's top border while left/right/bottom margins have generous breathing room.
- **Competing / double nested borders:** Thick `border-2` kind-colored triggers stacked directly above detached `1px` cool-gray containers inside an already-bordered card, or redundant hairline boxes inside boxes.
- **Sibling control width mismatches:** Full-width inputs stacked right above shrink-to-fit segmented bars or button groups that stop awkwardly short of the right edge when equal-column/full-width sizing would align cleanly.
- **Surface/tint harmony & inline micro-alignment:** Cool slate pill trays (`Today`/`Tomorrow`/`Next week` or segmented tabs) clashing visually inside warm kind-tinted containers, or vertical divider hairlines (`|`) / icon-text baselines drifting 1–3px off-center.

---

## 3. Categories & Impact Levels

- **Categories:**
  - `spacing-alignment` — Uneven padding/margins, off-baseline icon/text alignment, unbalanced headers/grids, cramped spacing.
  - `visual-hierarchy` — Typography weights/sizes, muted vs. primary contrast, noisy borders, weak separation between chrome and content.
  - `design-consistency` — Drift from Lagniappe OKLCH tokens, button/badge variants, disclosure styling, icon weight/choices, or sibling page patterns.
  - `focus-interaction` — Clipped/missing `:focus-visible` ring, inconsistent hover/disabled affordance, spinner width jump, awkward tab order, popover anchoring.
  - `states-copy` — Awkward empty/loading/saving states, read-only layout imbalance when controls are hidden, or inconsistent microcopy/casing.

- **Impact (`Severity` metadata field):**
  - `high` — Visually jarring misalignment, broken/invisible `:focus-visible` ring on primary workflow controls, ugly overlap/truncation, or stark design-system mismatch.
  - `medium` — Noticeable spacing inconsistency, off-center icon/badge alignment, awkward read-only header balance, or inconsistent empty/disabled state.
  - `low` — Subtle 2–4px rhythm tweak, minor casing/copy polish, or micro-elevation refinement.
