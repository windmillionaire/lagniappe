# Home — Code-First Inspection Checklist

- **Slug:** `home`
- **Routes:** `/`, `/l/get/<kind>`, `/l/activity`, `/l/notifications`, `/l/activity/notes`, `/l/activity/<key>`, `/l/toggle-star/<key>`, `lagniappe/web/routes/home/main.py` *(Note: `/home` is not a registered route; `home/directory.html` has no live route/section binding in `lagniappe/core/entities/home.py`)*
- **Templates:** `home/home.html, home/starred.html, home/categories.html, home/projects.html, home/pages.html, home/tasks.html, home/notes.html, home/directory.html, home/tools.html` + shared chrome (`layouts/base.html`, `nav.html`, `notifications.html`, `notes.html`, `controls.html`, `common.html`, `badge.html`, `delete/executed_reports.html`)
- **TypeScript Modules:** `src/script/views/home.ts, src/script/widgets/home/activity.ts, src/script/widgets/home/lists.ts, src/script/widgets/home/tasks.ts, src/script/widgets/note.ts, src/script/widgets/tools.ts, src/script/widgets/pageInfo.ts, src/script/widgets/category.ts, src/script/widgets/projectInfo.ts, src/script/widgets/taskSettings.ts, src/script/elements/nav.ts, src/script/elements/notifications.ts, src/script/elements/combobox/search.ts, src/script/elements/messageComposer.ts, src/script/main.ts`
- **Fixture URLs:**
  - Home: `http://127.0.0.1:5050/`
  - Category (All Fields): `http://127.0.0.1:5050/categories/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIDEw_HlCgw`
  - Project (Review): `http://127.0.0.1:5050/projects/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgIC4_fDUCQw`
  - Page (All Fields Populated): `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICY-c7BCQw`
  - Page (All Fields Empty): `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICU__XuCAw`
  - Viewer User Page: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY6oD4CQw`
  - Editor User Page: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE-MD8Cww`
  - Creator User Page: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE_-7jCAw`
  - Admin User Page: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICkt4_9Cgw`
  - Owner User Page: `http://127.0.0.1:5050/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICYpteACgw`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Real inbound email submissions to `CONFIG.AI_EMAIL_PUBLIC.addresses.ai` (`home/tools.html:L23-38`) and webhook processing
