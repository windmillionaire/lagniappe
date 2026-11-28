# Messages — Code-First Inspection Checklist

- **Slug:** `messages`
- **Routes:** `/messages` (`messages.index`), `/messages/` (`messages.index`), `/l/messages/conversations` (`message_internal.conversations`), `/l/messages/conversations/<key>` (`message_internal.history`), `/l/messages/conversations/<key>/delete` (`message_internal.clear_modal`), `/l/messages` POST (`message_internal.send`), `/l/messages/conversations/<key>/read` POST (`message_internal.read`), `/l/messages/<key>` DELETE (`message_internal.hide_message`), `/l/messages/conversations/<key>` DELETE (`message_internal.clear`) — `lagniappe/web/routes/messages/main.py`
- **Templates:** `messages/index.html`, `delete/conversation.html`, plus shared `layouts/base.html`, `layouts/delete.html`, `notifications.html` (shared navbar `Message a user` / unread aggregate trigger)
- **TypeScript Modules:** `src/script/views/messages.ts`, `src/script/elements/messageComposer.ts`, `src/script/elements/combobox/facets.ts`, `src/script/elements/combobox/dropdown.ts`, `src/script/shared/modal.ts`
- **Fixture URLs:**
  - `messages_index`: `http://127.0.0.1:5050/messages`
  - Deep-link variant: `http://127.0.0.1:5050/messages?with=<conversation_key>` (`messages/index.html:L11`, `messages/main.py:L34`)
- **Last Updated:** `2026-11-26`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] Unread direct-message notification email capture/delivery (`messaging/service.py:L60`, `email_capture.record_message`) requires production email configuration; all browser messaging, composer, polling, read-state, and clear/delete UI flows are testable locally.

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] **All 5 review personas have `can_message=True` unless restricted:** `review-viewer` has `USERS=VIEW` (`personas.json:L20`), which sets `user_message = Restriction.UNRESTRICTED` (`user_restrictions.py:L441-L458`). `can_message=False` only occurs for users lacking `USERS=VIEW` and any groups when `Owner.allow_messages_and_mentions` is false (hides `+` New message button at `messages/index.html:L31` and empty-state CTA at `messages.ts:L644`, while keeping reply enabled if `peer.replyable`).
> - [ ] **Owner inbound opt-in (`allow_messages_and_mentions`):** `collaboration.py:L103-L142` excludes the `Owner` from `MessageComposer` recipient search results (`data-permission="message"`) unless `Owner.allow_messages_and_mentions` is enabled; current user (`self`) and public users are always excluded.
> - [ ] **Mobile navigation uses dropdown selector instead of back-nav:** `messages/index.html:L23-L30`, `L68` hides the Desktop `[data-role="conversation-list"]` (`hidden md:block`) and `[data-role="message-header"]` (`hidden md:group-data-[empty=false]/view:block`) below `768px`, replacing them with `[data-role="conversation-selector"]` (`Dropdown`, `messages.ts:L181-L200`, `L327-L357`) rather than a back button.
> - [ ] **Per-message `Delete` button uses hover-only opacity:** `messages.ts:L675-L681` renders `Delete` on every message bubble with `text-delete-default opacity-0 group-hover:opacity-100` (missing `focus-visible:opacity-100`), making it invisible on keyboard Tab focus and hard to access on touch Mobile (`390×844`).
> - [ ] **Empty-state sidebar collapse (`data-empty="true"`):** `messages.ts:L382` + `messages/index.html:L20` hides the entire `<aside>` (`group-data-[empty=true]/view:hidden`) when 0 conversations exist, showing `"No conversations yet"` and the `New message` button inside `[data-role="message-history"]` (`messages.ts:L613-L655`).
> - [ ] **Breakpoint gap `640px–767px` for Clear Conversation button:** `[data-role="mobile-clear-conversation-container"]` uses `sm:hidden` (`messages/index.html:L41`), while `[data-role="conversation-list"]` uses `hidden md:block` (`messages/index.html:L59`). (Both `1280×800` and `390×844` target viewports sit outside `640–767px`.)
> - [ ] **Deleted / non-replyable peer state:** `messaging/views.py:L59-L63`, `messages.ts:L549-L564` renders `"<Name> (deleted)"` in `[data-role="message-header"]` and hides `[data-role="message-reply"]` (`disabled = true`) when `peer.replyable` is false.

---

