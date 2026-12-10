# Search & Facets — Code-First Inspection Checklist

- **Slug:** `search`
- **Routes:** `/l/search-page` (`internal.search_page`), `/l/search-bar` (`internal.search_bar`), `/l/search-index/<kind>` (`internal.index`), `/l/search-index/<kind>/create` (`internal.create_index`), `/l/search-location` (`internal.location_search`) — `lagniappe/web/routes/home/search.py`, `lagniappe/web/start/blueprints.py`
- **Templates:** `search/search.html`, `search/results.html`, plus shared `nav.html` (`search_results`, `result`, `index_results`, `index_result`, `navbar`), `common.html` (`url`, `format_name`, `name_separator`), `layouts/base.html`
- **TypeScript Modules:** `src/script/views/results.ts`, `src/script/elements/facetedSearch.ts`, `src/script/elements/combobox/search.ts`, `src/script/elements/combobox/facets.ts`, `src/script/elements/combobox/results.ts`, `src/script/elements/combobox/remote.ts`, `src/script/elements/combobox/combobox.ts`, `src/script/elements/combobox/submitter.ts`, `src/script/views/base/shell.ts`
- **Fixture URLs:**
  - `search_page` (`fixtures.json`): `http://127.0.0.1:5050/search` *(Note: `fixtures.json` and `manifest.json` list `/search`, which is unrouted and returns 404; actual Flask route in `search.py:L245` under `/l` blueprint prefix `blueprints.py:L38` and `nav.html:L250` is `http://127.0.0.1:5050/l/search-page`)*
  - Query test URLs:
    - Populated query: `http://127.0.0.1:5050/l/search-page?q=Review`
    - Empty query results: `http://127.0.0.1:5050/l/search-page?q=zzzznonexistent999`
    - Multi-facet filter: `http://127.0.0.1:5050/l/search-page?q=Review&kind=page&kind=task`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> > None — navbar Search combobox (`/l/search-bar`), full Search Results (`/l/search-page`), facet counts/filtering, pagination, and permission-filtered index lookups run locally against Redis/RediSearch.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Route mismatch (`/search` vs `/l/search-page`):** `search.py:L245` registers `@internal.route("/search-page")` under prefix `/l` (`blueprints.py:L38`). `fixtures.json:L43` points to `/search` (404). All links (`nav.html:L101,L250`, `endpoints.ts:L70`, `search.ts:L122`) route to `/l/search-page`.
> - [ ] **Empty-state pagination footer (`search.py:L285-L298`, `search/results.html:L27-L69`):** When `total == 0` (`page == 0`, `results == []`), `_search_page_pagination()` computes `showing = 0 * 10 + 1 = 1` and `to = 0`, causing the footer to render `"Showing 1 to 0 of 0 results"` (Desktop) / `"1–0 of 0"` (Mobile) directly beneath `"No matches for the query ..."`.
> - [ ] **Navbar Search clear button sizing (`nav.html:L266-L273`, `styles.mjs:L410`):** `[data-role="search-clear"]` uses `size-6` (`24×24px`) — inspect against the `36×36px` mobile touch target standard in `REVIEW_GUIDE.md`; hidden via `data-visible="false"` (`navigation.css:L211`) when the query input is empty.
> - [ ] **Navbar Search `len < 2`, stopwords, & recent-search cache (`search.py:L232`, `search.ts:L58-L69`, `results.ts:L132-L154`):** Typing 1 char clears/hides the dropdown (`search.ts:L68`); empty input shows up to 10 cached `recent-search` entries from `localStorage`. In `results.ts:L143`, cached recent items assign `formValueText.textContent = \`\${result.form_value}\`` without `appendHighlightedSearchText`, so cached form-field snippets with `<b>` markers can display literal `<b>` tags.
> - [ ] **Quick-create command in `FacetsBox` (`search.py:L44-L65`, `L206-L208`, `nav.html:L47-L56`):** `/l/search-index/<kind>` returns `Add New <Title>: <name>` ONLY when `real_result_count == 0`, `creatable=true`, and `current_user.has_permission(resource, Action.CREATE)` (`MODELS` for `category`/`page`, `FORMS` for `form`, `PROJECTS` for `project`).
> - [ ] **Facet pill hover & empty styling (`attributes.css:L42-L86`, `results.ts:L41-L44`):** Newly selected facet buttons set `data-just-selected="true"` to suppress the red remove hover outline until `mouseleave`; 0-count facets dim via `data-empty="true"` (`opacity: 0.45` unselected, `0.35` when another facet is selected).
> - [ ] **Pre-populated navbar input on `/l/search-page` (`nav.html:L248,L258,L268`):** Landing on `/l/search-page?q=...` pre-fills navbar `input[name="q"]` and initializes `[data-role="search-clear"]` with `data-visible="true"`.

