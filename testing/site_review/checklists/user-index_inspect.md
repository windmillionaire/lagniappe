# User Index & Groups — Code-First Inspection Checklist

- **Slug:** `user-index`
- **Routes:** `/users/index` (`users.user_index`), `/users/rows` (`users.rows`), `/users/create` (`users.create`), `/users/<key>/delete` (`users.delete`), `/users/<key>/add-groups` (`users.add_groups`), `/users/create-group` (`users.create_group`), `/users/public-permissions` (`users.public_permissions`), `/users/group-permissions/<key>` (`users.group_permissions`), `/users/delete-group/<key>` (`users.delete_group`), `/l/delete/<key>` (`internal.delete`) — `lagniappe/web/routes/users/main.py`, `lagniappe/web/routes/users/groups.py`, `lagniappe/web/routes/home/site.py`
- **Templates:** `users/index.html`, `users/tools.html`, `users/permissions.html`, `delete/user.html`, `delete/group.html`, plus shared `layouts/base.html`, `layouts/delete.html`, `controls.html`, `table.html`, `cell.html`
- **TypeScript Modules:** `src/script/widgets/user.ts`, `src/script/widgets/userPermissions.ts`, `src/script/views/user.ts` *(mapped under `page` in `manifest.json`)*, `src/script/forms/controls/permissionSections.ts`, `src/script/views/base/index.ts`, `src/script/widgets/tables/indexTable.ts`, `src/script/widgets/tables/mobileControls.ts`, `src/script/widgets/tables/sorting.ts`, `src/script/widgets/tables/visibility.ts`, `src/script/elements/facetedSearch.ts`
- **Fixture URLs:**
  - `user_index` (`fixtures.json`): `http://127.0.0.1:5050/users` *(Note: `fixtures.json` and `manifest.json` list `/users`, which is unrouted and returns 404; actual Flask route in `users/main.py:L27` and `nav.html:L175` is `http://127.0.0.1:5050/users/index`)*
  - `user_group_staff` deep-link: `http://127.0.0.1:5050/users/index?group=ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyEwsSBm1vZGVscxiAgICU-PWhCww` (`[Review] Staff Group`)
  - Persona profile pages from `fixtures.json`:
    - `viewer`: `/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDY6oD4CQw`
    - `editor`: `/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE-MD8Cww`
    - `creator`: `/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDE_-7jCAw`
    - `admin`: `/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICkt4_9Cgw`
    - `owner`: `/pages/ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgICYpteACgw`
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Non-test user deletion (`users/main.py:L63-L71`, `L112-L118`) skips `identity_platform.delete_account_by_email()` when `CONFIG.testing` or `user.is_test_user` is true; real Google Identity Platform login-account cleanup requires deployed non-test accounts.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **Route mismatch (`/users` vs `/users/index`):** `users/main.py:L27` registers `@users.route("/index")` under prefix `/users` (`blueprints.py:L43`). `fixtures.json:L39` has `http://127.0.0.1:5050/users` (404). Verify via `/users/index` and also confirm navbar `Users` link (`nav.html:L175`) points to `/users/index`.
> - [ ] **Mobile inline delete leak in `cell.html:L80-L85`:** Unlike Desktop `td[data-column="delete"]` (`table.html:L125`, which gates on `{% if e.allowed(Action.DELETE) %}`), the mobile `<span class="sm:hidden">` delete button inside `td[data-column="name"]` (`cell.html:L80-L85`) has **no** `entity.allowed(Action.DELETE)` check. On Mobile (`390×844`), inspect whether `viewer`, `editor`, `creator` (on Admin/Owner rows), and `admin` (on Owner row) see leaked delete trashcan icons!
> - [ ] **`PublicPermissions` header Delete button risk (`users/tools.html:L22-L36`, `L144`, `nav.ts:L271-L273`):** `PublicPermissions` sets `lp-entity`, `data-key="{{ group.urlsafe_key }}"`, and `data-controls="true"` inside `#user-groups` (whose header has `{{ controls.delete() }}`). If `PublicGroup` is persisted (`urlsafe_key` non-empty), `NavElement._setControlOption("delete")` shows the delete button on `Public Permissions`, and `delete/public_group.html` does not exist (`responses.py:L1101`).
> - [ ] **Owner row Delete button for Owner (`user.py:L99-L112`, `users/main.py:L108`):** `User.allowed(Action.DELETE, viewer=owner)` returns `True` even when `self.is_owner` is True, so `table.html:L125` renders a delete icon on the `Owner` row for `owner`, even though `DELETE /users/<key>/delete` returns 403 (`"if user and user.is_owner: abort(403)"`).
> - [ ] **`Public` users toggle visibility (`users/index.html:L8-L21`, `index.py:L498-L504`):** `public_users_toggle()` only renders when `Entities.PUBLIC_GROUP.enabled()` is True; switching to `public` mode changes title to `Public User Index` and hides `New User` toggle (`views/user.ts:L282-L307`).
> - [ ] **Mobile empty cells & sorting:** On Mobile (`390×844`), `tables.css:L447-L449` hides `td[data-column]` without `data-sort-value` (e.g., blank `Last Login`), whereas `Email` uses `Ordering.EXISTS` (`user_entity.py:L50`) so `cell.html:L35` always emits `data-sort-value='false'` even when email is empty.