## 1. View Only (`review-viewer` — `USERS=VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] Route `messages.index` (`messages/main.py:L27-L36`) allows managed user `viewer` (`_managed_only()` only blocks `is_public` users) with HTTP 200; navbar menu (`nav.html:L149-L157`) shows `Messages` link
- [ ] Must appear when `can_message` is True (`messages/index.html:L31-L38`, `user_restrictions.py:L443`): `+` New message button `[data-action="compose-message"]` in sidebar header (and `New message` CTA inside empty state when `conversations.size === 0`, `messages.ts:L644-L651`)
- [ ] Must NOT appear when `conversations.size === 0` (`data-empty="true"`): `<aside>` conversation list column (`messages/index.html:L20`, `group-data-[empty=true]/view:hidden`)
- [ ] Must NOT appear in `MessageComposer` recipient search (`data-index="user" data-permission="message"`, `messageComposer.ts:L99`): current user (`review-viewer`) or `Owner` (unless `Owner` has `allow_messages_and_mentions=True`, `collaboration.py:L109-L142`)
- [ ] Must NOT appear when `peer.replyable` is False: `[data-role="message-reply"]` reply form (`messages.ts:L556-L564`)
- [ ] Must NOT appear: any Admin/Edit/Create model/form controls

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop & Mobile — Empty State)* When 0 conversations exist: verify `data-empty="true"` hides `<aside>` (`messages/index.html:L20`), shows `"No conversations yet"` + `"Start a direct message with someone in your workspace."` + `New message` button (`messages.ts:L624-L651`)
- [ ] *(Desktop & Mobile — MessageComposer Modal)* Click `+` (`[data-action="compose-message"]`) or empty-state `New message` (`[data-action="start-conversation"]`) -> opens `MessageComposer` (`messageComposer.ts:L81-L187`):
  - `role="dialog"` `aria-modal="true"` labeled `New message`, `Close` button (`[lp-control="close"]`), `To` input (`FacetsBox` `data-permission="message"`), `Message` textarea (`maxlength="1000"`, `required`), and `Send` button
  - Selecting a recipient auto-focuses `Message` textarea (`messageComposer.ts:L150-L161`); submitting without recipient shows `"Choose a message recipient."` and refocuses `To` input (`messageComposer.ts:L218-L223`)
  - Sending a message posts `POST /l/messages`, closes modal, displays `"Message sent."` status toast (`role="status"`, 3s timeout, `messageComposer.ts:L245-L251`), refreshes conversation list, and opens the thread (`messages.ts:L313-L325`)
- [ ] *(Desktop — Conversation List & Unread Badges)* When >= 1 conversation exists:
  - Sidebar lists conversation buttons with peer name, active row highlight (`data-active="true"`, `bg-user-bg/50`), unread badge pill (`bg-user-default text-white text-xs font-bold`, `messages.ts:L408-L414`), and per-row `Clear conversation` trashcan (`[lp-delete]`, `messages.ts:L416-L439`)
  - Selecting an unread conversation loads `GET /l/messages/conversations/<key>`, renders header + messages (aligned `self-end bg-user-bg` for `mine`, `self-start bg-base-bg` for peer, `messages.ts:L661-L663`), auto-scrolls to bottom, and posts `POST /l/messages/conversations/<key>/read` clearing the unread badge + navbar notification aggregate (`messages.ts:L536-L541`, `L713-L743`)
  - `Load older conversations` (`[data-action="load-conversations"]`) and `Load older messages` (`[data-action="load-messages"]`) show only when `conversationCursor` / `messageCursor` is non-null (`messages.ts:L446-L449`, `L688`)
- [ ] *(Desktop & Mobile — Reply Form)* Type reply in `textarea[name="body"]` (`maxlength="1000"`, `required`) and click `Reply`: spinner `[data-role="icon"]` shows during `POST /l/messages`, disables submit while in flight, clears textarea and refocuses it on success, or displays `[data-role="message-reply-error"]` on failure (`messages.ts:L566-L611`)
- [ ] *(Desktop — Delete Message & Clear Conversation Modal)*
  - Hovering a message bubble reveals `Delete` (`messages.ts:L675-L681`), clicking sends `DELETE /l/messages/<key>` and removes `<article>` (`messages.ts:L745-L749`)
  - Clicking row trashcan opens `delete/conversation.html` (`GET /l/messages/conversations/<key>/delete`): shows `"Are you sure you want to clear your conversation with <peer_name> from your message history?"`; clicking `Clear Conversation` sends `DELETE /l/messages/conversations/<key>` and advances to the next conversation or empty state (`messages.ts:L751-L777`)
