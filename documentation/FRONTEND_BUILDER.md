# Frontend Builder

The form builder (`src/script/views/builder/`) is a drag-and-drop interface for creating and editing form schemas. It lets users add form elements, configure their settings, set up conditional visibility/status rules, define table columns and select/radio options, and preview the rendered form. Name, schema, static HTML and local images belong to one browser draft and are published together on explicit Save.

## Architecture

```
FormBuilder
  ├── ComponentsPanel   (palette of draggable element types)
  ├── ModelPanel         (the form model -- draggable element list)
  ├── ElementSettings    (settings panel for the selected element)
  ├── FormSettings       (form-level generation/restriction/settings panel)
  ├── ConditionPanel     (overlay for editing conditions/options/columns)
  │     └── Condition instances (visibility, status, options, columns, html)
  ├── Header             (form name, save button, preview toggle)
  ├── SearchBox + OfflineModal (standalone shell services)
  └── Sortable instances (drag-and-drop via SortableJS)
```

The builder is a standalone view -- it does not use the Core/Component/Widget system. It manages its own click handler, element selection, and schema state.

`views/builder/config.ts` owns the dependency-free `CONFIG` export used by the
palette, model, field settings, and condition controls. It defines available
components, input and table-column choices, links, and presentation/settings
defaults. Leaf controls import ID and endpoint helpers directly from their
shared owners. Condition modules remain lazy through the literal registry in
`conditions/loader.ts`.

Below the `lg` breakpoint, the builder layout is hidden and the existing
Desktop Only notice is shown. This prevents the desktop columns from creating
horizontal overflow behind the notice.

## FormBuilder (`builder.ts`)

The main controller class. Owns the element map, sortable instances, all panel
references, the global SearchBox mounted for this standalone view, and its
OfflineModal.

### State

| Property | Description |
|---|---|
| `elements` | `Map<id, {item, schema, settings}>` -- all form elements. Order matches the form layout. |
| `selectedElement` | The currently selected element entry from the map |
| `sortables` | `{model, components}` -- SortableJS instances |
| `schemaElt` | Hidden `<input name="schema">` that holds the serialized JSON |
| `draft` | `BuilderDraft` owns the saved baseline, current snapshot and bounded Undo/Redo history. |
| `htmlFields` | Static content keyed by field ID; local image references resolve to browser blobs for preview. |

### Initialization

1. Parses the existing schema from the hidden input (or from `data-schema`)
2. For page-type forms, ensures `name` and `description` fields exist (from `PAGE_DEFAULTS`)
3. Creates `ModelElement` DOM nodes and element entries for each schema item
4. Initializes SortableJS on both the components palette and the model panel
5. Sets up the global click handler

Search initialization may finish after the rest of the view. The Builder
stores the instance before awaiting initialization; teardown destroys it
immediately, and the late completion path destroys it again safely rather than
publishing. OfflineModal enablement similarly uses one removable trigger
listener.

### Schema Management

**`updateSchema(silent, group)`** -- serializes all element schemas (in map order) to JSON, writes the hidden input and records form edits. Typing in one field setting can share a history entry. Document content uses `setHtml()` → `BuilderDraft.updateHtml()` instead: it updates HTML, revision and dirty status without copying or comparing the schema on every editor update.

**`updateSchemaOrder()`** -- rebuilds the elements map in DOM order (defaults first, then model panel children). Called after drag-and-drop reordering.

### Element Lifecycle

**`createElement(schema)`** -- generates a unique ID if needed, creates the `ModelElement` DOM node and settings panels, and adds the entry to the elements map. Returns the DOM element.

**`selectElement(id)`** -- sets `selectedElement`, highlights the item in the model panel, and shows its settings.

**`removeElement()`** -- stages removal of an element and repairs its conditions as an undoable draft change via the **Replace or Delete** panel (help topic `form_element_changes`). Conversion retains the field ID; removing saved options/columns also triggers migration on Save; reserved Page fields remain protected. Delete commits in one transition and guards against selection changing before commit.

**Replacement compatibility rules:**
- Available conversions come from the backend's schema-only catalog against the
  saved source field (never scanning submissions), so repeated draft edits
  cannot offer a conversion Save would reject.
