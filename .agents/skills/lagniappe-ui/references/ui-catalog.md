# Lagniappe UI Primitives & Styles Catalog

Quick-reference index of reusable Jinja macros, TypeScript DOM helpers, and
curated `src/style/styles.yaml` roles. Prefer these over hand-authored markup or
duplicate utility strings.

---

## 1. Reusable Jinja Macros (`lagniappe/web/templates/`)

### `badge.html`
- `pill(text, kind=None, icon=None, variant="compact", role=None, tag="span", extra_class="", active=None)`
  Compact squarish `rounded-md` `.lp-badge` pill with automatic child `<span>` for `text-box: trim-both cap alphabetic` vertical centering.
  Variants: `"compact"` (kind-tinted), `"neutral"` (muted gray), `"count"` (solid numeric counter), `"default"` (standard entity size).
- `entity_badge(details, icon=details.kind, label=None)` — linked entity badge with kind color and icon.
- `badge(details)` — filter/field value badge.
- `administrators()` — site administrators badge.
- `due_date_badge(task)`, `scheduling_badge(task)`, `completed_on_badge(task)` — task metadata badges.

### `common.html`
- `disclosure(title, open=False, role=None, details_class="group rounded-md border border-base-light/50", summary_class="px-3 py-2 font-semibold text-base-dark", body_class="")` *(caller block)*
  Standard collapsible `<details>` with hidden browser marker and rotating Material `down` chevron.
- `select(name=None, options=None, selected=None, placeholder=None, kind="default", multiple=False, role=None, wrapper_role=None, wrapper_class="", select_class="", aria_label=None)` *(accepts `options` pairs or `caller()` block)*
  Standard `[lp-select]` wrapper + `styles.select.default` + dropdown icon. Pair with `initSelectBoxes(root)` or `new SelectBox(host)` in TypeScript.
- `checkbox(label, name=None, value=None, checked=False, kind=None, role=None, label_class="", text_class="")`
  Standard styled checkbox with custom checkmark icon (`styles.checkbox.*`).
- `format_name(details, title=False, parent=True, link=True, icon=False)` — entity title/link with optional parent breadcrumb (`name_separator()`) and icon.
- `url(details)` — canonical route URL for any entity detail dict.
- `autofill(enabled=True)`, `generate(kind)`, `desktop(title)`, `task_count(count)` — shared form/layout fragments.

### `controls.html`
- `star(starred)`, `delete(label="Delete", modal_route=None)`, `expand()`, `close(target=None, visible=True)`, `help(route=None)`, `reset(label="Back")` — icon action controls (`styles.toggle.container`).
- `page_controls(visible=False)` — standard card header `help` + `close` group.
- `column_visibility(label=...)`, `filter(label=..., visible=true)`, `task_save(updated)`, `edited_marker(route, state={})`.

### `menus.html`
- `title(label="Entity actions", margin="ml-1.5")` *(caller block)* — entity title action dropdown trigger (`lp-menu="title"`).
- `show(label, icon, target, kind="default")`, `action(...)`, `page_action(...)`, `category_action(...)`, `project_action(...)`, `automation_action(...)`, `report_action(...)`, `star(starred)`, `delete(return_url=None, label="Delete")`, `download_link(...)`, `link(...)`, `divider()`, `share_via_message(...)`, `message_user(...)`, `ask_ai(...)`.

### `manual/macros.html`
- `disclosure(title, summary, icon="overview", kind="page", role=None)` *(caller block)* — rich card disclosure for manual chapters.
- `callout(kind="info", margin_bottom=False)` (`info`/`tip`/`warning`/`success`/`error`), `code(...)`, `step(...)`, `card()`, `heading(...)`, `subheading(...)`.

### Other Specialized Shared Templates
- `filters.html` — `filter_condition`, `filter_badge`, `select_condition`, `facets_condition`, `boolean_condition`, `string_condition`, `range_condition`.
- `table.html` — `table`, `rows`, `row`, `mobile_toggles`, `table_controls_buttons`.
- `notes.html` — `visibility_selector`, `composer`, `note_item`.

---

## 2. Reusable TypeScript Helpers (`src/script/`)

### `elements/primitives.ts` (`primitives`, `wrapDateInput`, `input`, `textarea`, `checkbox`, `label`, `error`, `span`)
- `primitives.disclosure({ title, content?, open?, role?, detailsClass?, summaryClass?, bodyClass? })`
  Returns `{ details, summary, body }` using `STYLES.disclosure.summary`, `STYLES.disclosure.chevron`, and `"group"` class.
- `primitives.badge({ icon?, text?, kind?, variant?: "default" | "compact" | "neutral" | "count", role?, tag?: "div" | "span", classes?, styles? })`
  Creates squarish `rounded-md` `.lp-badge` with child `<span>` for optical `text-box` centering (icon omitted when not passed).
- `primitives.select({ name?, id?, placeholder?, options?, kind?, label?, selectIcon?, data?, styles? })`
  Creates `[lp-select]` wrapper + `<select>` + dropdown icon. Follow with `new SelectBox(host).init()` or `initSelectBoxes(root)`.
- `primitives.input({ type?, label?, name?, value?, placeholder?, kind?, disabled?, required? })`
  Automatically wraps `type: "date"` with `wrapDateInput()` when a label is provided.