---

## 1. View Only (`review-viewer` — `USERS=VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Route `users.user_index` (`users/main.py:L28`, `@permission(Resource.USERS, Action.RESTRICTED)`) allows `viewer` (`users: VIEW`) with HTTP 200; navbar menu (`nav.html:L174-L182`) includes `Users` link
- [ ] Must appear: `User Index` header (`users/index.html:L26`), `TableVisibility` column picker button (`table.html:L66-L74`) on Desktop, `MobileTableControls` button (`users/index.html:L28-L33`) on Mobile, and `UserTable` columns (`Name`, `Email`, `Groups`, `Last Login`, `Modified`, `index.py:L107`)
- [ ] Must appear ONLY if `PublicGroup.enabled()` is True (`users/index.html:L8`): `public-users-toggle` button (`data-role="public-users-toggle"`)
- [ ] Must NOT appear: `User Groups` button (`users/index.html:L35`, `Resource.USER_GROUPS.allowed(Action.VIEW)` requires `is_admin`)
- [ ] Must NOT appear: `New User` button (`users/index.html:L44`, `Resource.USERS.allowed(Action.CREATE)` is False)
- [ ] Must NOT appear: `#tools` container (`users/index.html:L90`, `CreateUser` and `#user-groups`)
- [ ] Must NOT appear on Desktop (`1280×800`): any trashcan delete button in `td[data-column="delete"]` (`table.html:L125`, `User.allowed(Action.DELETE)` is False for `viewer`)
- [ ] Check Mobile (`390×844`) `td[data-column="name"]` (`cell.html:L80-L85`): verify whether un-gated `<span class="sm:hidden">` delete button leaks on user rows for `viewer`

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* Click column headers (`Name`, `Email`, `Groups`, `Last Login`, `Modified`) to test `TableSorting` (`asc` / `desc` / clear); click `Choose visible columns` (`TableVisibility`) to toggle column checkboxes and verify column hiding/showing persists
- [ ] *(Desktop)* Click user `Name` link (navigates to user's personal page `/pages/<key>`) and `Groups` links (only if `Resource.USER_GROUPS` or link exists — note group links go to `/users/index?group=<key>` where `viewer` sees normal index without `#user-groups`)
- [ ] *(Desktop)* If `public_users_toggle` is visible, click it to verify `/users/rows?mode=public` swaps rows atomically (`views/user.ts:L170-L218`), updates title to `Public User Index`, and clicking again restores `User Index` *(Verified under temporarily enabled `PublicGroup`.)*
- [ ] *(Mobile)* Tap `Table controls` (`lp-show="table:MobileTableControls"`, `users/index.html:L28-L33`) to open `#mobile-controls` (`COLUMN | SORT | SHOW` header, sort/filter toggles, column visibility checkboxes, `table.html:L134-L162`)
- [ ] *(Mobile)* Verify responsive card layout (`tables.css:L391-L488`): each row renders as a stacked card with `Name` header (`bg-kind-bg`), uppercase field labels (`EMAIL`, `GROUPS`, `LAST LOGIN`, `MODIFIED`), and `td[data-column="delete"]` hidden

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Desktop (`1280×800`) and Mobile (`390×844`); `#mobile-controls` buttons are `36×36px` (`2.25rem`, `buttons.css:L160-L163`) and header action buttons meet touch-target sizing
- [ ] `Name` / `Email` / `Groups` text wraps cleanly in Desktop cells (`max-width: 22rem`, `overflow-wrap: anywhere`, `tables.css:L364-L373`) and Mobile cards (`tables.css:L461-L474`) without colliding with adjacent columns
- [ ] `Email` renders clickable `mailto:` links (`cell.html:L95-L96`), `Last Login` and `Modified` render formatted dates, and empty states (`No users created yet`, `table.html:L14-L22`) display cleanly if applicable
- [ ] Zero console errors or failed (`4xx`/`5xx`) network requests

---

## 2. Edit (`review-editor` — `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] Route `users.user_index` allows `editor` (`USERS=ASSIGN` implies `VIEW` and `RESTRICTED`); `editor` sees the same read-only `User Index` table as `viewer` (`ASSIGN` applies to task/form user assignment, not creating/deleting users or editing user groups)
- [ ] Must NOT appear: `New User` button (`users/index.html:L44`, `Action.CREATE` is False), `User Groups` button (`users/index.html:L35`, `is_admin` is False), `#tools` container (`users/index.html:L90`), and Desktop `td[data-column="delete"]` trashcan buttons (`table.html:L125`)
- [ ] Check Mobile (`390×844`) `cell.html:L80-L85` for leaked inline delete button inside `td[data-column="name"]`

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify `TableSorting`, `TableVisibility`, `#mobile-controls`, user row navigation (`/pages/<key>`), and `public-users-toggle` (when enabled) work identically to `viewer`
- [ ] *(Desktop & Mobile)* Verify clicking a row or cell does NOT open any inline `TableEditor` (User Index has no `TableEditor` toggle or `data-editable` cells)

### 2C. Consistency, Visual Polish & A11y
- [ ] Visual parity with `viewer` on Desktop and Mobile; zero leaked edit/create/delete chrome and zero console/network errors

---

## 3. Create (`review-creator` — `USERS=CREATE`, `AI=CREATE`, `is_admin=False`)

### 3A. Permission & Visibility Gate
- [ ] Newly unlocked: `New User` button `[data-role="create-user-toggle"]` (`lp-show="tools:CreateUser"`, `users/index.html:L44-L52`, `Resource.USERS.allowed(Action.CREATE)` is True) and `#tools` section containing `CreateUser` (`users/index.html:L90-L92`)
- [ ] Newly unlocked on Desktop (`1280×800`): `td[data-column="delete"]` trashcan buttons (`table.html:L125`) appear ONLY on non-admin user rows (`[Review] Viewer`, `[Review] Editor`, `[Review] Creator`)
- [ ] Must NOT appear on Desktop (`1280×800`): `td[data-column="delete"]` trashcan buttons on `Admin` (`[Review] Admin`) or `Owner` rows (`user.py:L102-L109` blocks non-owners from modifying/deleting admins)
- [ ] Check Mobile (`390×844`) `cell.html:L80-L85` on `Admin` and `Owner` rows: verify whether un-gated `<span class="sm:hidden">` delete button leaks on Admin/Owner mobile cards!
- [ ] Must NOT appear inside `CreateUser` form: `AI Access` radio group (`None` / `Ask` / `Create`), because `data-can-edit-ai="{{ (CONFIG.AI_ENABLED and current_user.is_admin)|yesno }}"` is `"false"` for non-admin `creator` (`users/tools.html:L13`, `widgets/user.ts:L66-L83`)
- [ ] Must NOT appear: `User Groups` button (`users/index.html:L35`) or `#user-groups` inside `#tools` (`users/index.html:L71`, `Resource.USER_GROUPS.allowed(Action.VIEW)` requires `is_admin`)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile — Create User Drawer)* Click `New User` (`+`): opens `#tools` with header `Create a User`, `?` help (`create_user`), `×` close (`lp-close="tools"`), and `CreateUser` form (`widgets/user.ts:L8-L109`):
  - `Name` (`required`, text) and `Email` (`required`, email) inputs side-by-side (`sm:flex-row`) on Desktop, stacked (`flex-col`) on Mobile; `Name` receives initial focus (`widgets/user.ts:L105-L107`)
  - `Attach to Existing Page` (`FacetedSearchElement`, `index: "page"`, `creatable: true`, `widgets/user.ts:L44-L52`): test searching existing pages AND quick-create command (`Add New Page: ...`)
  - `User Group(s)` (`FacetedSearchElement`, `index: "group"`, `multiple: true`, `widgets/user.ts:L54-L62`): verify `creator` behavior/results when searching groups (note `search_restrictions` / `user_restrictions`)
  - Submit empty/invalid values (verify validation errors) and verify `Create User` -> `Creating` -> `User Created` appends new row into `IndexTable` and resets form + refocuses `Name` (`widgets/user.ts:L88-L108`)
  - Note `users/main.py:L79`: creating a user with `CONFIG.ADMIN_EMAIL` (Owner email) is rejected with 403