---

## 1. View Only (`review-viewer` — `MODELS/FORMS/USERS=VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Route `internal.search_page` (`search.py:L245`, `@logged_in`) and `internal.search_bar` (`search.py:L227`, `@logged_in`) return HTTP 200 for `viewer`
- [ ] Search results and facet counts (`cache/query.py:L374-L489`) are strictly scoped by `viewer`'s `restrictions.search` and `belongs_to` groups: restricted categories/projects/pages/forms/tasks/files outside `viewer`'s access MUST NOT appear in dropdown results, full-page results, or facet totals, while `Help` reference topics (`include_help=True`) DO appear
- [ ] In any `FacetsBox` / `FacetedSearchElement` (`facets.ts`, `facetedSearch.ts`, `/l/search-index/<kind>`), `Add New <Title>: <name>` quick-create command MUST NOT appear for `viewer` (`_can_quick_create` requires `Action.CREATE`, `search.py:L44-L48`)
- [ ] Navbar `[lp-search]` input & clear button appear cleanly; AI navbar trigger MUST NOT appear (`AI=NONE`)

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop & Mobile — Navbar Search Combobox, `nav.html:L248-L275`, `search.ts`)*:
  - Type 1 character -> dropdown stays closed/cleared (`search.ts:L68`); type >= 2 characters (e.g., `"Re"`) -> `GET /l/search-bar?q=Re` opens floating panel (`w-64 sm:w-96`, `search.ts:L36`) displaying entity icon (`data-kind`), parent breadcrumb + `/`, entity name, matched `form_field: form_value`, and highlighted `text` snippet
  - When `total > 10` (`nav.html:L98-L104`): bottom `"All Results"` option navigates to `/l/search-page?q=<query>`
  - When `total == 0` (`nav.html:L105-L108`): shows non-clickable `"No Results"` (`pointer-events-none`)
  - Click `[data-role="search-clear"]` (`×`): clears input, sets `data-visible="false"`, focuses input, and displays `recent-search` cached history if present (`search.ts:L49-L56`)
  - Keyboard navigation (`combobox.ts:L475-L510`, `search.ts:L112-L125`): `ArrowDown`/`ArrowUp` cycles options updating `aria-activedescendant`, `Enter` on focused option navigates to `data-url` and saves to `recent-search`, `Enter` with no focused option navigates to `/l/search-page?q=<value>`, `Escape` closes panel
- [ ] *(Desktop & Mobile — Full Search Page `/l/search-page?q=Review`, `search/search.html`, `search/results.html`, `results.ts`)*:
  - Summary header `[data-role="search-summary"]` shows `<N> result(s) for “<query>”` (`search/search.html:L33-L38`)
  - Facet bar `[data-role="facets"]` renders `All` (`data-selected="true"`, count = `unfiltered_total`) + all 8 `SearchFacets` (`Categories`, `Pages`, `Projects`, `Tasks`, `Help`, `Files`, `Forms`, `Users`, `facets.py:L78-L93`) with live per-facet counts
  - Clicking a facet button toggles `kind=<kind>` in URL via `history.pushState` (`results.ts:L147-L181`), fetches filtered results without full reload, resets `page`, sets `data-has-selection="true"` and `All` `data-selected="false"`, and supports multi-facet OR selection (`?kind=page&kind=task`)
  - Clicking `All` (`[data-role="reset"]`, `results.ts:L115-L142`) clears all `kind` params and restores unfiltered results
  - Clicking `Previous` / `Next` (`[data-role="pagination"]`, `results.ts:L91-L110`) updates `page` param in URL and swaps `[data-role="results"]` + `[data-role="search-summary"]`