- `primitives.textarea(...)`, `primitives.checkbox(...)`, `primitives.radio(...)`, `primitives.label(...)`, `primitives.toggle(...)`, `primitives.loading()`, `primitives.icon(...)`, `primitives.error(msg?)`, `primitives.div(...)`, `primitives.span(...)`.

### `elements/combobox/index.ts`
- `SelectBox` — enhances `[lp-select]` `<select>` hosts.
- `initSelectBoxes(root, selector = "[lp-select]")` — mounts `SelectBox` on all unmounted `[lp-select]` hosts containing a `<select>`, syncing explicitly `selected` non-hidden options; returns `SelectBox[]` for teardown in `destroy()`.
- `FacetsBox` — remote searchable entity picker (`/l/search-index/{index}`).
- `Dropdown` — generic popover action menu (`{ items, placement, positionReference, matchReferenceWidth }`).
- `SearchBox`, `LocationBox`.

### `elements/buttons.ts` (`buttons`)
- `buttons.submit({ text, icon?, kind?, role?, data?, classes? })` — full-width primary submit button (`STYLES.button.submit`).
- `buttons.default({ text, type?, icon?, style?, kind?, role?, data?, classes? })` — general button (pass `STYLES.button.secondary`, `STYLES.button.close`, or `STYLES.button.compactCancel`).
- `buttons.active({ existingButton?, defaultText?, processingText?, processingIcon?, completedText?, completedIcon? })` — stateful button with `{ element, activate(), deactivate() }` using fixed leading icon slots (`setActionButtonSlots`).

### `elements/formatting.ts` (`formatting`)
- `formatting.name({ id, kind, name, link, parent })` — entity breadcrumb & link.
- `formatting.iconLabel({ icon, kind, content, classes, iconClasses })` — leading icon that lets wrapped text reclaim icon width.
- `formatting.date(val)`, `formatting.time(val)`, `formatting.tel(val)`, `formatting.url(data)`, `formatting.email(addr)`, `formatting.text({ kind, text })`.

### `shared/` UI Infrastructure
- `shared/icons.ts` — `createIcon(id, classes?)`, `setIcon(el, id, classes?)`, `iconDefinition(id)`, `setActionButtonSlots(btn, text, icon?)`.
- `shared/modalShell.ts` — `createModalDialog({ title, widthClass?, kind?, role?, bodyClass?, ariaLabel?, omitBody?, contentHtml? })` → native `<dialog id="modal" closedby="any">` using `STYLES.modal.*`.
- `shared/modal.ts` — `Modal`, `DeleteModal`, `HelpModal`, `OfflineModal`.
- `shared/popover.ts` — `isPopoverOpen`, `showPopover`, `hidePopover`, `overlayHostFor`, `createTriggerToggleGuard`, `positionFixedPopover`.
- `shared/toast.ts` — `showToast({ id?, message, tone?: "info" | "success" | "warning" | "error", duration?, action? })`.
- `shared/transitions.ts` — `withTransition(fn)`.

---

## 3. Curated `styles.yaml` Role Index

| Role | Style Keys | Notes |
| --- | --- | --- |
| **Badges / Pills** | `badge.default`, `badge.compact`, `badge.neutral`, `badge.count`, `badge.icon`, `form.submission.chip`, `task.chip.{editable,form,add}`, `permissions.chip.{active,muted}` | All squarish `rounded-md`; `.lp-badge` provides optical `text-box` centering. |
| **Disclosures** | `disclosure.summary`, `disclosure.chevron` | Pair with `class="group"` on `<details>` and `render_icon("down", styles.disclosure.chevron)`. |
| **Selects** | `select.wrapper`, `select.default`, `select.icon`, `select.button`, `select.heading`, `select.container` | Wrap in `[lp-select]` and enhance with `SelectBox`. |
| **Inputs & Labels** | `input`, `textarea`, `checkbox.{container,default,icon,label}`, `radio.{default,label,fieldset.{row,column,grid}}`, `label.{default,column,row,sectionHeading}` | Always pair `autocomplete="off" data-1p-ignore` on non-auth text inputs. |
| **Buttons** | `button.{submit,secondary,close,actionRow,compactCancel,group,autofill}`, `toggle.{container,plain,tabAction}`, `nav.{button,mobileButton,desktopButton}` | Explicit `type="button"` or `type="submit"`. |
| **Segmented Controls** | `task.schedule.{seg,segOption,srInput}`, `filterBar.{seg,segOption,srInput}`, `permissions.{seg,segOption,srInput}`, `home.{reportFilterSeg,reportFilter,reportFilterInput}` | Squarish `0.375rem` options inside tinted tracks (`forms.css`). |
| **Cards & Sections** | `card.{primary,secondary,image}`, `section`, `home.{section,form,toggle,listToggle,expandIndicator,linkIndicator}`, `form.{default,tools,header.{container,title,controls}}` | Use `border-base-light/50`, `bg-surface` / `bg-kind-bg`, `rounded-md` / `sm:rounded-lg`. |
| **Modals & Popovers** | `modal.{wrapper,content,header,dialog,dialogHeader,dialogBody,actions}`, `dropdown.{panel,menu,divider,empty,option.{action,flow,clear,multiple}}`, `toast.{region,item,action,dismiss}` | Native `<dialog>` and `[popover]` top layer. |
| **Links & Messages** | `link.{default,emphasized,title,alternate}`, `message`, `messages.empty.{container,title,body,action}`, `files.empty.*` | Kind-aware colors via `data-kind`. |