- [ ] *(Desktop — Delete User Modal)* Click Desktop trashcan on a disposable/non-admin user row -> `GET /l/delete/<user_key>` loads `delete/user.html`:
  - Verify checkbox `"Also delete the user's page and all tasks and files attached to it"` (`name="delete-page"`, `data-delete-option`, `checked` by default, `delete/user.html:L10-L21`)
  - Verify `Delete <User Name>` submits `DELETE /users/<key>/delete` with JSON `{ "delete-page": boolean }` (`modal.ts:L273-L282`) and reconciles row removal cleanly
- [ ] *(Desktop & Mobile — Public Mode Interaction)* If `public_users_toggle` is visible and switched to `public` mode, verify `New User` toggle hides (`data-visible="false"`) and open `CreateUser` drawer automatically closes (`views/user.ts:L295-L307`) *(Verified under temporarily enabled `PublicGroup` plus `[USERI-OWNER-02]` touch-target fix.)*

### 3C. Consistency, Visual Polish & A11y
- [ ] `Delete User` modal (`delete/user.html`, `layouts/delete.html`) keeps neutral `Cancel` button (`[lp-control="close"]`) in header with initial focus on open (`modal.ts:L248-L251`); checkbox label and danger alert box wrap cleanly at `390×844`
- [ ] `CreateUser` `FacetedSearchElement` hidden `<select>` controls (`submitter.ts:L45-L50`) do not trap keyboard focus; dropdown panels fit within Mobile (`390×844`) viewport without horizontal overflow
- [ ] `#tools` header controls (`?` and `×`) remain visible on Mobile (`users/index.html:L64` uses `<div lp-nav data-nav="tools">`, avoiding `views/base/index.ts:L61` hiding `<nav data-nav="tools">`)

