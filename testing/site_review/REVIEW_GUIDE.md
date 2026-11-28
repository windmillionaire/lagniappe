# Lagniappe UI Review Guide & Consistency Rubric

Every inspection pass checks two things **in strict priority order**:

1. **Permission & Visibility Gating First:** Only the controls, tabs, fields, menus, and actions allowed at the current persona's permission tier appear. Lower tiers must never see leaked edit inputs, orphan action wrappers, broken empty headers, or dead buttons that return 403.
2. **Consistency, Polish & Ergonomics Second:** Everything visible follows Lagniappe's established visual language across Desktop (`1280×800`) and Mobile (`390×844`).

---

## 1. Permission-Tier Expectations (Quick Reference)

| Tier | `models` | `forms` | `users` | `AI` | Must See | Must NOT See |
|---|---|---|---|---|---|---|
| **View (`viewer`)** | `VIEW` | `VIEW` | `VIEW` | `NONE` | Read-only views, navigation, search, personal own-page edits (self only), public/shared reading | Any Edit/Create/Delete/Publish controls on shared entities, Save/Add bars, Quick-Add task bar, AI chat/generate triggers, Admin nav |
| **Edit (`editor`)** | `EDIT` | `EDIT` | `ASSIGN` | `ASK` | Inline edits on existing pages/tasks/forms, table inline editing, task completion & assignment, AI Ask/chat | Create buttons (New Page/Category/Project/Form/User), Delete buttons/modals, Publish toggles, AI Plan/Create actions, Admin nav |
| **Create (`creator`)** | `CREATE` | `CREATE` | `CREATE` | `CREATE` | All Create flows, Delete buttons & modals, Publish toggles (CREATE implies DELETE & PUBLISH), AI Create/Plans/Reports | Admin nav/tabs (`/admin`, Site Settings, Ingress, Backups), User Groups admin controls, Analytics |
| **Admin (`admin`)** | `ALL` | `ALL` | `ALL` | `CREATE` | Admin panel tabs (Site Settings, Ingress/Import Data, Backups), User Groups, Analytics, Form restrictions, managing non-admin users | Owner-only controls (Configuration backup, owner inbound email, editing/deleting Admin or Owner users) |
| **Owner (`owner`)** | `ALL` | `ALL` | `ALL` | `CREATE` | Full application + Owner-only controls (Configuration backup, site administrators management, managing Admin users) | Broken states, duplicate controls, misaligned headers |

> **Note on User Pages (`page/`):** Users always have `EDIT` on their own personal page (`user.page`). When auditing `page/` for User Pages, test both **own profile** and **viewing another user's page** (lower-tier, peer, Admin, Owner) so User Settings and User Permissions visibility rules are verified accurately.

---

## 2. Canonical Visual & Interaction Standards

Codified from Lagniappe's R1–R6 and C1–C11 consistency audits. Flag deviations as `consistency` or `visual` issues:

### Icons & Affordances
- **Close / Dismiss:** `close` (`×`) icon only — never use a trashcan or arrow to dismiss a banner/modal.
- **Clear Input / Filter:** Circle-dash / clear icon — distinct from Delete.
- **Delete:** Muted trashcan icon (`delete` / muted neutral-to-danger hover, never loud red `×` or inconsistent glyph).
- **Disclosure / Expand / Collapse:** Rotating Material chevron (`keyboard_arrow_down` with `rotate-180` when expanded) via `styles.disclosure.{summary,chevron}` across all `<details>` and expandable rows/sections — no stray triangles, `+/-`, or static arrows.
- **Files Section Icon:** `folder` (not `work`).
- **Button Icon Placement:** Icons are left-pinned consistently (do not center-float icons differently across sibling buttons).
- **Action Buttons & Disabled States:** Disabled `.action-button` controls must clearly look non-interactive (muted opacity, `cursor-not-allowed`, no misleading hover lift).

### Modals & Dialogs
- **Semantics:** Modal containers use `role="dialog"` (and `aria-modal="true"` where appropriate), opened by native `<button>` triggers with `aria-haspopup="dialog"` when appropriate.
- **Delete Confirmations:** Neutral `Cancel` button kept in the header (handling long entity names cleanly) and receiving **initial safe focus** (`[lp-control="close"]`) on open — never auto-focusing the destructive Delete button.