- [ ] *(Desktop & Mobile — Empty Results `/l/search-page?q=zzzznonexistent999`)*:
  - Displays `"No matches for the query \"zzzznonexistent999\"."` (`search/results.html:L21`)
  - Inspect footer below empty state (`search/results.html:L27-L68`): note `"Showing 1 to 0 of 0 results"` / `"1–0 of 0"` boundary behavior from `search.py:L285-L298`

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Desktop (`1280×800`) and Mobile (`390×844`); navbar search input (`w-48 sm:w-64`) and floating dropdown (`w-64 sm:w-96`, Floating UI `shift({ padding: 5 })`) do not overflow `390px` viewport
- [ ] Inspect navbar `[data-role="search-clear"]` (`size-6`, `24×24px`) and facet pill buttons / pagination buttons on Mobile (`390×844`) for touch target comfort (`>= 36×36px`)
- [ ] Verify native browser `<input type="search">` cancel icon is suppressed (`.nav-search-input::-webkit-search-cancel-button`, `navigation.css:L205-L208`) so only one clear `×` button appears
- [ ] Result parent breadcrumbs, `<b>` snippet highlights, and long titles wrap cleanly (`styles.entity.name.parent`, `results.html:L9-L17`); facet icons swap cleanly to remove icon (`attribute.remove`) on hover/focus of selected facets (`attributes.css:L52-L66`)
- [ ] Zero console errors or failed (`4xx`/`5xx`) network requests (once hitting valid `/l/search-page`)

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] Search results and facet counts respect `editor`'s `restrictions.search` and `belongs_to` groups (still excludes entities restricted to specific groups `editor` doesn't belong to, or admin-only forms)
- [ ] Quick-create command in `FacetsBox` (`Add New <Title>: <name>`) MUST NOT appear (`editor` lacks `Action.CREATE`)

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify navbar `SearchBox` (`_search`, `recent-search` caching, `All Results`) and `/l/search-page` faceted filtering + pagination work identically; verify clicking `form` search results navigates to `/forms/<key>` (where `editor` now has Edit controls)

### 2C. Consistency, Visual Polish & A11y
- [ ] Check cached `recent-search` items containing `form_field`/`form_value` highlights (`results.ts:L143`) for unrendered `<b>` markup or escaping artifacts
- [ ] Zero console errors or failed network requests

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`, `is_admin=False`)

### 3A. Permission & Visibility Gate
- [ ] Search results and facet counts remain scoped to `creator`'s `restrictions.search` and `belongs_to` groups (restricted entities outside `creator`'s groups MUST NOT appear)
- [ ] Newly unlocked in `FacetsBox` / `FacetedSearchElement` (`search.py:L44-L65`, `L206-L208`, `nav.html:L47-L56`): `Add New <Title>: <name>` quick-create option appears when searching a `creatable="true"` index (`category`, `form`, `page`, `project`) with 0 real matches

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify `/l/search-page` facet counts, multi-facet toggling, `All` reset, and pagination across Desktop (`1280×800`) and Mobile (`390×844`)
- [ ] *(Desktop & Mobile)* Verify `FacetsBox` inside `FacetedSearchElement` (e.g., `CreateUser`'s `Attach to Existing Page` or page/category link fields) renders `Add New Page: ...` on non-matching input and hides hidden `<select>` cleanly (`submitter.ts:L45-L50`)

### 3C. Consistency, Visual Polish & A11y
- [ ] Custom-combobox hidden `<select>` controls (`submitter.ts:L45-L50`) and combobox options (`aria-selected`, `aria-activedescendant`) meet `REVIEW_GUIDE.md` keyboard/screen-reader expectations

---

## 4. Admin (`review-admin` — `is_admin=True`, `is_owner=False`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] Newly unlocked for `admin`: `restrictions.search = Restriction.UNRESTRICTED` and `belongs_to = Restriction.BELONGS_TO_ALL` (`user_restrictions.py:L489-L492`) — search results, dropdown suggestions, and `search_with_facets` counts now include **all** restricted pages, categories, projects, forms, tasks, files, and users (verify higher counts / restricted entities appear vs `creator`)
- [ ] `administrator` index (`/l/search-index/administrator?permission=administrator`) remains 403 for `admin` (`search.py:L82-L85`, Owner-only) *(Returned 200 `"No Results"` instead of 403; see `[SRCH-ADMIN-01]`.)*

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Compare `/l/search-page?q=Review` facet totals for `admin` vs lower tiers when restricted items exist; test toggling `Forms`, `Users`, `Pages`, `Tasks`, `Files`, `Help` facets and pagination at `1280×800` and `390×844`

### 4C. Consistency, Visual Polish & A11y
- [ ] Verify high/multi-digit facet counts (`[data-role="count"]`) and `search-summary` alignment on Mobile (`390×844`) without wrapping glitches

---

## 5. Owner (Existing Owner — `is_owner=True`, `is_admin=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Full unrestricted visibility in navbar `SearchBox` (`/l/search-bar`), full `/l/search-page`, and all `FacetsBox` endpoints (including Owner-only `/l/search-index/administrator?permission=administrator` on Admin Settings)

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Final full-privilege sanity pass of navbar `SearchBox` (live search, `recent-search` recall, clear button, `Enter` redirect), `/l/search-page` (all 8 facets, multi-select, `All` reset, pagination, empty state), and `FacetsBox` quick-create at `1280×800` and `390×844`

### 5C. Consistency, Visual Polish & A11y
- [ ] Final sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero horizontal overflow, crisp icon/badge contrast, and zero console/network errors