---

## 4. Admin (`review-admin` — `is_admin=True`, `is_owner=False`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] Newly unlocked inside `CreateUser`: `AI Access` radio group (`None`, `Ask`, `Create`; default `NONE`, `users/tools.html:L13`, `widgets/user.ts:L66-83`)
- [ ] Newly unlocked in view header: `User Groups` button `[data-role="user-groups-toggle"]` (`lp-show="user-groups:nav"`, `users/index.html:L35-L43`, `Resource.USER_GROUPS.allowed(Action.VIEW)` is True)
- [ ] Newly unlocked inside `#tools`: `#user-groups` component (`users/tools.html:L129-159`) containing:
  - `New Group` button (`lp-show="user-groups:CreateUserGroup"`, `Resource.USER_GROUPS.allowed(Action.CREATE)`)
  - `Public` button (`lp-show="user-groups:PublicPermissions"`, `Resource.SITE.allowed(Action.PERMISSIONS)`)
  - Existing group selector buttons (e.g., `[Review] Staff Group`, `lp-show="user-groups:GroupPermissions/<hash>"`)
- [ ] Desktop `td[data-column="delete"]` (`table.html:L125`): trashcan appears on non-admin users (`Viewer`, `Editor`, `Creator`), and MUST NOT appear on `Admin` (`[Review] Admin` self or other admins) or `Owner` rows (`user.py:L102-L109`, `users/main.py:L110`)
- [ ] Check Mobile (`390×844`) `cell.html:L80-L85` on `Admin` and `Owner` rows for un-gated inline delete button leak *(Verified same cell.html leak logged in `[USERI-CREATOR-01]`.)*
- [ ] Must NOT appear: any Owner-only privilege allowing deletion/demotion of `Admin` or `Owner` users (`users/main.py:L108-L111`)

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile — Create User with AI Access)* Open `New User`, verify `AI Access` radios (`None`, `Ask`, `Create`), create a test user (if testing mutation) or verify `User Group(s)` `FacetedSearchElement` shows all groups (`[Review] Staff Group`)
- [ ] *(Desktop & Mobile — User Groups Navigation)* Click `User Groups` button in header (also test clicking it again when open to toggle-close `#tools`, `views/user.ts:L46-L62`; and test deep-linking `/users/index?group=<key>` or clicking a `group` link in table rows, `views/user.ts:L32-L44`, `L101-L110`):
  - Verify `#user-groups` header shows `User Groups`, `?` help (`user_groups`), and `×` close (`lp-close="tools"`, clears `?group=` URL param)