> - [ ] Production Service Worker response caching, ETag `304` revalidation across App Engine instances, and upstream-unavailable banner (`layouts/base.html:L79-93`, `src/script/shared/upstreamUnavailable.ts`) triggered by real 502/503/504 responses
> - [ ] Real live Gemini/AI report execution and email/notification fanout on deployed GCP Cloud Tasks / Datastore

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **`#tools` (`Plans & Reports`) visible when `AI=NONE`:** `home/home.html:L68` gates `#tools` on `CONFIG.AI_ENABLED and not current_user.is_public` (NOT `current_user.access(AI.ASK)`!). Consequently, `review-viewer` (`AI=NONE`) STILL sees the `#tools` accordion toggle (`Plans & Reports`), only hiding the `+` `Create a Plan` trigger and form (`home/home.html:L95-106`). Also unlike `HomePageList`/`HomeProjectList`/`HomeCategoryList`, `ToolReportList.postreconcile()` (`src/script/widgets/home/lists.ts:L339-343`) does NOT disable `_listToggle` when `itemCount === 0` — it adds a `0` badge yet leaves the accordion clickable to reveal `Active 0 / Executed 0 / Answers 0` filter pills and empty message.
> - [ ] **`home/directory.html` is orphaned/superseded:** `home/directory.html` (`DirectoryList`) is mapped in `manifest.json` and `views/home.ts:L25`, and referenced in a comment (`lagniappe/web/responses.py:L709`), but `home/home.html` no longer renders it (workspace links moved into `nav.html` `nav_menu()`), and `Home._get_properties()` (`lagniappe/core/entities/home.py:L32-43`) + `responses.home_section()` (`responses.py:L785-805`) have no `"directory"` handler.
> - [ ] **`Users` link in `nav_menu()` visible to `viewer`:** `nav.html:L174` gates `Users` on `Resource.USERS.allowed(Action.RESTRICTED)`. In `lagniappe/core/definitions/permissions.py:L25-26`, `Action.RESTRICTED` (1) < `Action.VIEW` (2), so `viewer` (`users=VIEW`) sees `Users` in the top-left workspace menu (`nav_menu()`).
> - [ ] **`Message a user` in Notifications popover for `viewer`:** `notifications.html:L65` gates `Message a user` on `can_message` (`lagniappe/core/tools/collaboration.py:L24-29`, `user_restrictions.py:L441-465`), which is `True` whenever `users >= VIEW` or the user belongs to a group or owner allows messages — so all 5 review personas see `Message a user` inside Notifications.
> - [ ] **Home `Tasks` count vs. visible window:** `TaskList.list` (`lagniappe/core/properties/home.py:L136`) loads `due_tasks` (near-term due window), whereas `TaskList.count` (`home.py:L159`) returns `database_get.user_task_count(user.page)` (shown on `My Page` `[data-role='user-task-count']`), while `#tasks [data-role='task-count']` shows the count of near-term due tasks in `HomeTaskList` (`tasks.ts:L534-543`). Creating an unscheduled or >7-day personal task triggers `result.removed == True` and renders the inline `[data-role="task-feedback"]` banner (`“...” saved to My Page (unscheduled / scheduled beyond this week)`) with a `View on My Page` link (`home/home.html:L247-263`, `tasks.ts:L385-395`).
> - [ ] **`Note` visibility radio gate on Home:** `notes.html:L80` passes `surface != "home" or Resource.SITE.allowed(Action.EDIT)` to `visibility_selector()`, so on Home ONLY `admin` and `owner` see `Show for everyone` vs. `Only I can see this` (`viewer`, `editor`, `creator` see ONLY `Only I can see this` in a 1-column fieldset).
> - [ ] **Home section persistence & `localStorage`:** `views/home.ts:L64-135` restores open sections per user (`home-open-sections:${user}`); default for a fresh browser session is `["tasks"]` plus `"starred"` if `starredCount > 0`. Sections with 0 items are NOT restored open (except `"tools"` at `views/home.ts:L119`).
> - [ ] **Note deletion vs. Notification deletion in Home Activity:** `HomeActivityList.deleteActivity()` (`activity.ts:L78`) skips server deletion if `item.dataset.kind === "note"` unless it is an `offline:` pending note (`activity.ts:L69-77`), while server-rendered notes show `controls.delete` only if `note.allowed(Action.DELETE)` (`notes.html:L108`). Wait: `activity.ts:L78` returns early when `item.dataset.kind === "note"` because persisted notes use `DeleteModal` (`[lp-delete]`), whereas offline notes use `[data-action="delete-activity"]` (`activity.ts:L142`).

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] **Top Navbar (`nav.html:L111-309`):**
  - **Must appear:** Brand/nav-menu trigger (`[data-role="nav-menu-trigger"]`, `nav.html:L113-126`, `not public and current_user.is_authenticated` at `L235`); inside `[data-role="nav-menu-panel"]`: `Home` (`L132`), `My Page` (`L139`, `current_user.page`), `Messages` (`L149`, `not current_user.is_public`), `Active Tasks` (`L158`), `Forms` (`L165`, `Resource.FORMS.allowed(Action.VIEW)`), `Users` (`L174`, `Resource.USERS.allowed(Action.RESTRICTED)` since `VIEW >= RESTRICTED`), `Manual` (`L201`), `Account Settings` (`L209`), and `Sign out` (`L218`). Right-side navbar renders Search combobox (`form[lp-search]`, `L249`), hidden offline indicator (`[data-role="offline"][data-visible="false"]`, `L276`), and Notifications bell/badge (`button[data-role="notifications"]`, `L284`).
  - **Must NOT appear:** `Analytics` (`nav.html:L183`, requires `(CONFIG.ANALYTICS or CONFIG.AI_OBSERVABILITY) and Resource.SITE.allowed(Action.EDIT)`) and `Admin` (`nav.html:L192`, requires `Resource.SITE.allowed(Action.EDIT)`). Also no AI trigger exists in `nav.html`.
- [ ] **Notifications Popover (`notifications.html:L64-88`, `src/script/elements/notifications.ts:L160-249`):**
  - **Must appear:** `Message a user` button (`notifications.html:L65`, `can_message=True` because `viewer` has `users=VIEW` in `user_restrictions.py:L443`); unread messages aggregate link if `unread_message_count > 0` (`L51`); `No unread notifications` empty state (`notifications.ts:L168-177`) if no ordinary notifications exist; `Clear all notifications` only when ordinary notifications exist (`notifications.ts:L217-221`).