### Forms, Tables & Inputs
- **Inline Edit vs. Read-Only:** Read-only pills/values must look intentional (no empty dashed boxes, stray Save buttons with `data-visible="false"` leaking height/margin, or orphaned input chrome).
- **Table Sorting & Visibility:** Desktop `TableSorting` and Mobile `#mobile-controls` must stay aligned (date-aware/time-aware ordering labels, `COLUMN | SORT | SHOW` header, radio pills for sort direction, crisp checkbox contrast, active vs. expanded sort pills).
- **Text Wrapping:** Long names/descriptions in tables (e.g., Active Tasks `td[data-column="name"]`), headers, and task cards must wrap cleanly without colliding with sibling columns or overflowing horizontally.
- **Form Builder on Mobile:** Must render the clean inline read-only `inert` preview with the desktop-only editing notice (never a cramped broken 3-column drag builder).

### Mobile Ergonomics (`390×844`)
- **Zero Horizontal Overflow:** `document.documentElement.scrollWidth <= window.innerWidth` on every screen and tab (exceptions only for intentionally scrollable tables/code blocks contained in their own `overflow-x-auto` wrapper).
- **Touch Targets:** Interactive icon buttons, tabs, and mobile controls meet at least `36×36px` (`44×44px` preferred for primary actions).
- **Mobile Navigation & Tabs:** Calm `36×36` white active pill without extra underline clutter; header heights align smoothly (`min-height: 3.5rem` where icon+title headers sit).
- **Quick-Add & Sticky Bars:** Proper vertical breathing room (`mt-4 sm:mt-0`, no tight collisions against section headers).

### Accessibility & Document Structure
- **No Double Scrollbars / Nested `<main>`:** Only one `<main>` landmark per document; no stray `h-screen` trapping scroll inside full-page views.
- **Accessible Names:** Every icon-only button, task completion checkbox, download trigger, TipTap editor, and Form Builder control must have a meaningful `aria-label` or visible label.
- **Hidden Backing Controls:** Custom-combobox hidden `<select>` elements must be `aria-hidden="true"` and `tabIndex="-1"` so keyboard/screen-reader focus never falls into invisible inputs.
- **Numbers & Formatting:** Analytics and count summaries use comma-formatted integers (`1,234`).

---

## 3. Shared Chrome Checklist (Spot-Check Across Pages)

Rather than duplicating 40 navbar checks in every folder, spot-check these shared surfaces whenever their state changes with permissions or route:

- **Top Navbar (`nav.html`):** Brand/Home link, Search combobox, AI trigger (only when `AI != NONE`), Messages badge, Notifications button (`aria-haspopup="dialog"`, `role="dialog"`/`role="group"`), Account menu (Admin link only for Admin/Owner, Sign out).
- **Public Navbar (`public/nav.html`):** Shows `Home` link when signed in; clean login CTA when signed out.
- **Offline / Connectivity Banner (`home/offline.html`, `shared/offline.ts`):** Non-intrusive when online; clear banner when offline.
- **Help Popovers / Modals (`help/macros.html`, `help/page.html`):** `?` triggers open cleanly and dismiss with `×` / `Escape`.
- **Console & Network Cleanliness:** Zero uncaught JS errors, zero failed (`4xx`/`5xx`) background fetches, zero broken images or missing icons.

---

## 4. Issue Severity & Category Definitions

- **Categories:**
  - `permission-leak` — Element visible/interactive when forbidden, or hidden/broken when allowed.
  - `visual` — Layout glitch, overlap, clipping, wrapping, spacing, contrast, or overflow bug.
  - `consistency` — Inconsistent icon, wording, button style, disclosure chevron, or pattern compared to sibling pages.
  - `interaction` — Broken click/hover/focus/keyboard flow, wrong initial focus, unresponsive control, or stale state.
  - `a11y` — Missing `aria-label`, wrong role, focus trap issue, contrast failure, or double `<main>`.
- **Severities:**
  - `high` — Permission leak, broken core interaction, unreadable/overlapping content, or JS error.
  - `medium` — Noticeable visual misalignment, mobile clipping, inconsistent pattern, or missing a11y label.
  - `low` — Minor spacing polish, subtle copy tweak, or micro-alignment improvement.
