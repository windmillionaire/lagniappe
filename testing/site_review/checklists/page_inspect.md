# Page (incl. User Pages) — Code-First Inspection Checklist

- **Slug:** `page`
- **Routes:** `/pages/<key>`, `/pages/<key>/info/replace`, `/pages/<key>/user-settings/replace`, `/pages/<key>/permissions/replace`, `/pages/<key>/document-settings/replace`, `/pages/<key>/tasks`, `/pages/<key>/files`, `/pages/<key>/notes`, `/pages/<key>/update`, `/pages/<key>/patch`, `/pages/<key>/delete`, `/pages/<key>/visibility`, `/pages/<key>/view-access`, `/tasks/<key>`, `/tasks/<key>/create`, `/tasks/<key>/update`, `/tasks/<key>/replace`, `/tasks/<key>/move`, `/tasks/<key>/combine`, `/tasks/<key>/delete`, `/tasks/<key>/history`, `/tasks/<key>/history/latest-submission`, `/tasks/<key>/completion-details`, `/tasks/<key>/archived-submission`, `/tasks/<key>/upload-file`, `/tasks/<key>/files/<file_key>`, `/files/<key>/upload`, `/assets/<key>/add-page-image`, `/assets/<key>/remove-page-image`, `/assets/<key>/generate-page-image`, `/assets/<key>/document/*`, `/assets/<key>/html/<field_id>`, `/users/me/api-key` (`lagniappe/web/routes/pages/main.py`, `pages/notes.py`, `tasks/main.py`, `tasks/attachments.py`, `assets/editor.py`, `assets/page.py`, `users/api_key.py`)
- **Templates:** `pages/page.html`, `pages/info.html`, `pages/document.html`, `pages/tasks.html`, `pages/files.html`, `pages/notes.html`, `pages/photo.html`, `pages/restrictions.html`, `users/permissions.html`, `forms/access_restrictions.html`, `tasks/history.html`, `delete/page.html`, `delete/task.html`, `delete/note.html`, `delete/document_history.html`
- **TypeScript Modules:** `src/script/views/page.ts`, `src/script/views/user.ts`, `src/script/views/base/task.ts`, `src/script/widgets/pageInfo.ts`, `src/script/widgets/pagePermissions.ts`, `src/script/widgets/pagePhoto.ts`, `src/script/widgets/pageTaskList.ts`, `src/script/widgets/documentSettings.ts`, `src/script/widgets/uploadFile.ts`, `src/script/widgets/note.ts`, `src/script/widgets/taskChips.ts`, `src/script/widgets/taskForm.ts`, `src/script/widgets/taskHistory.ts`, `src/script/widgets/taskSettings.ts`, `src/script/widgets/user.ts`, `src/script/widgets/userSettings.ts`, `src/script/widgets/userPermissions.ts`, `src/script/forms/renderer.ts`, `src/script/forms/controller.ts`, `src/script/forms/reviewBar.ts`, `src/script/forms/migrationNotice.ts`, `src/script/forms/revisions/modals.ts`, `src/script/forms/controls/permissionSections.ts`, `src/script/forms/controls/accessRestrictions.ts`, `src/script/elements/autofill.ts`, `src/script/elements/dueDate.ts`, `src/script/elements/datePicker.ts`, `src/script/elements/table.ts`, `src/script/elements/embeddedTable.ts`, `src/script/elements/todo.ts`, `src/script/elements/signature.ts`, `src/script/elements/location.ts`, `src/script/elements/link.ts`, `src/script/elements/bookmark.ts`, `src/script/elements/select.ts`, `src/script/elements/radio.ts`, `src/script/elements/checkbox.ts`, `src/script/elements/status.ts`, `src/script/elements/html.ts`, `src/script/elements/input.ts`, `src/script/elements/textarea.ts`, `src/script/elements/upload.ts`, `src/script/elements/taskUpload.ts`, `src/script/elements/editor/*` (`collaborative.ts`, `config.ts`, `dropdowns.ts`, `editor.ts`, `headless.ts`, `independent.ts`, `readCache.ts`, `toolbar.ts`, `users.ts`, `versions.ts`, `extensions/*.ts`, `options/*.ts`)
- **Fixture URLs:**
  - `page_all_fields_populated`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICY-c7BCQw`
  - `page_all_fields_empty`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICU__XuCAw`
  - `page_public`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY_LvOCww`
  - `page_disposable`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEv624Cww`
  - **User Pages:**
    - `viewer`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY6oD4CQw`
    - `editor`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE-MD8Cww`
    - `creator`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE_-7jCAw`
    - `admin`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICkt4_9Cgw`
    - `owner`: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICYpteACgw`
  - **Attached Tasks (via `?task=<key>` or `/tasks/<key>`):**
    - `overdue_populated`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDk-8WvCgw`
    - `due_today_assigned`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEw4KpCww`
    - `upcoming`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIC4zrqHCww`
    - `undated_long_name`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDEuLGlCww`
    - `completed`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICknPK0CQw`
    - `empty_form`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDkh5ixCQw`
    - `disposable`: `ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE34-uCQw`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Real GCS Storage Backups listing, cursor pagination (`Load more storage backups`), backup preview, and expired-backup error message (`assets/editor.py:L319-348`, `options/documentHistory.ts:L143-183`)
> - [ ] Live Gemini/AI text generation (`assets/editor.py:L225-262`, `options/generateText.ts`), AI image generation in Document & Page Photo (`assets/editor.py:L168-187`, `assets/page.py:L78-107`), Deferred AI Form Autofill (`pages/main.py:L358-383`, `tasks/main.py:L535-589`, `forms/reviewBar.ts`), and AI `Monthly`/`Yearly`/`Periodic` task repeat parsing (`tasks/main.py:L555-563`)
> - [ ] Real multi-user Document real-time sync updates, `UserManager` presence colors (`editor/users.ts`), `FlashRemoteChanges` author fade highlights (`extensions/remote.ts`), `DocumentVersions.beforeSync` recovery pin (`editor/versions.ts:L105-146`), and `@mention` notification delivery (`extensions/mention.ts`)
> - [ ] Production External Agent API (`CONFIG.EXTERNAL_AI_ENABLED`, `/users/me/api-key` rate-limiting & `/oauth/connection` link, `users/api_key.py:L23-87`, `pages/info.html:L104-115`), GCS direct uploads, and Service Worker offline replay (`Offline page update synced.` notification, `pages/main.py:L269-278`)

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Own User Page auto-grants `Action.EDIT` even for `review-viewer`:** `UserPermissions.create()` (`lagniappe/core/properties/user_permissions.py:L50-52`) unconditionally writes `permissions[self.entity.page.hash] = Action.EDIT.name`. On their OWN User Page, `viewer` has full Page edit capabilities (`can_edit_page=True`, `can_rename_page=True`, PageInfo, Document, Tasks, Files upload, Notes, Photo), whereas on any OTHER user's Page `viewer` is strictly read-only.
> - [ ] **User Settings AI & API sections ignore `ai_access` tier (`viewer` / `editor` leak surface):** `pages/info.html:L48,L83,L104` gates `Automatic plan execution` (`allow_auto_execute`) and `External agent API` (`api-key-settings`) on `CONFIG.AI_ENABLED` (+ `CONFIG.EXTERNAL_AI_ENABLED` / `auto_execute_site_enabled()`) + `is_own_page` + `not page.user.is_public`, WITHOUT checking `current_user.access(AI.ASK)` or `AI.CREATE` (`routes/users/api_key.py:L23-31` also only checks `CONFIG.AI_ENABLED and CONFIG.EXTERNAL_AI_ENABLED`). Verify whether `viewer` (`AI=NONE`) and `editor` (`AI=ASK`) see these two sections on their OWN User Page when AI flags are enabled.
> - [ ] **`review-admin` viewing OWN Admin User Page cannot rename or edit Name/Groups/AI or Publish/Delete:** `Page.allowed()` (`core/entities/page.py:L267-277`) allows non-Owner `admin` only `EDIT`/`CREATE` on own Admin User Page (`DELETE`, `PUBLISH`, `PERMISSIONS` return `False`), while `pages/page.html:L21` sets `can_rename_page=False` and `pages/info.html:L28-29` sets `can_manage_user=False` / `can_edit_name=False` (Admin User's own `Settings` only edits `Email Notifications`, `Automatic plan execution`, and `External agent API`).
> - [ ] **`review-admin` viewing `Owner` (or another Admin's) User Page renders un-disabled `Restrict Access` controls inside a readonly form:** Because `page.allowed(EDIT)` is `False` (`page.py:L267-277`), `[lp-view]` has `data-readonly="true"` (`pages/page.html:L197`), so `FormController` omits the submit button (`forms/controller.ts:L137`) and `AccessRestrictions.init()` bails early (`accessRestrictions.ts:L29`). However, `pages/info.html:L56-59` checks `view_permissions and not is_own_page` and still renders `restrictions.restrict_access(page)` with raw un-disabled `<input name="admin">`, `<input name="restriction-group">`, and `remove-restriction` X buttons (`forms/access_restrictions.html:L15-31`).
> - [ ] **Page Photo secondary card vs. Mobile tab layout switch:** `has_image` toggles `#layout` container max-width (`max-w-7xl` vs `max-w-5xl`, `pages/page.html:L196`). On `page_all_fields_empty` (no image), `#photo` is closed by default (`views/page.ts:L54-56`); Desktop `Upload image` opens `#photo` side-by-side (`secondaryCard`), while Mobile (`390×844`) reveals the hidden `photo` tab button and switches the active tab to `#photo` (`views/page.ts:L211-217,L615-616`). `Hide image`/`Show image` button is `hidden sm:inline-flex` (`pages/photo.html:L40`).
> - [ ] **Empty-field suppression vs. conditional fields on PageForm vs. TaskForm:** `PageInfo` uses standard `readonly` mode where empty fields are suppressed or compact on read-only view, whereas `Task.showEmptyFields` (`views/base/task.ts:L63-65`) explicitly returns `this.readonly && !this.completed` so readonly active tasks still show empty placeholders while completed tasks do not. Conditional fields (`rev-conditional` on Page Form, `revt-escalation-note` + `revt-status` on Task Form, `seed_review_fixtures.py:L51-57,L102-114`) depend on `Requires Follow-Up` / `Escalation Needed` checkboxes (`forms/renderer.ts:L202-264`).
> - [ ] **Document `LinkPopover` vs. direct navigation + `@mention` guard:** In readonly CollaborativeDocument, clicking a link navigates immediately (`extensions/link.ts:L661-662`); in editable mode, clicking opens `LinkPopover` (`Open`, `Edit`, `Remove` + `/l/link-preview` metadata, `L282-352`) and clicking `@mention` opens `Mention options` (`Open`, `Remove`, `L244,L312,L339`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Standard Pages (`page_all_fields_populated`, `page_all_fields_empty`, `page_public`) — Must appear:**
  - Page breadcrumb (`Category /` or `Users /`, `pages/page.html:L31-47`), `[data-role="title"]` (`L50`), `Page actions` trigger containing ONLY `Star` / `Unstar` (`menus.star`, `L56`).
  - `[lp-view]` sets `data-can-rename="false"`, `data-can-edit="false"`, `data-readonly="true"` (`pages/page.html:L194-197`).
  - Desktop `#tabs` & Mobile `#nav` tab buttons (`pages/page.html:L80-107`): `Info`, `Tasks`, `Files` always appear; `Document` appears on `page_all_fields_populated`/`page_public` (`has_document=True`, `L22-23`) and is **absent** on `page_all_fields_empty` when `has_document=False` and `can_edit_page=False` (`L23,L80`).
  - On `page_all_fields_populated`, Page `#photo` secondary card (`render_photo=True`, `L25`) renders read-only (`photo_card(..., readonly=True)`, `L179`) without `image_controls` (`pages/info.html:L313-315` since `has_image=True` renders `Hide image` button only via `L31-43`, Wait: check `has_image` -> `image_controls` renders `photo-existing-actions` with `Hide image` button on Desktop `hidden sm:inline-flex`, NO `Image` menu `editable=False` at `pages/photo.html:L40-44`!).
  - `PageInfo`: Categories (`data-readonly="true"` when `category_preload` non-empty, `pages/info.html:L318-323`); read-only rendering of all 17 populated field types on `page_all_fields_populated` (Short Text, Phone Number, Quantity, Contact Email, Effective Date, Check-in Time, External Website, Related Internal Page, Site Address, Detailed Notes, Quick Reference Bookmark, Requires Follow-Up, Conditional Follow-Up Reason when checked, Priority Tier radio label, Single Select Region, Multi Select Tags chips, Line Items embedded Table, `seed_review_fixtures.py:L38-90`).
  - Existing Notes (`pages/notes.html:L1-15`) loaded read-only when `visibility == 'everyone'` (or authored by viewer) (`pages/notes.py:L41-47`).
  - `Tasks` tab (`pages/tasks.html:L46-65`): Active & Completed task lists render read-only rows (`can_edit_chips=False`, `pages/tasks.html:L75-76`); tasks with attached `TaskForm` show form chip `lp-show="<hash>:TaskForm"` (`L496-507`), `History` chip when `t.has_history` (`L509-523`), and static badges (`due_date_badge`, `completed_on_badge`, `scheduling_badge`, `entity_badge` for project/assignee/files, `L479-592`).
  - `Files` tab (`pages/files.html:L37-95`): Attached files list with titles/thumbnails/summaries (or empty state `"Files attached to this page will appear here."` without `Upload file` CTA, `L19-35`).
- [ ] **Standard Pages — Must NOT appear:**
  - `Rename`, `Edit description`/`Add description`, `Add note`, `Delete` inside `Page actions` dropdown (`pages/page.html:L52-58`); clickable `[data-editable="true"]` description (`L201`); Note composer `CreateNote` (`pages/notes.html:L26`).
  - Sub-toggles: `User settings` (`pages/page.html:L112`), `Restrictions` (`L122`), `Publishing` (`L133`), `Upload` (`L144`).
  - `PageInfo` editable controls: `[data-role="form-select"]` when `form_preload` is empty (`pages/info.html:L335`) or editable `select-form` trigger, `Upload image`/`Generate image` buttons (`pages/photo.html:L6-29` `has_image=True` / `editable=False`), `Image` actions menu (`L44`), `Autofill` panel (`pages/info.html:L354`), `Update Page` submit button (`forms/controller.ts:L137`).
  - `CollaborativeDocument` toolbar (`editor/collaborative.ts:L295`: `if (this.readonly) return;`).
  - `PageTaskList`: Quick-add `<form data-role="task-quick-add">` (`pages/tasks.html:L15`), task checkboxes enabled (`disabled` at `L143`), `Task actions` kebab (`L149`, unless `t.allowed(EDIT/DELETE)`), `+` `chip-tray-toggle` & `chip-drawer` (`L102,L175`), add-detail ghost chips (`L593`), `save-toggle` (`L171`), TaskForm `Autofill` (`L252`), `TaskMove`, `TaskCombine`. Note: verify `TaskForm` does NOT render `original-completion-controls` (`t.allowed(EDIT)` false at `L268`), `Delete` icons on `Files` tab (`pages/files.html:L63`) or `Notes` (`notes.html:L108`).
- [ ] **User Pages Own-vs-Other Matrix (`viewer`):**
  - **Own User Page (`fixtures.json` `viewer.user_page_url`):** Because `UserPermissions.create()` grants `Action.EDIT` on own page (`core/properties/user_permissions.py:L50-52`), `viewer` sees **`can_edit_page=True`, `can_rename_page=True`**, `Settings` sub-toggle (`pages/page.html:L19,L112-121`), editable `PageInfo`, editable `CollaborativeDocument` toolbar (WITHOUT `generateText` or AI image generation since `AI=NONE`, `toolbar.ts:L426`, `options/addImage.ts:L45`), `Tasks` quick-add & chip editing (WITHOUT `Assignee`/`Project` if disallowed by restrictions, and WITHOUT `Periodically`/`Monthly`/`Yearly` AI schedule modes since `data-ai-enabled="false"`, `pages/tasks.html:L470`, `dueDate.ts:L182,L559`), `Files` `Upload`, and `Notes` composer. Inside `UserSettings` (`pages/info.html:L27-285`): editable `Name`, readonly `Email`, `Email Notifications` radios (`NONE`/`IMMEDIATE`/`DAILY`), plus check whether `Automatic plan execution` (`L83`) & `External agent API` (`L104`) appear unexpectedly when `CONFIG.AI_ENABLED`/`EXTERNAL_AI_ENABLED` are on. Must NOT appear on own User Page: `User Group(s)`, `AI Access`, `Remove user from page`, `Reassign Page`, `Restrict Access`, `Allow managed users to`, `Publishing`, `Delete`.
  - **Other User Pages (`editor`, `creator`, `admin`, `owner`):** Strictly read-only (`can_edit_page=False`, `can_view_user_settings=False`); NO `Settings`/`User settings` toggle (`pages/page.html:L112`).

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Tab switching (`Info` / `Document` / `Tasks` / `Files`) updates `#tabs` header title and preserves active tab across reload via `localStorage`. On `page_all_fields_populated`, `#photo` secondary card sits alongside `#tabs`, and clicking `Hide image` / `Show image` (`pages/photo.html:L34-43`) persists `<hash>-photo-visible` (`views/page.ts:L612-614`). *(Tab switching & reload persistence verified on `DS-04` and target page; `#photo` toggle pending a page with an attached image.)*
- [ ] *(Desktop)* Readonly `PageInfo` (`page_all_fields_populated`): clicking `External Website` and `Quick Reference` bookmark opens `target="_blank"`; clicking `Site Address` opens Google Maps link; clicking `Related Internal Page` navigates internally; clicking `Line Items` cells renders checkmark icons cleanly; on `page_all_fields_empty`, empty/conditional fields and `Document` tab (if empty) stay suppressed.
- [ ] *(Desktop)* Readonly `CollaborativeDocument`: body links open on click without `LinkPopover` (`extensions/link.ts:L661-662`); `@mention` pills render styled links (`/pages/<profilePage>`) and navigate when clicked (`extensions/mention.ts:L64-79`). *(Inline link navigation without `LinkPopover` verified.)*
- [ ] *(Desktop)* `Tasks` tab (`page_all_fields_populated`):
  - Expanding `Completed Tasks` (`[data-role="expand"]`, `pageTaskList.ts:L401-414`) reveals `completed` task; clicking `archived-submission-controls` `Load the archived version` (if form deleted) or `TaskForm` chip (`overdue_populated`, `empty_form`, `completed`) opens readonly `TaskForm` (`Task.showEmptyFields = true` on active `empty_form` displays empty labels/placeholders, while `completed` suppresses empty fields, `views/base/task.ts:L63-65`, and shows `Task was completed with an empty submission` when applicable, `pages/tasks.html:L265-266`).
  - Clicking `History` chip opens `TaskHistory` embedded table (`tasks/history.html`), including column-visibility toggle (`EmbeddedTableVisibility`) and expandable table cells (`ExpandedTableCell`).
- [ ] *(Mobile `390×844`)* Bottom/header `mobile_nav` (`pages/page.html:L157-176`) renders flipper button (`toggle tabs`) and tab icons (`photo` tab button shown only when `has_image=True`, `L74-78`); long task titles (`undated_long_name`) and long form field values wrap cleanly without clipping or horizontal overflow.

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); tab icons, `Hide image`, `TaskForm`/`History` chips, and `Star` toggles meet ≥ `36×36px` touch target or comfortable spacing.
- [ ] All SVG icons resolve cleanly (`check` checkmark vs `x` false state on `CheckboxElement`, `todo.ok`/`todo.overdue`/`todo.today` on task due badges, `recurring`, `form`, `history`, `public`/`private` note icons).
- [ ] Keyboard navigation (`Tab`, `Enter`, `Escape`) works on tabs, `Page actions` menu (`aria-expanded`, focus return), and `TaskForm` / `TaskHistory` toggles with zero console/network errors.

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Standard Pages (`page_all_fields_populated`, `page_all_fields_empty`) — Newly unlocked Edit controls that MUST appear:**
  - `Page actions` menu gains `Rename`, `Edit description` / `Add description`, and `Add note` (`pages/page.html:L52-57`); inline `[data-role="description"][data-editable="true"]` gains hover/click edit affordance (`L200-203`).
  - `Document` tab always renders even when empty (`render_document = has_document or can_edit_page`, `pages/page.html:L23,L80`) with full interactive TipTap `Toolbar`: `Bold`, `Italic`, `Undo`, `Redo`, `Toggle Focus`, `Style`, `Headings`, `Lists`, `Table`, `Align`, `Insert` (`Link`, `Image`, `YouTube Video`, `Horizontal Rule`, `Code Block`, `Blockquote`), and `History` (`toolbar.ts:L355-367`, `config.ts:L74-288`).
  - `Files` sub-toggle (`lp-show="files:FileUpload"` `Upload` button, `pages/page.html:L144-154`), `Empty` state `Upload file` CTA (`pages/files.html:L25-33`), and per-file `Delete` trash toggle (`pages/files.html:L63` — note this checks `page.allowed(EDIT)`, NOT `DELETE`!).
  - `Notes`: `CreateNote` composer (`pages/notes.html:L26-28`) with BOTH `Show for everyone` and `Only I can see this` radios (`notes.html:L80`). Note deletion (`notes.html:L108`) ONLY appears on notes where `note.allowed(DELETE)` is `True` (author's own notes).
  - `Photo` & `PageInfo`: `image_controls` renders `Upload image` when empty (`pages/photo.html:L9-18`) and `Image` dropdown (`Replace`, `Paste`, `Remove`, `L44-94`); `Categories` editable multi-select + `Attached Form` FacetsBox (`pages/info.html:L318-352`); all 17 `PageInfo` form inputs editable + `Update Page` submit button (`L290-355`).
  - `Tasks`: `task-quick-add` input + `Add` submit button (`pages/tasks.html:L15-28`); active task checkboxes (`complete-toggle` enabled), `Task actions` menu (`Rename`, `Change Form`, `Move to Page`, `L149-166`), `chip-tray-toggle` `+` button & clickable detail chips (`Schedule`, `Form`, `Project`, `Assignee`, `File`, `Description`, `L593-648`), inline `Save` (`save-toggle`) dirty indicator (`L171`), and `TaskForm` interactive fields (including `TodoElement`, `SignatureElement`, `StatusElement`, `HtmlElement`, `TableElement`, `DatePicker`). On `TaskForm` of `completed` task when `has_converted_completion`: `View Original Submission` + `When Reopened` (`Archive original submission` / `Archive modified submission` radios, `L268-297`).
- [ ] **Controls that MUST NOT appear (`AI=ASK`, no `DELETE`/`PUBLISH`/`PERMISSIONS`):**
  - `Page actions` `Delete` (`pages/page.html:L58`), `Document` `Publishing` sub-toggle (`L133`), `Restrictions` / `PagePermissions` (`L122`).
  - **All AI-Create surfaces (`AI.CREATE` false for `AI=ASK`):**
    - `PageInfo` & `TaskForm` `[data-role="autofill"]` (`pages/info.html:L354`, `pages/tasks.html:L252-254`).
    - `Photo` `Generate image` button (`pages/photo.html:L19`) and `Generate` option in `Image` menu (`L75`).
    - `Document` toolbar `Insert -> Generate Text` (`toolbar.ts:L426`) and `Insert -> Image -> Generate` menu item (`options/addImage.ts:L45,L60`).
    - `Task` `DueDate` schedule repeat bar hides `Periodically` + `Monthly`/`Yearly` scheduled options (`data-ai-enabled="false"`, `pages/tasks.html:L470`, `dueDate.ts:L182,L559,L799`).
  - `Task actions` `Combine with Task` and `Delete` (`pages/tasks.html:L79,L160-165`, both require `Action.DELETE`).
- [ ] **User Pages Own-vs-Other Matrix (`editor`):**
  - **Own User Page (`editor`):** `can_edit_page=True`, `can_rename_page=True`, `Settings` sub-toggle (`Name`, readonly `Email`, `Notification Email Mode`, plus `Automatic plan execution`/`External agent API` if site-enabled); NO `User Group(s)`, `AI Access`, `User Page`, `Restrict Access`, `Delete`, `Publishing`.
  - **Other Non-Admin User Pages (`viewer`, `creator`):** Editable Page content/tasks/files/notes (`models=EDIT`), NO `User settings` toggle (`pages/page.html:L112`), NO `Delete`/`Publishing`.
  - **Admin & Owner User Pages (`admin`, `owner`):** Strictly **Read-Only** (`Page.allowed(EDIT)` returns `False` when `target_user.is_admin` and `not is_owner`, `core/entities/page.py:L267-277`) — NO `Rename`, NO `Description` edit, NO `Document` toolbar, NO `Tasks` quick-add/chip editing, NO `Files` upload/delete, NO `Notes` composer, NO `User settings`.

### 2B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **Header Inline Edits (`views/page.ts:L319-519`):**
  - `Page actions -> Rename` opens `[data-role="rename-form"]`; `Enter`/blur sends `PATCH /pages/<key>/patch` (`schema_id="name"`) and updates `[data-role="title"]`, `document.title`, and `PageInfo` metadata (`_syncPageMetadata`); `Esc` cancels without mutation.
  - Clicking description or `Page actions -> Edit description` opens auto-sizing `<form data-role="description-editor">`; `Remove` clears, `Cancel`/`Esc` discards, `Save`/`Ctrl+Enter` patches `description`.
- [ ] **Page Photo Flows (`pages/photo.html`, `pagePhoto.ts`, `views/page.ts:L521-648`):**
  - Desktop on `page_all_fields_empty`: clicking `Upload image` opens `#photo` side-by-side (`secondaryCard`) with dropzone (`paste` option in upload menu when empty); dropping/selecting an image uploads to `/assets/<key>/add-page-image`, updates `#photo`, reveals `Hide image` & `Image` menu (`Replace`, `Paste`, `Remove`), and removes/disables empty dropzone.
  - Clicking `Image -> Remove` triggers `DELETE /assets/<key>/remove-page-image`, switches `#layout` back cleanly and clears image on both Desktop & Mobile (auto-returning Mobile to `info` tab, `views/page.ts:L657`).
- [ ] **Page Info — All 17 Form Field Types (`pageInfo.ts`, `seed_review_fixtures.py:L38-90`):**
  - On `page_all_fields_empty` & `page_all_fields_populated`: edit `Short Text`, `Phone Number` (`tel`), `Quantity` (`number`), `Contact Email` (`email`), `Effective Date` (DatePicker popover: `Today`, month/year switcher, arrow keys, `Clear`, `datePicker.ts`), `Check-in Time` (`time`), `External Website` (URL + optional title), `Related Internal Page` (FacetsBox `index="internal"`), `Site Address` (LocationBox + unit input `Apt, suite, unit`), `Detailed Notes` (textarea), `Quick Reference` (Bookmark URL + title + 3 replace checkboxes: image/description/name, `bookmark.ts:L105-125`), `Requires Follow-Up` checkbox toggling visibility of `Follow-Up Reason (Conditional)` (`renderer.ts:L209-237`), `Priority Tier` radios, `Region` single SelectBox, `Tags` multi-chip SelectBox, and `Line Items` embedded `TableElement` (`Add row` -> inline subform -> `Add Row`/`Save Changes`, hover/focus/tap row actions `Move row up`, `Move row down`, `Edit row`, `Delete row`, `table.ts:L31-37,L503-695`).
  - Changing `Attached Form` triggers `GET /pages/<key>/update?form=<id>`, swaps schema cleanly (`pageInfo.ts:L266-326`), and preserves dirty warning before/on save.
- [ ] **TipTap Collaborative Document (`editor/*`):**
  - Formatting toggles (`Bold`, `Italic`, `Style -> Font Family / Text Color / Underline / Strikethrough / Inline Code / Superscript / Subscript / Clear Format`, `Headings -> H1/H2/H3/Paragraph`, `Lists -> Bullet / Ordered / Task List` checkboxes, `Align -> Left/Center/Right/Justify`, `Insert -> Horizontal Rule / Code Block / Blockquote`).
  - `Insert -> Table` dynamically swaps menu items (`Insert Table` hidden inside table; `Toggle Header Row`, `Add Row Above/Below`, `Add Column Left/Right`, `Delete Row/Column/Table` shown only when cursor is inside a table, `options/menuItems.ts:L129-145`).
  - `Insert -> Link` (or `Ctrl/Cmd+K`) opens `AddLink` form highlighting selected text (`SelectionHighlight`), accepts URLs/domains/search results (`/l/search-index`), and clicking links opens `LinkPopover` (`Open`/`Edit`/`Remove`, `extensions/link.ts`); `@` opens `MentionSuggestions` (`arrow` navigation + `Enter` inserts `LagniappeMention` chip unless restricted).
  - `Insert -> Image` (upload / paste -> `setImage` alignment `left/center/right`, float `left/right`, width `-10%/+10%` toolbar appears on image click, `toolbar.ts:L206-215`, `options/setImage.ts`), `Insert -> YouTube Video` (`addYouTube`), `Toggle Focus` fullscreen (`data-fullscreen="true"`, `options/toolbarButtons.ts:L95-108`), plain-text Markdown paste opens `MarkdownPastePrompt` (`Convert` / `Keep as text`, `options/markdownPaste.ts`), and `History` dropdown (`Pin Version`, unpinned/pinned preview -> `Back to current` or `Restore this version`, `Clear Unpinned Versions` delete modal, `versions.ts`, `documentHistory.ts`, `delete/document_history.html`). Notice save status (`Unsaved` -> `Saving…` -> `Saved`, `toolbar.ts:L370-417`).
- [ ] **Page Tasks (`pageTaskList.ts`, `taskChips.ts`, `dueDate.ts`, `taskForm.ts`):**
  - Quick-add input (`Add` disabled when empty, `Submit` prepends new task row with tray open and clears input, `pageTaskList.ts:L113-184`).
  - Double-clicking task title or `Task actions -> Rename` opens inline rename (`taskChips.ts:L817-903`).
  - Clicking `+` / task row opens chip tray (`Description`, `Schedule`, `Form`, `Project`, `Assignee`, `File`), opening inline drawer for each (`TaskUpload` auto-uploads & renders saved attachments with per-file trash button; `DueDate` drawer tests `Doesn't repeat`, `After completion` interval+unit, `On a schedule` -> `Daily`/`Weekly` days without AI modes).
  - `Task actions -> Move to Page` opens `TaskMove` (`Move to Page` FacetsBox) and reloads on valid move (`tasks/main.py:L146-165`); `TaskForm` edits all 16 `TASK_ALL_FIELDS_SCHEMA` types including `Step Checklist` (`TodoElement` add/rename/check/remove/Done, `todo.ts`), `Escalation Needed` showing both `Escalation Summary` and `Inspection Status` banner (`StatusElement`), `Measurements` embedded table, `Standard Operating Procedure` sanitized `HtmlElement`, and `Sign-Off Signature` canvas pad draw + reset (`signature.ts`), updating `save-toggle` to `Save` (`dirty`) -> `Saving…` -> `Saved`; checking `complete-toggle` validates & moves row to `Completed Tasks` (`Task.updated` `L113-130`).
- [ ] **Files & Notes (`files_tab`, `notes_section`, `CreateNote`):**
  - `Upload` opens `FileUpload` dropzone + `Further Processing` (`Edit File Name` auto-filled & disabled when >1 file selected, `Extract text (OCR)`, `Add file text to search index` when extracted/text; NO `Summarize` checkboxes for `AI=ASK`, `uploadFile.ts:L26-28`, `upload.ts:L162-181`).
  - `CreateNote` (`Add note` menu item or button): `Add photo` previews thumbnail + `Remove`, toggles `Show for everyone` / `Only I can see this`, submits & prepends note; per-note trash button appears only on author's own notes (`notes.html:L108`) -> opens `delete/note.html` (`Cancel` focused).
- [ ] *(Mobile `390×844`)* Quick-add task, chip drawers (`Schedule` DatePicker & segmented repeat bars), TipTap toolbar wrap/dropdown portals (`max-w-[calc(100vw-0.625rem)]`), `FileUpload`, and `CreateNote` fit within viewport without horizontal overflow.

### 2C. Consistency, Visual Polish & A11y
- [ ] Unsaved dirty markers (`Save` on tasks, `Unsaved` on Document, `lp-edited-marker` on forms), spinner states, and error banners announce cleanly (`aria-live="polite"`, `role="status"`).
- [ ] Zero broken icons or clipped form controls across all 17 Page and 16 Task field types at Desktop and Mobile viewports.

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Standard Pages (`page_all_fields_populated`, `page_all_fields_empty`, `page_disposable`) — Newly unlocked Create / Publish / Delete / AI-Create controls that MUST appear:**
  - `Page actions -> Delete` (`pages/page.html:L58`: `page.allowed(Action.DELETE)` = `True` since `models=CREATE` implies `DELETE`; opens `delete/page.html`).
  - `Document` sub-toggle `Publishing` (`lp-show="document:DocumentSettings"`, `pages/page.html:L133`: `Action.CREATE` implies `Action.PUBLISH`)!
  - `Task actions -> Combine with Task` and `Delete` (`pages/tasks.html:L79,L160-165`: `t.allowed(Action.DELETE)` = `True`).
  - **All `AI.CREATE` controls (`current_user.access(AI.CREATE) == True`):**
    - `PageInfo` & `TaskForm` `[data-role="autofill"]` panel (`Autofill Context` upload + instructions + `Autofill Form` submit, `pages/info.html:L354`, `pages/tasks.html:L253`, `elements/autofill.ts`).
    - `Photo` `Generate image` button (`pages/photo.html:L19`) and `Generate` item inside `Image` menu (`L75`).
    - `CollaborativeDocument` `Insert -> Generate Text` (`options/generateText.ts`) + `Insert -> Image -> upload menu -> Generate` (`options/addImage.ts:L45,L60`).
    - `Task` `DueDate` schedule drawer includes `Periodically` repeat pill + `Monthly` / `Yearly` schedule modes (`dueDate.ts:L182,L559,L799`) with `"Parsed by AI when you save."` hints.
    - `FileUpload` `Further Processing` includes `Summarize file content` and nested `Add file summary to search index` (`uploadFile.ts:L27`, `upload.ts:L162-181`). *(Only pre-file upload form inspected; `Further Processing` activates in `onFileAttached`.)*
- [ ] **Controls that MUST NOT appear (`is_admin=False`):**
  - `Info` `Restrictions` (`PagePermissions`) sub-toggle (`pages/page.html:L122`: `Resource.USER.allowed(Action.PERMISSIONS)` = `False`).
  - `User settings` sub-toggle on OTHER users' Pages (`pages/page.html:L19,L112`: `is_own_page=False` and `view_permissions=False`).
  - Any `Page` or `User` edit/delete controls on `admin` or `owner` User Pages (`core/entities/page.py:L267-277`).
- [ ] **User Pages Own-vs-Other Matrix (`creator`):**
  - **Own User Page (`creator`):** `can_edit_page=True`, `can_rename_page=True`, `page.allowed(DELETE)=True` (`Delete` appears in `Page actions`), `page.allowed(PUBLISH)=True` (`Publishing` appears in Document sub-toggles), `Settings` sub-toggle (`Name`, readonly `Email`, `Notification Email Mode`, `Automatic plan execution`, `External agent API`) + all `AI.CREATE` tools (`Generate Text`, `Generate image`, `Autofill`, `Periodic/Monthly/Yearly`). NO `User Group(s)`, NO `AI Access`, NO `User Page` (Remove/Reassign), NO `Restrict Access`, NO `Allow managed users to`.
  - **Other Non-Admin User Pages (`viewer`, `editor`):** `can_edit_page=True`, `can_rename_page=True`, `page.allowed(DELETE)=True`, `page.allowed(PUBLISH)=True`, all `AI.CREATE` tools visible; NO `User settings` (`view_permissions=False`).
  - **Admin & Owner User Pages (`admin`, `owner`):** Strictly **Read-Only** (`page.py:L267-277`) — NO edit/create/delete/publish/AI controls or `User settings`.

### 3B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **`DocumentSettings` (`Publishing`, `documentSettings.ts:L34-323`):**
  - Switching `Private` vs `Public` shows/updates public URL (`This page is public. It can be viewed at this URL: <a href="/pages/public/...">`); toggling `Allow this page to appear in search results`, entering `Public title (optional)` (max 120), `Public description (optional)` (max 300), selecting `Public directory category` (defaults to `Public Pages`, only shows attached page categories, `documentSettings.ts:L180-211`), `Public directory order (optional)` (1-9999), and choosing `Sharing preview image` when `previewImages.length > 0` (`L247-293`), saving (`PUT /pages/<key>/visibility`), and verifying `page_public` renders updated state; `Close` returns to `CollaborativeDocument`. *(Public URL `/pages/public/944e99cf` 404 tracked in `[PUB-CREATOR-01]`.)*
- [ ] **Delete Modals (`delete/page.html`, `delete/task.html`):**
  - On `page_disposable` (NOT populated pages!) and `disposable` task (`fixtures.json:L53,L92-95`): opening `Delete` loads confirmation modal, focuses neutral `Cancel` button (`REVIEW_GUIDE.md`), verifies page delete warning wording (`It will be removed from every category you can edit. If no categories remain, the page and all of its tasks and files will be deleted.`, `delete/page.html:L8-11`) and task delete warning (`Are you sure you want to delete this task? This will also delete all attached files.`, `delete/task.html:L8-10`). Wait to verify actual deletion only on `disposable` fixtures if safe or inspect modal/cancel flow cleanly.
- [ ] **`TaskCombine` (`pages/tasks.html:L331-363`, `taskSettings.ts:L221-230`, `views/base/task.ts:L10-31`):**
  - `Task actions -> Combine with Task` fetches `GET /tasks/<key>/combine?page=<page_key>` dynamically; shows compatible tasks checkboxes + `Combine Tasks` submit, OR empty message `"No compatible tasks are available."` (`pages/tasks.html:L360`).
- [ ] **AI Generate & Autofill UI Open/Cancel Flows (non-destructive UI checks + live check if AI configured):**
  - Clicking `Autofill` button toggles `Autofill Context` dropzone + instruction textarea (`autofill.ts:L72-104`), switching submit button to `Autofill Form`; `Cancel` closes subform cleanly.
  - Clicking `Generate image` on `Photo` (`pagePhoto.ts:L279-301`) opens generate prompt panel (`data-role="cancel"` restores previous photo panel state and returns focus, `views/page.ts:L633-648`); Mobile (`390×844`) auto-switches to `#photo` tab and returns to `#info` on cancel (`L638`).
  - Document `Insert -> Generate Text` opens inline prompt + `Insert Mode` radios (`Append`, `Replace entire document`, `Prepend`, `Add as quote at top`, `Insert at cursor position`, `Replace selected text`, `options/generateText.ts:L151-158`), defaulting to `Replace selected text` with highlight range when editor text is selected (`L74-102`).

### 3C. Consistency, Visual Polish & A11y
- [ ] Delete confirmation modals trap focus cleanly, focus `Cancel` on open, and restore focus to trigger on `Esc`/`Cancel`.
- [ ] `Publishing`, `Autofill`, `Combine with Task`, and `Generate Text` forms use consistent spacing, `kind` accent tokens (`page` vs `task` vs `default`), and fit `390×844` mobile without horizontal overflow.

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **Standard Pages (`page_all_fields_populated`, `page_all_fields_empty`, `page_public`):**
  - Everything from `Creator`, PLUS `Info` sub-toggle `Restrictions` (`lp-show="info:PagePermissions"`, `pages/page.html:L122-132`, `pages/info.html:L6-25,L372`: `Resource.USER.allowed(Action.PERMISSIONS)` = `True`).
  - On `PagePermissions` (`pages/restrictions.html`, `forms/access_restrictions.html`, `forms/controls/accessRestrictions.ts`): renders `visible_to` restriction badges (when page/form restricted + `combined-restrictions-note` when both page & form have distinct groups, `pages/restrictions.html:L39-50`), `Restrict Access` card with `Administrators only` (`name="admin"`), `Page groups` FacetsBox (`restriction-group`), removable group chips (`remove-restriction`), and `Save Restrictions` submit button.
- [ ] **User Pages Own-vs-Other Matrix (`admin`):**
  - **Non-Admin User Pages (`viewer`, `editor`, `creator`):**
    - `can_edit_page=True`, `can_rename_page=True`, `page.allowed(DELETE)=True`, `page.allowed(PUBLISH)=True`.
    - `Info` sub-toggle shows **`User settings`** (`pages/page.html:L112-121`; note `Restrictions` sub-toggle hidden when `page.user` exists because `UserSettings` embeds `restrictions.visible_to` & `restrictions.restrict_access`, `pages/info.html:L56-59,L372`).
    - Inside `UserSettings` (`pages/info.html:L27-248`, `userSettings.ts:L382-487`): shows `Page restrictions` + `Restrict Access`, `Settings` card with editable `Name`, editable `Email` (`can_manage_user and not is_own_page and not page.user.is_owner`, `L39,L76`), editable `User Group(s)` FacetsBox (`L206-218`), `AI Access` radios (`None`, `Ask`, `Create`, `userSettings.ts:L310-329`), `User Page` fieldset (`Remove user from page` checkbox + `Reassign Page` FacetsBox, `L219-247`), and `Update User Settings` submit button. Must NOT show `Email Notifications`, `Automatic plan execution`, `External agent API` (`is_own_page=False`), or `Allow managed users to` (`is_owner_viewer=False`).
  - **Own Admin User Page (`fixtures.json` `admin.user_page_url`):**
    - `can_edit_page=True`, `Info`/`Document`/`Tasks`/`Files`/`Notes` editable, `Settings` toggle appears (`is_own_page=True`).
    - **Must NOT appear on Own Admin User Page:** `Page actions -> Rename` (`can_rename_page=False`, `pages/page.html:L21`), `Page actions -> Delete` (`page.py:L267-277`), `Document -> Publishing` (`page.py:L267-277`), `Restrict Access` (`not is_own_page` false), `User Group(s)`, `AI Access`, `User Page` (`can_manage_user=False`), or `Allow managed users to` (`is_owner_viewer=False`); `Name` and `Email` inside `UserSettings` are **readonly** (`pages/info.html:L29,L76`, `userSettings.ts:L287-297`).
    - **Must appear inside Own Admin `UserSettings`:** `Email Notifications` (`L82`), `Automatic plan execution` (`L83-103`, if site-enabled), `External agent API` (`L104-191`, if enabled), `Update User Settings` submit.
  - **Owner User Page (`fixtures.json` `owner.user_page_url`, or another Admin's User Page):**
    - `[lp-view]` has `data-readonly="true"`, `can_edit_page=False`, `can_rename_page=False`, `page.allowed(DELETE)=False`, `page.allowed(PUBLISH)=False` (`page.py:L267-277`).
    - `User settings` toggle DOES appear (`view_permissions=True`, `pages/page.html:L18-19,L112`), opening readonly `UserSettings`: `Name` & `Email` readonly, NO `User Group(s)` / `AI Access` / `User Page` / `Update User Settings` submit button (`forms/controller.ts:L137`).
    - **Audit flag (`pages/info.html:L56-59` vs `accessRestrictions.ts:L29`):** `Restrict Access` block renders inside `UserSettings` because `view_permissions and not is_own_page` is `True`, even though the form is readonly (no submit button, and `PUT /pages/<key>/update` rejects `restrictions=true` with 403, `pages/main.py:L308-309,L335-338`) — check whether its checkboxes/inputs look misleadingly interactive! *(Confirmed: `Restrict Access` inputs remain enabled with no Save button, see `[PAGE-ADMIN-01]`.)*

### 4B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **`PagePermissions` (`Restrictions` tab panel, `accessRestrictions.ts:L48-112`):**
  - Checking `Administrators only` (`name="admin"`) clears `restricted-group-list` and clears group FacetsBox; adding a group unchecks `Administrators only` and appends a group chip row with working `x` (`remove-restriction`) button; saving updates `[data-role="visible-to"]` badges (`PUT /pages/<key>/view-access`, `pages/main.py:L739-754`).
- [ ] **Admin `UserSettings` on Managed Non-Admin User Page (`viewer` or `creator`):**
  - Testing `User Group(s)` multi-select, `AI Access` radio switch, `Email` edit, and verifying `Remove user from page` checkbox clears `Reassign Page` FacetsBox (`userSettings.ts:L257-271`) without breaking `Name` / `Update User Settings` submit. (Avoid mutating seeded review personas destructively or restore immediately after check.)
- [ ] *(Mobile `390×844`)* `Restrictions` / `User settings` action button displays icon-only label (`hidden sm:inline` hides text on `< 640px`, `pages/page.html:L120,L130,L141,L152`) cleanly alongside header close/help controls without wrapping awkwardly.

### 4C. Consistency, Visual Polish & A11y
- [ ] `PagePermissions` and `UserSettings` cards share consistent `outline-user-default` styling, clear `Administrators only` / `Page groups` focus outlines, and clean mobile padding (`mt-4 sm:mt-0`).

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **Standard Pages & Non-Admin User Pages:** Inherits all `Admin` capabilities cleanly (`page.allowed(ALL) == True`).
- [ ] **Other Admin User Page (`fixtures.json` `admin.user_page_url`) — Owner-only unlock (`page.py:L267-277`, `pages/page.html:L21`, `pages/info.html:L28-39`):**
  - Unlike `review-admin`, `Owner` viewing `admin`'s User Page gets `can_edit_page=True`, `can_rename_page=True` (`Rename` in `Page actions`), `Delete` in `Page actions`, `Document -> Publishing`, AND full editable `User settings`: editable `Name`, editable `Email` (`not is_own_page and not page.user.is_owner`, `L39`), `User Group(s)`, `AI Access`, `User Page` (`Remove user from page` / `Reassign Page`), `Restrict Access`, and `Update User Settings` submit.
- [ ] **Own Owner User Page (`fixtures.json` `owner.user_page_url`) — Owner-only controls (`pages/info.html:L28-51,L205,L249-277`):**
  - `can_rename_page=True` (`Rename` in `Page actions`), `can_edit_name=True` (editable `Name` in `Settings`), `Email` remains **`readonly`** (`not is_own_page and not page.user.is_owner` is `False`, plus backend `page.py:L457`: `The primary Owner email cannot be changed.`).
  - `AI Access` radios (`can_edit_ai=True`, `L41`, `userSettings.ts:L310-329`) ARE visible on Owner's own page, while `User Group(s)` and `User Page` (`Remove user` / `Reassign Page`) are hidden (`can_manage_user and not is_owner_page` = `False`, `L205`).
  - **Owner-only section (`[data-role="owner-inbound"]`, `pages/info.html:L249-277`):** `Allow managed users to` fieldset with checkboxes `Send messages and mention me` (`allow_messages_and_mentions`) and `Assign tasks to me` (`allow_task_assignments`).
  - `Email Notifications`, `Automatic plan execution`, `External agent API` (`Manage AI connections` link + `Generate API key` / `Regenerate API key` / `Revoke API key`, `userSettings.ts:L47-227`), `Document -> Publishing`, and `Page actions -> Delete` all render.

### 5B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **Owner `UserSettings` & `External agent API` (`userSettings.ts:L47-227`, `users/api_key.py:L61-87`):**
  - `GET /users/me/api-key` replaces `"Loading API key status..."` with `"No active API key."` or `"<prefix> — expires <date>"`.
  - Issuing (`Generate API key` / `Regenerate API key` modal confirm) shows `[data-role="api-key-secret"]` one-time shell with working `Copy` button; `Revoke API key` opens confirmation modal (`max-w-sm`, neutral `Cancel` focused? Wait: `userSettings.ts:L181` focuses `confirm.focus()` vs `REVIEW_GUIDE.md` — check focus behavior on `api-key-confirmation-template` modal!). *(Generate/Revoke lifecycle verified end-to-end; exact modal initial focus ring not separately recorded.)*
  - Toggling `Send messages and mention me` / `Assign tasks to me` + submitting updates `owner_inbound` flags (`userSettings.ts:L472-482`).
- [ ] *(Mobile `390×844`)* Owner `UserSettings` (`Allow managed users to`, `External agent API` code shell + `Copy`, `Email Notifications`, `Automatic plan execution`) fits `390px` width cleanly without horizontal overflow.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Standard Pages (`page_all_fields_populated`, `page_all_fields_empty`, `page_public`), Admin User Page (`admin`), and Owner's Own Page (`owner`) across Desktop `1280×800` and Mobile `390×844`.