- [ ] **Home Left Column — Workspace Collections (`home/home.html:L117-358`):**
  - **Must appear:** Section accordion toggles for `Pages` (`L127`), `Notes` (`L187`) + personal `+` `Add note` button (`L205-210`, unconditionally shown to authenticated users), `Tasks` (`L223`) + personal `+` `Create task` button (`L239-244`, unconditionally shown for personal tasks on `current_user.page`), `Projects` (`L280`), and `Categories` (`L322`).
  - **Must NOT appear:** `+` `Create page` button & `CreatePage` form (`home/home.html:L145-154`, gated by `can_create_pages = current_user.properties.restrictions.category_edit_restrictions`, empty `[]` for `viewer` in `user_restrictions.py:L466-474`); `+` `Create project` button & `CreateProject` form (`home/home.html:L298-307`, gated by `Resource.PROJECT.allowed(Action.CREATE)`); `+` `Create category` button & `CreateCategory` form (`home/home.html:L340-349`, gated by `Resource.CATEGORY.allowed(Action.CREATE)`).
  - **Must NOT appear inside Notes composer (`notes.html:L3-32,L80`):** `Show for everyone` radio option (`surface != "home" or Resource.SITE.allowed(Action.EDIT)` is `False` for `viewer`, leaving only `Only I can see this`).
- [ ] **Home Right Column — Personal & Tools (`home/home.html:L15-115`):**
  - **Must appear:** `My Page` link (`L17-26`), `Starred` accordion (`L27-58`) with `[data-role="starred-count"]`, `Manual` link (`L59-67`), and `#tools` (`Plans & Reports`) accordion toggle (`L68-94`, gated ONLY by `CONFIG.AI_ENABLED and not current_user.is_public` when `CONFIG.AI_ENABLED=True`).
  - **Must NOT appear:** `+` `Create a Plan` button and `CreateToolReport` form (`home/home.html:L95-106`, gated by `current_user.access(AI.ASK)` which is `False` for `AI=NONE`).
- [ ] **Home Task Items (`home/tasks.html:L56-98`):**
  - **Must appear:** Personal tasks on `viewer`'s own page (where `viewer` has `EDIT`) show completion checkbox (`L70-79`) and snooze button (`L82-90`), whereas read-only assigned/shared tasks where `t.allowed(Action.EDIT)` is `False` must NOT render `[data-role="complete"]` (`L70`) or `[data-role="change-due-date"]` (`L82`).

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] **Top Navbar & Workspace Menu (`nav.html`, `src/script/main.ts:L396-472`, `src/script/elements/combobox/search.ts`):**
  - *(Desktop & Mobile)* Clicking `[data-role="nav-menu-trigger"]` toggles `aria-expanded`, rotates chevron (`group-aria-expanded/navmenu:rotate-180`), and opens `[data-role="nav-menu-panel"]` (`w-60`). ArrowUp/ArrowDown/Home/End move focus across `[role="menuitem"]`; `Escape` or outside click closes and returns focus to trigger (`main.ts:L435-471`).
  - *(Desktop & Mobile)* Search input (`w-48 sm:w-64`): focusing opens recent search results (`results.ts:L218-233`); typing `> 1` chars queries `/l/search` (`search.ts:L61`); typing shows `[data-role="search-clear"]` (`data-visible="true"`); clicking Clear empties input, resets `data-visible="false"`, focuses input (`search.ts:L49-56`); pressing `Enter` navigates to `/search?q=...`.
  - *(Desktop & Mobile)* Clicking Notifications badge (`button[data-role="notifications"]`) opens `[role="dialog"]` (`w-80 max-w-[calc(100vw-1rem)] sm:w-96`, `notifications.ts:L79,L94`). Clicking `Message a user` opens `MessageComposer` modal (`#modal[data-role="message-composer"]`, `messageComposer.ts:L81-118`) with `Close` button, recipient `FacetsBox` (`data-permission="message"`), textarea (`maxlength="1000"`), and `Send` submit button. Clicking per-item trashcan deletes only that notification; clicking `Clear all notifications` clears ordinary notifications without closing open menu.
  - *(Desktop & Mobile)* Clicking `Sign out` (`[data-action="logout"]`) POSTs to `/users/logout` (`logout.ts:L12-34`).