- [ ] *(Desktop & Mobile — Create User Group)* Click `New Group` -> opens `CreateUserGroup` (`Group Name` input, `Create User Group` submit, header shows `New User Group`, `Reset`/back `<-` to `user-groups:nav`, `?` help `create_user_group`, `×` close):
  - Submit empty name -> verifies server error `"A group name is required."` (`users/groups.py:L26-L27`)
  - Submit valid name -> `POST /users/create-group` appends new group selector button to `[data-role="group-selectors"]`, attaches new `GroupPermissions` form, and activates it (`widgets/user.ts:L142-L170`)
- [ ] *(Desktop & Mobile — Group Permissions Editor)* Click `[Review] Staff Group` -> loads `GET /users/group-permissions/<key>` (`GroupPermissions`, `users/tools.html:L63-L92`, `users/permissions.html`, `permissionSections.ts`, `userPermissions.ts`):
  - Header title updates to `<Group Name> Permissions`; header controls show `?` (`permissions`), `×` close, `Reset` (`user-groups:nav`), and `Delete` trashcan (`lp-delete`, `nav.ts:L271-L273`) *(`Close` missing, see `[USERI-ADMIN-01]`.)*
  - Edit `Group Name` input (test empty name -> `"Name this group before saving."`, `"public"` -> `"public is a reserved group name"`, `users/groups.py:L55-L58`; verify successful rename updates the group selector chip text `[data-role="group-name"]`, `userPermissions.ts:L56-L64`)
  - Test `PermissionSections` dynamic visibility rules (`permissionSections.ts:L113-L142`):
    - Setting `Models` to anything other than `NONE` hides `Categories`, `Projects`, `Pages` specific sections
    - Setting `Users` to `ASSIGN` / `DELETE` / `CREATE` hides `User Groups` specific section
    - Adding an item to `User Groups` specific section hides global `Users` section (and removing via uncheck restores it)
    - Adding specific `Categories` / `Projects` / `Pages` / `Groups` via `FacetsBox` picker, changing radio levels, and removing via checkbox uncheck
  - Submit `Update User Group` (`PUT /users/group-permissions/<key>`) -> verifies dirty/edited marker reconciliation