- Deterministic conversions: Text input → any input subtype; typed inputs
  (Number/Email/Phone/Date/Time) → Text/Textarea; Checkbox → Text/Radio (seeding
  `True`/`False`); External link → Text/Bookmark; Location → Text; Radio ↔
  Select (preserving option IDs) or Text; Table/Todo → Textarea (Markdown,
  preserving Todo check state).
- AI conversions (require Create AI access; accept optional per-field migration
  instructions up to 4,000 chars that participate in Form Undo/Redo and travel
  as migration intent without entering the schema): multiline Text → Todo List
  or Table.
- Non-convertible types (Delete only): Internal link, Signature, Document
  (HTML), and Status.

**Undo/Redo boundary (`BuilderDraft`):**
- Keeps up to 100 schema/name/order commands (restoring selection; generated
  schemas are one command). Undo after Save creates a new draft and never
  reverts saved submission values.
- Document HTML text/formatting/image edits belong to the editor's own Undo
  stack and neither add Form history nor clear Form Redo (only adding/removing a
  Document field is a schema command). Generated replacement HTML applies
  through the editor's history and is rejected if the draft changed while
  pending. Ordinary Save and draft rebuilds retain editors for surviving
  Document fields.

### Saved representation changes

The conversion catalog depends only on schemas. Opening Replace or Delete or selecting a
conversion never enumerates submissions or displays affected-value counts.
`draftPayload()` attaches versioned migration intent to Save when required; the
server independently classifies and validates the change. Invalid deterministic
values and unmatched options are cleared. Supported AI conversions use
synchronous utility-model batches after Save; no AIReport is created. The server
requires Form edit access, site AI entitlement, and visibility of every attached
live Page/Task for AI conversions. Manual deterministic migrations retain their
Form-only authority.

