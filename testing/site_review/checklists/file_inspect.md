# File — Code-First Inspection Checklist

- **Slug:** `file`
- **Routes:** `/files/<key>`, `/files/<key>/info/replace`, `/files/<key>/download`, `/files/<key>/delete`, `/files/<key>/update`, `/files/<key>/html`, `lagniappe/web/routes/files/main.py` *(Note: `/files/text/<key>` listed in `manifest.json`/`fixtures.json` does NOT exist in `lagniappe/web/routes/files/main.py` — text/markdown content is rendered inline inside `#text` via `files/text.html` and `/files/<key>/html`)*
- **Templates:** `files/file.html, files/info.html, files/preview.html, files/text.html, delete/file.html`
- **TypeScript Modules:** `src/script/views/file.ts, src/script/views/base/entity.ts, src/script/widgets/fileInfo.ts, src/script/widgets/filePdfPreview.ts, src/script/widgets/base/formWidget.ts, src/script/elements/nav.ts, src/script/elements/entityMenu.ts, src/script/elements/sectionToggle.ts`
- **Fixture URLs:**
  - `file_text`: `http://127.0.0.1:5050/files/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEgsSBWZpbGVzGICAgJT469AKDA` (`sample_notes.txt`, `text/plain`)
  - `file_text_view` *(stale/non-existent route)*: `http://127.0.0.1:5050/files/text/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEgsSBWZpbGVzGICAgJT469AKDA`
  - `file_image`: `http://127.0.0.1:5050/files/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEgsSBWZpbGVzGICAgOSU0bMIDA` (`editor_test_image.jpeg`, `image/jpeg`)
  - `file_pdf`: `http://127.0.0.1:5050/files/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEgsSBWZpbGVzGICAgKStu78LDA` (`sample_document.pdf`, `application/pdf`)
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] GCS signed-URL redirects (`302`) for large files (`file_entity.large` in `lagniappe/web/responses.py:L593-604`, `_asset_redirect` in `lagniappe/web/routes/assets/main.py:L50-65`) and GCS byte-range `206` PDF streaming (`_file_response` in `assets/main.py:L68-96`)
> - [ ] Live Cloud Tasks OCR (`Extract Text` via Document AI) + AI summarization (`Summarize File Content`) background completion and `[data-role="extract-reload"]` live reload banner (`views/file.ts:L16-32`)

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **`/files/text/<key>` (`file_text_view`) is a retired/non-existent route:** `lagniappe/web/routes/files/main.py` has no `/text/<key>` endpoint (`files/text.html` is now an inline `#text` tab inside `files/file.html`, not a standalone `h-screen` view). Verify `/files/text/<key>` returns 404 while `file_text` (`/files/<key>`) opens directly to the `#text` (`Text Content`) tab without any double scrollbar (`h-screen`).
> - [ ] **Potential permission leak in `FileInfo._taskStatus()` (`src/script/widgets/fileInfo.ts:L151-193`):** `_taskStatus(this._taskSettings.extract)` renders an enabled `<input type="checkbox" name="enable-extract">` (`Extract Text`) whenever `!taskOptions?.enabled` — it checks NEITHER `this.readonly` (so `viewer` sees an interactive `Extract Text` checkbox!) NOR `data-extractable` (so even non-extractable types like `text/plain` show `Extract Text` when `extract.enabled` is unset). Verify what `viewer` sees on `file_text`, `file_image`, and `file_pdf`.
> - [ ] **`File.allowed(Action.DELETE)` maps to `Action.EDIT` (`lagniappe/core/entities/file.py:L204`):** `action = Action.EDIT if action.implies(Action.EDIT) else action`, delegating to `file.owner.allowed(Action.EDIT)`. Consequently, `review-editor` (`models=EDIT`) gets `file.allowed(Action.DELETE) == True` (`files/file.html:L37`), sees `Delete` in the `File actions` dropdown, and is permitted by `@permission(Resource.FILE, Action.DELETE)` (`files/main.py:L58-59`)! Confirm whether this matches product intent or flags a consistency discrepancy.
> - [ ] **Description banner hidden on mobile (`files/file.html:L163-168`):** `[data-role="description"]` has `hidden sm:flex` — intentionally hidden on `< 640px` (`390×844` mobile) while remaining editable/readable inside `#info` (`File Info`).
> - [ ] **Duplicate tab icons when both Preview and Extracted Text exist (`files/file.html:L68-87`):** Both `Preview` and `Extracted text` tab buttons render `render_icon("document")`, relying solely on `aria-label` / `title` (`Preview` vs `Extracted text`) to distinguish them when a PDF/image has extracted text.
> - [ ] **`FileInfo` Owner selector (`files/info.html:L19-32`):** Uses `data-index="file-owner"` (`lp-select`); moving a file to another Page or Task requires `Action.EDIT` on the destination (`files/main.py:L88-93`) and triggers a full page reload (`{"reload": True}`, `files/main.py:L99-100`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Header & Title Actions (`files/file.html:L22-51`):**
  - **Must appear:** File display title (`[data-role="title"]`) linked to `file.preview` for `file_image`/`file_pdf` (`L26-31`) and plain `<span>` for `file_text` (`L32-34`); `File actions` dropdown (`menus.title`, `L35-38`) containing `Star` / `Unstar` (`menus.star`, `L36`); top-right `Download` link (`files.download`, `L42-48`); `[data-role="linked-entities"]` badges (`L115-127`) for `page` (or `task_page`) + `task`.
  - **Must NOT appear:** `Delete` menuitem inside `File actions` (`files/file.html:L37`, gated by `file.allowed(Action.DELETE)`, which maps to `owner.allowed(Action.EDIT)` = `False` for `viewer`).
- [ ] **Tabs & Content (`files/file.html:L10-20,L53-98,L184-190`):**
  - **Must appear:** On `file_text`: `Extracted text` (`#text`, active default) + `File info` (`#info`); NO `Preview` tab (`file.preview` is `None` for `text/plain`). On `file_image` & `file_pdf`: `Preview` (`#preview`, active default) + `File info` (`#info`), plus `Extracted text` (`#text`) only if `file.properties.text.markup` exists.
- [ ] **File Info Form Read-Only Gate (`files/info.html:L3-36`, `fileInfo.ts:L33,L54-193`, `formWidget.ts`, `form/controller.ts:L136-166`):**
  - **Must appear:** Read-only `File Name` (`filenameElement`), `File Type` (`mimetypeElement`, with `encoding` for `file_text`), read-only `Display Name` (`<p data-role="read">`, `InputElement`), read-only `Description` (`<p data-role="read">` if `file.summary` exists, omitted if empty via `BaseElement.elt` `L366-372`), and read-only `Owner` badge link (`[data-role="owner"][data-readonly="true"]` -> `SectionToggle._initReadonly`, `sectionToggle.ts:L420-435`).
  - **Must NOT appear:** `Update File` submit button (`FormController.submitButton` returns `null` when `readonly=true`, `controller.ts:L150-153`); editable `<input>` / `<textarea>` fields or `Clear` buttons (`baseElement.ts:L342`); `Summarize File Content` checkbox (`fileInfo.ts:L153-159`, `!this.aiCreate && !taskOptions?.enabled`).
  - **Leak audit (`fileInfo.ts:L164-171`):** Inspect whether `Extract Text` checkbox (`input[name="enable-extract"]`) leaks into `#info` for `viewer` (since `_taskStatus()` does not check `this.readonly` or `data-extractable`)!

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **`file_text` (`/files/<key>` — `files/text.html`, `files/file.html`):**
  - *(Desktop)* Opens with `Text Content` (`#text`) active; `.html-content` renders formatted plain text/markdown cleanly without `h-screen` double scrollbars (`base.html` `<main>` scrolls normally). Switching to `File info` shows `sample_notes.txt`, `text/plain (utf-8)` (if `encoding` set), and metadata.
  - *(Mobile)* Top `[data-nav="mobile"]` bar (`min-height: 3.5rem`) displays active tab title (`Text Content`) and `[data-role="flipper"]`; clicking flipper reveals tab buttons (`36×36` pill highlight); `[data-role="description"]` below header is hidden (`hidden sm:flex`, `file.html:L164`).
- [ ] **`file_image` (`/files/<key>` — `files/preview.html:L33-60`):**
  - *(Desktop & Mobile)* Opens with `Preview` (`#preview`) active; `<img data-widget="FilePreview">` displays `editor_test_image.jpeg` centered (`mx-auto max-h-[75vh] max-w-full`), non-broken (`naturalWidth > 0`), with matching `alt="editor_test_image.jpeg"`. Clicking `Star` in `File actions` toggles starred state; clicking `Download` downloads original filename/mimetype (`files/main.py:L46-55`).
- [ ] **`file_pdf` (`/files/<key>` — `files/preview.html:L10-31`, `src/script/widgets/filePdfPreview.ts`):**
  - *(Desktop & Mobile)* Initially displays skeleton loading bars (`[data-role="pdf-status"]`, `aria-busy="true"`) until page 1 renders (`filePdfPreview.ts:L206-220,L319-326`), then reveals injected toolbar (`[data-role="toolbar"]`, `data-visible="true"`) with `Previous Page`, numeric `Page` input (`value="1"`), `/ N` page count, `Next Page`, and `Toggle Focus` (`maximize` icon, `aria-pressed="false"`).
  - *(Desktop & Mobile)* Page navigation works (`Next Page`, `Previous Page`, typing page number + `Enter`, `Escape` reverts input). Clicking `Toggle Focus` sets `data-fullscreen="true"`, `aria-pressed="true"`, swaps icon to `minimize`, fills viewport (`100dvh`), and re-renders canvas crisply (`filePdfPreview.ts:L653-671`, `editor.css:L433-479`). Clicking again exits focus mode cleanly.
  - *(Fallback check)* Verify `[data-role="pdf-fallback"]` (`Open PDF` link) stays hidden (`data-visible="false"`) on successful render (`L226-227`).
- [ ] **Tab persistence & Header (`views/base/entity.ts:L82-109`):**
  - *(Desktop & Mobile)* Selecting `#info` persists `file-active` in `localStorage` and survives reload; mobile flipper switches cleanly between `#preview`/`#text` and `#info`.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Mobile (`390×844`) for `file_text`, `file_image`, `file_pdf` (including inside `PDFPreview` fullscreen and `#info`), and touch targets >= `36×36px`
- [ ] PDF canvas renders sharp (scaled by `devicePixelRatio` up to 2×), `aria-label="Page N"` present on canvases, toolbar buttons have `aria-label`/`title`, and disabled `Previous`/`Next` buttons appear visibly dimmed (`disabled:opacity-40`)
- [ ] Download button, `File actions` trigger, and linked entity badges (`entity_badge`) follow `REVIEW_GUIDE.md` typography and spacing
- [ ] Zero console errors, failed PDF worker/wasm loads, or `4xx`/`5xx` requests

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Newly unlocked `FileInfo` edit controls (`files/info.html`, `fileInfo.ts`, `baseElement.ts`):**
  - **Must appear:** `data-readonly="false"` on `[lp-view]` (`files/file.html:L160`); clicking `Display Name` or `Description` (or its label) transitions `.form-element` from `data-mode="read"` to `data-mode="edit"` showing `<input name="name">` / `<textarea name="description">` and `Clear` button (`formWidget.ts:L750-793`, `baseElement.ts:L342-358`); empty `Description` shows immediately in `edit` mode; `Owner` field (`[data-role="owner"]`, `data-readonly="false"`) renders interactive `FacetsBox` (`file-owner`) instead of read-only link badge; `Update File` submit button renders at bottom of `#info` (`FormController`, `fileInfo.ts:L34-38`).
- [ ] **Delete access (`file.py:L204`, `files/file.html:L37`):**
  - **Must appear (per current code):** Because `File.allowed(Action.DELETE)` maps `DELETE` -> `EDIT` on `file.owner` (`file.py:L204`), `review-editor` (`models=EDIT`) sees `Delete` inside `File actions` menu and can open `delete/file.html`. *(Check against `REVIEW_GUIDE.md`: confirm whether allowing Editor to delete a Page's file is intentional or should be gated on `Action.DELETE`.)*
- [ ] **Still hidden (`AI=ASK` boundary):**
  - **Must NOT appear:** `Summarize File Content` checkbox (`enable-summarize`) inside `FileInfo` (`files/info.html:L10` sets `data-ai-create="false"`, `fileInfo.ts:L153-159` hides `summarize` when `!this.aiCreate && !taskOptions?.enabled`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] **Inline Editing & Update (`files/info.html`, `src/script/widgets/fileInfo.ts`, `files/main.py:L70-101`):**
  - *(Desktop & Mobile)* Editing `Display Name` and `Description` (or clearing `Description` with inline `Clear` button) and clicking `Update File` submits `PUT /files/<key>/update`, updates `[data-role="title"]` in header, updates `[data-role="description"]` banner (on desktop `sm:flex`), and persists across page reload.
  - *(Desktop & Mobile)* Changing `Owner` via `file-owner` `FacetsBox` to another editable Page or Task and clicking `Update File` triggers `{"reload": True}` (`files/main.py:L99-100`) and updates `[data-role="linked-entities"]` badges (`file.html:L115-127`).
  - *(Desktop & Mobile)* Checking `Extract Text` (`enable-extract`) (if not yet enabled) and submitting starts extraction (or shows extraction status/error if Document AI unavailable locally).

### 2C. Consistency, Visual Polish & A11y
- [ ] Read/edit transitions on `Display Name` and `Description` maintain clean spacing, and `Update File` button transitions cleanly (`Updating File` -> `File Updated` -> `Update File`)
- [ ] `Owner` `FacetsBox` dropdown positions cleanly without clipping inside `#info` card on both Desktop (`1280×800`) and Mobile (`390×844`)

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Newly unlocked `AI=CREATE` summarization (`files/info.html:L10`, `fileInfo.ts:L153-171`):**
  - **Must appear:** `data-ai-create="true"` on `[data-widget="FileInfo"]`; when `options.summarize.enabled` is not yet true, `Summarize File Content` checkbox (`name="enable-summarize"`) renders in `#info` (`fileInfo.ts:L153-171`) alongside `Extract Text` (`name="enable-extract"`).
- [ ] **Delete control (`files/file.html:L37`, `delete/file.html`):**
  - **Must appear:** `Delete` menuitem inside `File actions` (`menus.delete("/")`).

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] **Summarization & Extraction Status UI (`fileInfo.ts:L172-191`):**
  - *(Desktop & Mobile)* When `enable-summarize` (or `enable-extract`) is submitted, `_taskStatus()` switches from checkbox to `Content Summarization` / `Text Extraction` status heading with spinner (`Waiting...` / in-progress), error message in `text-delete-default`, or completion summary status.
  - *(Desktop & Mobile)* If `extract` completes while viewing a file without `#text`, `File.afterReconcileChange` / `FileInfo.postreconcile` reveals `[data-role="extract-reload"]` (`Text extraction complete.` + `Reload to view text`, `file.html:L100-113`, `views/file.ts:L24-41`).
- [ ] **Delete File Modal (`delete/file.html`, `src/script/shared/modal.ts:L202-303`):**
  - *(Desktop & Mobile)* Clicking `File actions` -> `Delete` opens `delete/file.html` (`Delete File`, description `"Are you sure you want to remove this file? It will be removed from every page you can edit. If no pages remain, the file will be deleted."`, `Delete <name>` submit button, neutral `Cancel` button in header).
  - *(Desktop & Mobile)* Verify `Cancel` (`[lp-control="close"]`) receives initial focus on open (`modal.ts:L248-251`); `Escape` or `Cancel` closes cleanly without deleting. *(Only test destructive delete on a throwaway uploaded file, NOT shared review fixtures.)*

### 3C. Consistency, Visual Polish & A11y
- [ ] `Delete File` modal keeps neutral `Cancel` button in header with initial safe focus (`REVIEW_GUIDE.md`) and handles long file display names without header overflow
- [ ] `Extract Text` and `Summarize File Content` checkboxes/statuses align with shared form checkbox styling

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **Full File Access (`files/main.py`, `files/file.html`, `files/info.html`):**
  - **Must appear:** Identical File UI capabilities as `creator` across all files (including files owned by restricted/other pages, since `is_admin` bypasses entity restrictions in `Entity.allowed` unless Owner-only user page constraints apply — note `Page.allowed` at `page.py:L267-277` blocks non-Owner Admins from `DELETE` or editing someone else's Admin/Owner personal page, which propagates to files owned by an Admin/Owner personal page!).
  - **Must NOT appear:** No extra Admin-only controls exist on `/files/<key>`.

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify Admin can view, edit metadata, move ownership, download, star, and trigger delete modal on `file_text`, `file_image`, and `file_pdf` with zero errors.

### 4C. Consistency, Visual Polish & A11y
- [ ] Verify navbar `Admin` menu entry works from `/files/<key>` and File views maintain consistent `file` kind accent coloring across Desktop and Mobile.

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **Full File Privileges:**
  - **Must appear:** Full read, preview (`FilePreview` & `PDFPreview`), text (`TextContent`), download, star, edit (`FileInfo` + `Owner` move + `Extract Text` + `Summarize File Content`), and `Delete` access across all files, including files attached to Admin/Owner personal pages.

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Full sanity pass across `file_text`, `file_image`, and `file_pdf` on both Desktop (`1280×800`) and Mobile (`390×844`), confirming zero regressions in PDF toolbar/focus mode, text rendering, and `FileInfo` updates.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop and Mobile (`file_text`, `file_image`, `file_pdf`).