- [ ] **Home Accordion Lists & Empty/Disabled States (`views/home.ts`, `lists.ts`, `home/home.html`):**
  - *(Desktop & Mobile)* Default layout: 2 columns on `md:` (`grid-cols-1 md:grid-cols-2`, `styles.yaml:L785`), stacked 1 column on Mobile (`390×844`).
  - *(Desktop & Mobile)* `HomeTaskList` starts `aria-busy="true" disabled` with `...` count (`home/home.html:L226-236`) and unlocks once prefetched (`tasks.ts:L428-431`). When populated, tasks group under client-computed date headers (`Today`, `Tomorrow`, `Yesterday`, or formatted date, `tasks.ts:L57-72,L510-532`), show `(skipped once/twice/N times)` when `times_skipped > 0` (`home/tasks.html:L46-54`), and support clicking snooze (`[data-role="change-due-date"]`) on editable tasks to open `_postponeMenu` (`Tomorrow`, `This Week…` except Sunday, `Next Week…`, `No Due Date`, with `Back` submenu navigation, `tasks.ts:L103-239`).
  - *(Desktop & Mobile)* Clicking `Pages`, `Projects`, `Categories`, `Starred`, or `Plans & Reports` triggers lazy fetch (`lp-load` -> `/l/get/<kind>`), displays inline loading spinner (`group-data-[loading=true]/list-toggle:flex`), then renders items or disables empty toggles (`LoadedHomeList._syncUnavailableToggle()` disables `Pages`/`Projects`/`Categories` when `itemCount === 0 && !ifEmpty`, showing `0` in `[data-indicator]`, `lists.ts:L93-103`). `Starred` disables & dims (`opacity-50 pointer-events-none`) when `starredCount === 0` (`views/home.ts:L279-283`).
  - *(Desktop & Mobile)* Clicking a star toggle (`[lp-control="star"]`) on a Page/Project/Category/Starred item PATCHes `/l/toggle-star/<key>`, updates `[data-role="starred-count"]`, and refreshes `StarredList` (`views/home.ts:L400-436`). Clicking unavailable/missing starred item's star unstars cleanly (`home/main.py:L189-192`).
  - *(Desktop & Mobile)* Pagination (`First page` `[lp-control="previous"]` and `Next page` `[lp-control="next"]`) works on `Pages`, `Projects`, `Categories`, `Starred`, and `Plans & Reports` when >1 page exists.
- [ ] **Personal Note Composer (`notes.html:L34-85`, `home/notes.html`, `src/script/widgets/note.ts`, `activity.ts`):**
  - *(Desktop & Mobile)* Clicking `+` (`notes:CreateNote`) opens `#notes` composer (`New Note`, `Close`, textarea `Write a note...`, `Add photo` button, hidden photo preview row `[data-role="photo-selection"]`, single visibility radio `Only I can see this`, `Add Note` submit). Submitting empty note without photo returns inline error (`Add a note before saving.`, `home/main.py:L128-129`). Attaching an image reveals thumbnail preview, filename, and `Remove` button (`note.ts:L56-81`). Created notes prepend into `HomeActivityList` (`home/notes.html`), replacing empty state `No notes yet — use + to add a quick note.`; deleting a personal note opens `DeleteModal` with `Cancel` focused.
- [ ] **Personal Task Composer (`home/tasks.html:L4-34`, `src/script/widgets/taskSettings.ts:L232-268`):**
  - *(Desktop & Mobile)* Clicking `+` (`tasks:CreateUserTask`) opens `New Task` with `?` help trigger (`personal_task`), `Close`, `Name` input (auto-focused on open, `taskSettings.ts:L250-254`), `Description` textarea, `Schedule` toggle (`DueDate`), and `Create Personal Task` submit. Creating a task due within 7 days inserts it into `HomeTaskList` sorted by `data-due-date`; creating an unscheduled or >7-day task shows `[data-role="task-feedback"]` banner (`“...” saved to My Page ...`) with `View on My Page` link and `×` dismiss (`home/home.html:L247-263`, `home.ts:L242-268`).