- [ ] *(Desktop & Mobile — Delete Group Modal)* Click trashcan in `GroupPermissions` header -> `GET /l/delete/<group_key>` renders `delete/group.html` (`"Are you sure you want to delete this group? This will reset the permissions for all users assigned to this group."`):
  - Verify `Delete <Name> Group` submits `DELETE /users/delete-group/<key>` and `_refreshGroups()` removes the group selector and returns to `User Groups` nav (`views/user.ts:L117-L153`) *(Initial focus missed `Cancel`, see `[USERI-ADMIN-02]`.)*
- [ ] *(Desktop & Mobile — Public Permissions Editor)* Click `Public` button -> loads `GET /users/public-permissions` (`PublicPermissions`, `users/tools.html:L21-L45`):
  - Toggle `Public Users Allowed` (`FALSE` / `TRUE`): when `FALSE`, all other sections (`Models`, `Forms`, `Categories`, `Projects`, `Pages`) hide (`permissionSections.ts:L124,L135`); when `TRUE`, global (`Models`, `Forms`) and specific (`Categories`, `Projects`, `Pages`) sections show
  - **Edge-case check (`users/tools.html:L27,L144`):** inspect whether the header `Delete` trashcan appears on `Public Permissions` when `PublicGroup` has a persisted `urlsafe_key` (clicking it would fail because `delete/public_group.html` does not exist) *(Confirmed `Delete` trashcan DOES appear on `PublicPermissions`, see `[USERI-ADMIN-01]`.)*

### 4C. Consistency, Visual Polish & A11y
- [ ] `PermissionSections` radio groups (`min-w-0 flex-1 flex-wrap`, `users/permissions.html:L4`) and specific-entity rows (`flex-row flex-wrap`, `users/permissions.html:L19`) wrap cleanly at `390×844` without clipping or horizontal overflow
- [ ] `Delete Group` modal (`delete/group.html`) focuses neutral `Cancel` button on open (`modal.ts:L248-L251`) *(Fails initial `Cancel` focus, see `[USERI-ADMIN-02]`.)*
- [ ] Group selector buttons (`styles.index.tools.selector.container`, `flex-wrap`) wrap cleanly on Mobile and Desktop

---

## 5. Owner (Existing Owner — `is_owner=True`, `is_admin=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Newly unlocked on Desktop (`1280×800`) vs `Admin`: `td[data-column="delete"]` trashcan appears on `Admin` (`[Review] Admin`) user rows (`user.py:L102-L112`, `users/main.py:L110` allows `current_user.is_owner` to delete admin users)
- [ ] **Known Edge Case on Owner row (`user.py:L99-L112` vs `users/main.py:L108`):** verify whether `table.html:L125` renders a delete trashcan on the `Owner` user's own row because `User.allowed(Action.DELETE)` returns `True` for `owner`, even though `DELETE /users/<key>/delete` returns 403 (`"if user and user.is_owner: abort(403)"`) *(Confirmed: renders active `Delete` trashcan and opens modal, see `[USERI-OWNER-01]`.)*

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* Verify `Owner` can open `Delete User` modal on an `Admin` row (do not delete `[Review] Admin`!) and has full access to `CreateUser` (incl. `AI Access`), `User Groups`, `CreateUserGroup`, `GroupPermissions`, `PublicPermissions`, and `public_users_toggle`
- [ ] *(Mobile)* Full-privilege sanity check at `390×844` across User cards, `#mobile-controls`, `CreateUser`, and `#user-groups` drawers

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero horizontal overflow, crisp icon alignment, keyboard tab order, and zero console/network errors