Save stages a durable `form-change` job and pauses editing (`Save` stays
`aria-disabled` across acknowledgement and reload; no cancellation control).
`FormChangeStatus` polls authoritative status through `PollingCoordinator`:
polling pauses when hidden/offline, keeps bounded 10-minute polling while
visible in an unfocused window, and forces a fresh post-return poll so stale
in-flight reads cannot mask completion. Reload restores the pending draft
(status routes are non-cacheable). Failures after application starts retain the
Form lock with inline Retry; initial visibility/staleness rejections release the
lock and preserve the local draft. The prior definition stays published until
all live submissions reach the target generation. See
[BACKEND_JOBS.md](BACKEND_JOBS.md#form-changes).

Page and active Task forms show a read-only **View changes** modal for stored
`pre_migration` values (changed values/cells only, cleared by a subsequent save,
completion, or reopening). Completed Tasks use the editor-only
original-submission flow in [FRONTEND_ELEMENTS.md](FRONTEND_ELEMENTS.md).

### Drag and Drop

Two linked SortableJS groups:

- **Components palette** (`pull: "clone"`, `put: false`): clones element types into the model. The `onMove` handler prevents adding duplicate unique elements (status, signature, bookmark).
- **Model panel** (`pull: false`, `put: true`): receives clones from the palette. `onAdd` creates the real element entry and selects it. `onUpdate` reorders the schema.

### Conditions

**`showCondition(name, index)`** -- loads or retrieves a condition editor for the given schema property (`visibility`, `status`, `options`, `columns`, `html`). Opens it in the condition panel. The `index` parameter determines whether it's creating new (-1) or editing existing.

Async condition loading and initialization retain the selected element as the
publication owner. If selection changes or the Builder is destroyed, a newly
loaded condition is destroyed instead of being opened.

**`getEligibleConditionTargets()`** -- returns checkbox, radio, and select elements (excluding the selected element) as potential visibility/status condition targets.

## Panels

### ComponentsPanel (`panels/components.ts`)

The left sidebar showing available element types. Elements are draggable into the model panel.

### ModelPanel (`panels/model.ts`)

The center panel showing the current form layout. Each element is rendered as a `ModelElement` -- a simplified visual preview (disabled inputs, labels, badges for table columns).

**`ModelElement`** is a registry of factory functions, one per element type. Each creates a styled `<div>` with the element's icon, label, and type-specific preview (input fields, radio buttons, select dropdowns, table column badges, etc.). Todo lists intentionally render only their title in the builder model. These are display-only -- the actual form elements are rendered separately for preview.

**Default elements** (`name`, `description` for page forms) appear in a separate panel above the model and cannot be deleted or reordered relative to custom elements.

**`focusItem()` / `blurItem()`** -- when editing a condition, the model focuses on just the selected element (hides others) and removes its minimum height so the outline fits that element. On close, all elements and the normal drop area height are restored.

### ElementSettings (`panels/elementSettings.ts`)

The right sidebar showing settings for the selected element. Settings are
determined by `CONFIG.DEFAULT_SETTINGS[type]` -- each element type has a list
of setting names, and each name maps to a `SettingsElement` factory function.

**Available settings:**

| Setting | Creates |
|---|---|
| `title` | Text input for the element title |
| `placeholder` | Text input for placeholder text |
| `visibility` | List of visibility conditions with add/edit/remove |
| `status` | List of status message conditions with add/edit/remove |
| `options` | List of radio/select options with add/edit/remove |
| `columns` | List of table columns with add/edit/remove |
| `input` | Input subtype radios for new fields; replacement guidance after Save |
| `location` | Radio group to select link type (internal/external) |
| `required` | Checkbox |
| `multiple` | Checkbox (select elements) |
| `checked` | Checkbox for default checked state |
| `editor` | Toggle to open the rich text editor |
| `deleteButton` | Replace or Delete button opening the conversion/removal panel |

New inputs can change subtype directly until their first Save; saved inputs
direct users to **Replace or Delete** (and protected Page fields disallow type
changes). Settings changes delegate to `_set*` methods that update the schema
and model DOM in real time.

### FormSettings (`panels/formSettings.ts`)

The form-level settings panel handles AI schema generation and form access
restrictions.

**AI generation**: Single-flight `FormController` submitting the current schema,
HTML draft, saved baseline, draft revision, and request identity to
`ENDPOINTS.createSchema`. Validated additions, exact-ID edits, and HTML sidecars
apply locally as one unsaved Undo command without writing Form/content assets;
existing images keep their draft attributes before sanitization. A changed
draft, canceled request, or destroyed view rejects late responses (preserving
the prompt for retry); no-op responses leave dirty state, Undo history, and open
editors untouched.

Group restrictions and the owner checkbox are local drafts. Save Restrictions
submits the complete snapshot in one PUT, using the standard `FormController` spinner
and error state. Adding or removing a group does not autosave. Failed saves keep
the draft available for retry; duplicate submissions share one pending request.

### ConditionPanel (`panels/condition.ts`)

An overlay panel that opens over the model when editing conditions, options, columns, or the HTML editor. Disables drag-and-drop while open and focuses the model on the selected element.

Opening and closing a panel does not add empty lists to the schema or mark the
Form unsaved. Option, column, visibility and status lists are created only when
the user explicitly adds an entry.

**Save flow**: validates the condition, pushes/updates the schema property, rebuilds settings, and updates the model preview.

### Header (`panels/header.ts`)

Controls for the form name (inline editable), save button, and preview toggle.

**Form name**: Click to edit, blur or Enter to finish the local edit. Escape reverts. Changes mark the form as unsaved.

**Preview toggle**: Creates a `FormRenderer` instance with the current schema and renders a live preview of the form. Expands the builder layout and hides the model panel while previewing.

Preview rendering uses a generation guard. A renderer that finishes after a
new toggle or Builder teardown destroys its detached resources and cannot
reopen the preview.
The Preview switch keeps keyboard focus and a visible outline in both states.

**Save button**: Single-flight publication of the full name/schema/HTML/image
snapshot, saved baseline, and request identity (the backend deduplicates retries
before consuming image uploads and rejects stale baselines).
- Stays focusable with `aria-disabled` (and `aria-busy` while pending) when
  clean, in flight, offline, or migration-locked so keyboard focus survives
  acknowledgements and offline/reconnect cycles.
- Only an explicit success response acknowledges the submitted snapshot (newer
  edits stay unsaved). When acknowledged content matches the live display, Save
  preserves open editors/settings/buffers in place and refreshes restrictions,
  falling back to full restore only when server normalization or saved image
  URLs alter the draft.
- Copy creates a separate Form from the current draft with independent assets
  without saving the source. Failures report to the live region and release the
  button for retry; terminal Copy navigation does not restore the old button.

Readonly builders keep the component palette, settings, schema manipulation,
and preview interactions available for exploration. Persistence controls are
omitted, and a persistent notice beneath the title explains that changes will
not be saved. Temporary builder feedback continues to use the separate
notification element.

## Conditions System

Conditions are property editors that open in the ConditionPanel. Each condition type is lazy-loaded from `conditions/loader.ts`.

### Base Classes (`conditions/base.ts`)

**`Condition`** -- base class for all condition editors. Creates a target container, header (with help/close buttons), progress section, and submit button. Uses a `FormController` for error display and submit state. Manages a `Map<name, element>` of progressive option inputs and a `destroyables` array for cleanup.

**`ConditionTarget`** -- extends `Condition` for conditions that reference another form element (visibility, status). Adds:

- **Target select**: A `SelectBox` dropdown of eligible condition targets (checkbox, radio, select elements)
- **Checkbox target**: For checkbox targets, auto-completes with "is checked"
- **Value chooser**: For radio/select targets, shows a dropdown of their options

### Condition Types

| Type | Key | Extends | Purpose |
|---|---|---|---|
| `Visibility` | `visibility` | `ConditionTarget` | Show/hide element based on another element's value |
| `Status` | `status` | `ConditionTarget` | Display a status message based on another element's value. Adds a text input for the message. |
| `Options` | `options` | `Condition` | Add/edit radio or select options. New options receive a value once; relabeling preserves the existing value. |
| `Columns` | `columns` | `Condition` | Add/edit table columns. New columns receive an ID once; title edits preserve it. Saved column representations cannot change. |
| `HtmlEditor` | `html` | `Condition` | Opens a builder-owned `DraftDocument` rich-text editor and expands the layout. Only initializes once. |

`DraftDocument` reads and updates the builder's HTML state. Images stay in a
browser-local blob registry until Save or Copy; temporary preview URLs are
revoked during teardown. Blur, hide, reconnect and condition destruction do
not publish HTML or initiate document checkpoints. Failed loading preserves
the unavailable state instead of substituting blank content.

### Progressive Disclosure

Conditions use a progressive UI pattern -- each step reveals the next input:

1. Select a target element (visibility/status) or column type (columns)
2. Choose a value or enter a name
3. Submit button appears when `this.complete = true`

The `showProgress()` method is called after each step to check if new inputs should be shown and whether the form is complete.

## Teardown

`FormBuilder.destroy()` is idempotent and owns the complete standalone view
inventory: SearchBox, OfflineModal, Components/Model/Settings/Condition/Form
Settings/Header panels, EntityMenu, active element conditions, draft editors,
local image URLs, and the document click listener. Panel classes remove the exact
delegated listeners they installed and destroy Sortable/combobox/form/modal
children. Conditions destroy their current `FormController`, child controls, and
feedback timers; rebuilt column editors replace their exact `updated` handler
instead of accumulating listeners. Async saves and mutation responses may
finish, but re-check destruction before changing connected UI or navigating.

## Config (`config.ts`)

Static configuration for the builder:

| Key | Description |
|---|---|
| `FORM_COMPONENTS` | Available element types for task forms, including the task-only todo list |
| `PAGE_COMPONENTS` | Available element types for page forms (adds bookmark; excludes html, status, signature, and todo lists) |
| `INPUTS` | Input subtypes (text, tel, number, email, date, time) |
| `TABLE_COLUMNS` | Column types (input types + external link, checkbox) |
| `LINKS` | Link types (external, internal) |
| `DEFAULT_SETTINGS` | Settings list per element type |
| `PAGE_DEFAULTS` | Default `name` and `description` schemas for page forms |