- [ ] **Entity Navigation & `Plans & Reports` (`tools.html`):**
  - *(Desktop & Mobile)* Clicking `Plans & Reports` for `viewer` (`AI=NONE`) loads `ToolReportList` (`lists.ts:L174-344`); `Active / Executed / Answers` filter pills toggle `aria-pressed` and persist per-user filter state in `localStorage` (`home-report-filters:<hash>`).

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Mobile (`390×844`) across all open Home sections, forms, search dropdown, nav menu, and notifications popover; touch targets >= `36×36px`
- [ ] All accordion chevrons use rotating Material `keyboard_arrow_down` (`group-aria-expanded/toggle:rotate-180`, `styles.yaml:L765`); `My Page` and `Manual` direct links use `right` arrow (`linkIndicator`, `L769`) instead of dropdown chevron
- [ ] Search clear button uses `close` (`×`) icon (`nav.html:L272`), task/page feedback dismiss uses `close` (`home/home.html:L170,L262`), and delete buttons use muted trashcan icons
- [ ] Zero console errors, uncaught rejections, or `4xx`/`5xx` background fetches during initial load and all Home interactions

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] **Newly unlocked `Pages` creation (`home/home.html:L118,L145-154`, `home/pages.html:L4-33`):**
  - **Must appear:** Because `review-editor` has `models=EDIT`, `current_user.properties.restrictions.category_edit_restrictions` resolves to `Restriction.UNRESTRICTED` (`user_restrictions.py:L466-468`), which is truthy (`can_create_pages`), unlocking the `+` `Create page` button (`lp-show="pages:CreatePage"`) and `CreatePage` form! *(Note: inside `CreatePage` at `home/pages.html:L26-27`, `data-creatable="false"` and placeholder `"choose a category..."` because `Resource.MODELS.allowed(Action.CREATE)` is `False` for `editor`!)*
- [ ] **Newly unlocked `Plans & Reports` AI-Ask (`home/home.html:L95-106`, `home/tools.html:L3-65`):**
  - **Must appear:** `+` `Create a Plan` button (`lp-show="tools:CreateToolReport"`) and `CreateToolReport` form (`current_user.access(AI.ASK)` is `True`). If `CONFIG.AI_EMAIL_PUBLIC.enabled`, `Email submissions` address + `Copy` button appear (`tools.html:L23-38`).
- [ ] **Still hidden (`Editor` boundaries):**
  - **Must NOT appear:** `Run safe changes automatically` checkbox inside `CreateToolReport` (`home/tools.html:L39`, requires `current_user.access(AI.CREATE)`); `+` `Create project` button & `CreateProject` (`home/home.html:L298`, requires `Resource.PROJECT.allowed(Action.CREATE)`); `+` `Create category` button & `CreateCategory` (`home/home.html:L340`, requires `Resource.CATEGORY.allowed(Action.CREATE)`); `Show for everyone` radio in Home Notes composer (`notes.html:L80`, requires `Resource.SITE.allowed(Action.EDIT)`); `Admin` and `Analytics` items in `nav_menu()` (`nav.html:L183-200`).

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] **Create Page from Home (`home/pages.html:L4-33`, `src/script/widgets/pageInfo.ts:L334-434`):**
  - *(Desktop & Mobile)* Clicking `+` (`Create page`) opens `New Page` form with `?` help (`create_page`), `Close`, `Name` (required), `Description`, `Default Form`/`Form` selector, `Related Forms` (if any), `Category` `FacetsBox` (`data-creatable="false"`, cannot create a brand-new category inline), and `Create Page` submit (plus `Autofill` button only when `AI.CREATE`, hidden for `editor`? Wait: check `pages/pages.html` — `home/pages.html` does NOT include `autofill()`, `CreatePage.autofillElement` queries `[data-role="autofill"]` which is absent on Home!).
  - *(Desktop & Mobile)* Typing an unrecognized category name and submitting without selecting from dropdown triggers inline validation error `"Select a category from the list, or clear the Category field to save under Uncategorized Pages."` (`pageInfo.ts:L388-395`). Creating a valid page appends it to `HomePageList` and reveals `[data-role="page-feedback"]` banner (`Created "<name>".` + `Open page` link + `×` dismiss, `lists.ts:L132-163`).
- [ ] **Create AI Ask Report from Home (`home/tools.html:L3-65`, `src/script/widgets/tools.ts`):**
  - *(Desktop & Mobile)* Clicking `+` (`Create a Plan`) opens `CreateToolReport` with `?` help (`ai_tools`), `Close`, dropzone (`Drop files here, click to upload, or paste a screenshot.`), `instructions` textarea (`Ask a question or describe what you want done…`), optional `Email submissions` copy box (`Copy` -> `Copied` for 2s, `tools.ts:L90-124`), and `Start` submit.
  - *(Desktop & Mobile)* Submitting empty instructions & no file shows `"Add files or instructions before creating a report."` (`tools.ts:L135-138`). Submitting an AI question/prompt adds a pending report item into `ToolReportList` with `Cancel` generation button (`tools.html:L255-261`) and transitions via deferred operation polling to `Answer ready` (`Answers` filter tab) or `Proposal ready` (`Active` filter tab).