- [ ] *(Mobile `390×844`)*
  - `[data-role="conversation-list"]` and `[data-role="message-header"]` are hidden; `[data-role="conversation-selector"]` dropdown trigger displays `<peer name>` (`hidden` when no active/preferred conversation, `messages.ts:L452-L464`) and opens `Dropdown` listing peers + `" (N unread)"` (`messages.ts:L486-L500`)
  - `[data-role="mobile-clear-conversation"]` (`messages/index.html:L39-L56`, `messages.ts:L466-L485`) is enabled when a conversation is active and opens `delete/conversation.html`
  - Long conversation selector labels (`truncate`) and message bubbles (`max-w-[85%] whitespace-pre-wrap break-words`) wrap without horizontal overflow

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on Desktop (`1280×800`) and Mobile (`390×844`); mobile `+` and `trash` action buttons and conversation selector meet touch-target usability
- [ ] `Clear Conversation` modal (`delete/conversation.html`) focuses neutral `Cancel` button (`[lp-control="close"]`) on open (`modal.ts:L248-L251`); `MessageComposer` modal focuses `To` input (or `Message` textarea if pre-filled) and traps Tab/Escape (`modal.ts:L76-L115`)
- [ ] Verify accessibility of per-message `Delete` button (`opacity-0 group-hover:opacity-100`, `messages.ts:L680`) on keyboard Tab focus and Mobile touch *(Fixed `[MSG-EDITOR-01]` and re-verified on Desktop & Mobile.)*
- [ ] Verify navbar notifications popover (`notifications.html:L50-L74`) shows `Message a user` option and `<N> new message(s)` aggregate link to `/messages` when unread messages exist
- [ ] Zero console errors or failed (`4xx`/`5xx`) network requests

---

## 2. Edit (`review-editor` — `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] Route `messages.index` allows `editor` with HTTP 200; same messaging UI gates as `viewer` (`can_message=True`, `MessageComposer` excludes self and non-opted-in `Owner`)
- [ ] Verify `editor` can receive/read/reply to messages from `viewer` / `creator` / `admin` and initiate new conversations

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify unread badge count updates and clears on opening an unread conversation sent by another persona, plus `?with=<conversation_key>` deep-link selection (`messages.ts:L153-L158`, `L229-L254`)
- [ ] *(Desktop & Mobile)* Verify active conversation persistence in `localStorage` (`messages-<user_key>-active`, `messages.ts:L152`, `L503-L508`) across reload

### 2C. Consistency, Visual Polish & A11y
- [ ] Consistent `user` color accent across unread badge, active row highlight, `Send` / `Reply` buttons, and sent bubble (`bg-user-bg`); zero console/network errors

---

## 3. Create (`review-creator` — `USERS=CREATE`, `AI=CREATE`, `is_admin=False`)

### 3A. Permission & Visibility Gate
- [ ] Route `messages.index` allows `creator` with HTTP 200; same messaging UI gates as `viewer`/`editor` (`can_message=True`; `Owner` excluded from `MessageComposer` recipient search unless `Owner.allow_messages_and_mentions` is True)

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Exercise `MessageComposer`, thread switching, reply submission, message deletion, and `Clear Conversation` modal on Desktop (`1280×800`) and Mobile (`390×844`)

### 3C. Consistency, Visual Polish & A11y
- [ ] Verify `Delete` / `Clear Conversation` modals and `MessageComposer` dialog match `REVIEW_GUIDE.md` across Desktop and Mobile

---

## 4. Admin (`review-admin` — `is_admin=True`, `is_owner=False`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] Route `messages.index` allows `admin` with HTTP 200; `user_message` is `Restriction.UNRESTRICTED` (`user_restrictions.py:L443`)
- [ ] Verify `MessageComposer` recipient combobox (`collaboration.py:L109-L142`) includes all managed users (`viewer`, `editor`, `creator`) while still excluding self (`review-admin`) and `Owner` (unless `Owner.allow_messages_and_mentions` is True)

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Verify conversation list, unread badges, `MessageComposer`, reply, `Load older` pagination (when applicable), and `Clear Conversation` modal at `1280×800` and `390×844`

### 4C. Consistency, Visual Polish & A11y
- [ ] Layout, spacing, and mobile dropdown selector match `REVIEW_GUIDE.md`; zero console/network errors

---

## 5. Owner (Existing Owner — `is_owner=True`, `is_admin=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] Route `messages.index` allows `owner` with HTTP 200; `Owner` can initiate messages to any managed user via `MessageComposer` (`collaboration.py:L103-L142`, excluding self)
- [ ] Notice `Owner`'s inbound message opt-in toggle lives on Owner's User Page (`pages/info.html:L51,L249`), not on `/messages`; verify `MessageComposer` from `/messages` respects current workspace state cleanly

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop & Mobile)* Final full-privilege sanity pass of empty/populated states, `MessageComposer`, reply, unread badge clear, message delete, and `Clear Conversation` modal at `1280×800` and `390×844`

### 5C. Consistency, Visual Polish & A11y
- [ ] Final sanity check across Desktop (`1280×800`) and Mobile (`390×844`): zero horizontal overflow, clean wrapping, and zero console/network errors