- [ ] **Home Task & Snooze Interactions (`home/tasks.html`, `src/script/widgets/home/tasks.ts`):**
  - *(Desktop & Mobile)* Editor's assigned tasks (`overDuePopulated`, `personal_editor`) show completion checkbox & snooze button; checking completion completes task via `PUT`, updates `[data-role="task-count"]` and `My Page` `[data-role="user-task-count"]`, and removes item from `HomeTaskList` cleanly.

### 2C. Consistency, Visual Polish & A11y
- [ ] `CreatePage` and `CreateToolReport` inline feedback banners (`[data-role="page-feedback"]`, `[data-role="task-feedback"]`) wrap cleanly on `390×844` mobile without clipping `Open page` / `View on My Page` or dismiss `×` button (`styles.yaml:L772-783`)
- [ ] Inline error banners in `CreatePage` and `CreateToolReport` are visible, accessible (`role="status"` / `aria-live`), and clear on retry

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] **Newly unlocked Create controls (`home/home.html`, `home/projects.html`, `home/categories.html`, `home/pages.html`, `home/tools.html`):**
  - **Must appear:** `+` `Create project` button & `CreateProject` form (`home/home.html:L298-307`, `Resource.PROJECT.allowed(Action.CREATE)`); `+` `Create category` button & `CreateCategory` form (`home/home.html:L340-349`, `Resource.CATEGORY.allowed(Action.CREATE)`); inside both `CreateProject` and `CreateCategory`, the `Manual` / `Generate` AI toggle (`common.html:L99-127`, gated by `current_user.access(AI.CREATE)` in `projects.html:L18` and `categories.html:L19`).
  - **Must appear:** Inside `CreatePage` (`home/pages.html:L26-27`), `Category` input now has `data-creatable="true"` and placeholder `"choose or create a category..."` (`Resource.MODELS.allowed(Action.CREATE)`).
  - **Must appear (conditional on site setting):** Inside `CreateToolReport` (`home/tools.html:L39-56`), `Run safe changes automatically` (`auto_execute`) checkbox appears when `CONFIG.AI_ENABLED and current_user.access(AI.CREATE) and auto_execute_site_enabled()`.
  - **Must appear:** Inside `ToolReportList` (`home/tools.html:L262`), `Retry generation` appears on failed/cancelled correction reports (`current_user.access(AI.CREATE)`). *(No failed/cancelled report seeded in local fixture.)*
- [ ] **Still hidden (`Creator` boundaries):**
  - **Must NOT appear:** `Admin` and `Analytics` in `nav_menu()` (`nav.html:L183-200`); `Show for everyone` radio in Home Notes composer (`notes.html:L80`, requires `Resource.SITE.allowed(Action.EDIT)`).

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] **Create Project (`home/projects.html:L4-23`, `src/script/widgets/projectInfo.ts:L60-94`, `sections.ts:L23-86`):**
  - *(Desktop & Mobile)* Clicking `+` (`Create project`) opens `New Project` with `?` help (`create_project`), `Close`, `Manual` / `Generate` toggle buttons, `Name` & `Description` (in `Manual` mode), or `Description` textarea `Describe the purpose of this project...` (in `Generate` mode, hiding `manual` fields and focusing `user_description`). Submitting creates and prepends/appends project into `HomeProjectList` and resets form to `manual` mode (`projectInfo.ts:L81-93`).
- [ ] **Create Category (`home/categories.html:L4-44`, `src/script/widgets/category.ts:L100-130`):**
  - *(Desktop & Mobile)* Clicking `+` (`Create category`) opens `New Category` with `?` help (`create_category`), `Close`, `Manual` / `Generate` toggle, `Name` & `Description`, and `Default Form` selector (`Resource.FORMS.allowed(Action.VIEW)`, `categories.html:L20-39`, hidden in `ai` mode via `group-data-[mode=ai]/form:hidden`), where `data-creatable="true"` allows attaching or creating a page form.
- [ ] **Create Page Inline Category Creation (`home/pages.html:L26`, `pageInfo.ts:L388-395`):**
  - *(Desktop & Mobile)* Typing a non-existent category name shows `Add New Category: <name>` option (`nav.html:L47-56`) and validation prompt mentions `"choose \"Create ...\" from the list"`.
- [ ] **Executed Reports Bulk Delete Modal (`home/tools.html:L87-127`, `delete/executed_reports.html`, `lists.ts:L294-320,L346-463`):**
  - *(Desktop & Mobile)* Filtering `ToolReportList` to ONLY `Executed` (unchecking `Active` & `Answers`) when `counts.executed > 0` reveals `Delete all executed proposals` (or `Delete executed proposals on this page` if paginated). Clicking opens `delete/executed_reports.html` modal with `role="dialog"`, `aria-modal="true"`, `Cancel` focused on open (`lists.ts:L394-397`), count-specific description, and `Delete N proposal(s)` action.

### 3C. Consistency, Visual Polish & A11y
- [ ] `Manual` / `Generate` segmented toggle buttons align evenly across Desktop and Mobile (`home-generate-button`, `styles.yaml:L711`) without wrapping weirdly or clipping focus rings
- [ ] Bulk delete modal and single-report/note delete modals place neutral `Cancel` in the header and receive initial safe focus

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] **Newly unlocked Admin navigation (`nav.html:L183-200`):**
  - **Must appear:** Inside `nav_menu()` (`[data-role="nav-menu-panel"]`), `Admin` (`nav.html:L192-200`, `Resource.SITE.allowed(Action.EDIT)` -> `/admin`) appears; `Analytics` (`nav.html:L183-191`, `/analytics`) appears when `CONFIG.ANALYTICS or CONFIG.AI_OBSERVABILITY` is True (`hidden` if both config flags are False, as blueprint is also conditionally registered in `blueprints.py:L61-65`).
- [ ] **Newly unlocked Home Public Note Visibility (`notes.html:L80`):**
  - **Must appear:** Inside `#notes` `CreateNote` composer, `Who can see this?` renders BOTH `Show for everyone` (`value="everyone"`) and `Only I can see this` (`value="private"`, default checked) in a 2-column grid (`sm:grid-cols-2`, `notes.html:L6-30`).
- [ ] **Owner-only boundaries (verified from Home/Nav):**
  - **Must NOT appear:** No Owner-only links exist in `nav.html` or `home/home.html` (Owner-only controls live under `/admin` Site Settings and Owner's User Page). Verify `Admin` nav link navigates cleanly to `/admin` without Owner-only sections leaking.

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Creating a Home note with `Show for everyone` checked (`notes.html:L9-16`, `home/main.py:L131-148`) succeeds (200) and displays `Everyone` visibility badge (`public` icon + `"Everyone"`, `notes.html:L102-105`) on the rendered note card.
- [ ] *(Desktop & Mobile)* Workspace nav menu (`[data-role="nav-menu-panel"]`) displays all items cleanly without scrolling off-screen on `390×844` mobile when `Admin` (and `Analytics` if enabled) is present.

### 4C. Consistency, Visual Polish & A11y
- [ ] 2-column visibility radio cards in Home `CreateNote` (`notes.html:L6-30`) stack cleanly into 1 column on `390×844` mobile and sit side-by-side on `1280×800` desktop with high-contrast checked outline (`outline-note-default`).

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] **Full Home & Navbar privileges:**
  - **Must appear:** All Home sections (`Pages`, `Notes`, `Tasks`, `Projects`, `Categories`, `My Page`, `Starred`, `Manual`, `Plans & Reports`), all `+` quick-create buttons (`Create page`, `Add note`, `Create task`, `Create project`, `Create category`, `Create a Plan`), `Show for everyone` note option (`notes.html:L80`), and `Admin` (+ `Analytics` if enabled) in `nav_menu()`.

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify `My Page` link and `Account Settings` link in `nav_menu()` resolve to the Owner's personal page (`fixtures.json` `owner.user_page_url`) and `/pages/<owner_key>?tab=user-settings`.
- [ ] *(Desktop & Mobile)* Verify `Notifications` popover, `MessageComposer`, `SearchBox`, and all Home section accordions (`localStorage` restoration across reload) operate cleanly with zero errors.

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`) for Home, top navbar, workspace menu, search combobox, and notifications popover.
