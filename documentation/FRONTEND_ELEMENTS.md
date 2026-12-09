# Frontend Elements

`src/script/elements/` turns a form schema and submission into dynamic read/edit
fields. A `FormWidget` widget owns a `FormController`; the form owns a `FormRenderer`;
the renderer lazy-loads one `BaseElement` subclass per schema field.

```text
FormWidget widget
  -> FormController
       -> FormRenderer
            -> BaseElement subclasses
```

Form lifecycle, submit state, revision baselines, and uploads are documented in
[FRONTEND_FORMS.md](FRONTEND_FORMS.md). Comboboxes have their own guide:
[FRONTEND_COMBOBOX.md](FRONTEND_COMBOBOX.md).

## FormRenderer

`forms/renderer.ts` receives the schema, submission, target, and entity key.
`render()` creates fields through `getFormElement()`, appends them, and wires:

- read/edit toggling;
- clear controls;
- conditional visibility; and
- conditional status messages.

Visibility conditions sharing one trigger ID are alternatives; conditions on
different trigger IDs must all match. One input event computes all resulting
visibility and commits it in one `withTransition()` call. Status text updates
immediately.

The FormRenderer may replace host children only during `FormController.init()`. Server
fragment updates use the full form replacement path so nested editors, uploads,
comboboxes, and listeners have one teardown boundary. `destroy()` removes every
field and renderer listener.

## Loader and base element

`elements/loader.ts` imports a field class by `schema.type`; unknown types are
errors. `BaseElement` receives the renderer, schema, and submission and lazily
creates its DOM.

| Member | Contract |
| --- | --- |
| `elt` | Complete rendered field. |
| `read` / `edit` | Read and editable surfaces. |
| `mode` | `read` or `edit`. |
| `data` | Submitted `FormData`. |
| `cell` | Optional inline-table HTML. |
| `active(value)` | Condition matching for checkbox/radio/select fields. |
| `clear()` | Explicit reset for fields that need it. |
| `static` | Render even when readonly and empty. |
| `destroy()` | Cleanup registered resources. |

Readonly forms can be sparse or structural. Sparse mode omits empty non-static
fields. Structural mode keeps the labels and displays **Not provided**; active
permission-readonly Task forms use this mode.

## Field types

| Schema type | Class and behavior |
| --- | --- |
| `input` | Text, number, date, time, email, telephone, or URL. |
| `textarea` | Plain text; read mode preserves line breaks and spacing while wrapping long lines. |
| `checkbox` | One boolean control. |
| `radio` | Option group with row or column layout. |
| `select` | `SelectBox` over a native select. |
| `link` | Internal `FacetsBox` reference or external URL. |
| `bookmark` | External URL with fetched metadata. |
| `location` | Google Places through `LocationBox`. |
| `signature` | Canvas capture and uploaded asset. |
| `table` | Inline rows with nested field types. |
| `todo` | Ordered task checklist with add, rename, remove, and completion. |
| `html` | Static rich HTML. |
| `status` | Conditional computed messages. |

Table, Todo, Html, and Status implement their own `create()` because they do
not follow the normal read/edit field shape.

Standalone descriptions use the same textarea field and whitespace-preserving
read mode.

Location selections are verified through the Places detail endpoint before an
ID is stored. If details are temporarily unavailable, the submitted name or
address and secondary address are retained as free text with a warning; an
unverified provider ID is never persisted.

## Schema values

Common schema keys are `id`, `type`, `title`, `placeholder`, `required`,
`options`, `input`, `visibility`, `status`, `columns`, `layout`, `multiple`,
`location`, and `clear`. The canonical backend contract is in
[BACKEND_ENTITIES_PROPERTIES.md](BACKEND_ENTITIES_PROPERTIES.md#canonical-form-schemas).

Todo values use `{items: [{text, checked}]}`. Enter or forward Tab commits a
nonempty draft and opens a new one; Shift+Tab exits. The history action restores
the latest item text with all checkboxes unchecked. Completion is shown by the
checkbox; item text has no strikethrough in editable or read-only displays.

### Completed tasks and history restoration

- **History fill on reopened tasks:** Empty submission-bearing fields on a
  reopened Task can fetch and restore their most recent history value (static
  HTML, computed status, and signature assets excluded). The endpoint applies
  deterministic conversion to the current schema, returning HTTP `422` for
  unconvertible values; responses are ignored if the field was replaced or edited
  in the meantime. Every uncompletion starts with fresh answer fields while
  retaining the attached Form and task settings.
- **Post-completion schema conversion:** Completed Task forms display current
  flat answers with the current Form and never show the active-form migration
  **View changes** modal. Only when answers changed through a Form generation
  conversion do editors (never view-only users; the original-submission endpoint
  requires edit access) see an inline switch to view the original submission and
  choose whether reopening archives the original or modified submission (manual
  uncompletion without viewing the original archives the modified submission).
- **Generation-grouped history:** The History view groups rows into one table
  per Form generation (newest first). Same-generation views use the live Form
  definition; older generations use archived definitions (showing missing
  definitions as unavailable while preserving raw original answers).
- **Completion/reopening transition:** Completion and reopening wait for server
  acceptance (preserving the open widget and draft on error), then replace the
  row with a closed row in the target list in one transition and discard loaded
  widgets; opening History next lazy-loads fresh records. Ordinary Update saves
  keep the active widget open.

## Shared imports

Foundational controls import shared helpers from their concrete owners, such as
`shared/request`, `shared/errors`, `shared/utilities`, and
`shared/queryLifecycle`. Combobox internals and shared table elements follow this
convention; index sorting imports `sessionStore` directly from `shared/storage`.
Import `withTransition` directly from `shared/transitions` and recent-search cleanup
from `shared/storage`; neither is re-exported by utilities or the facade.
Application composition may retain deliberate imports from the shared facade. Preserve
existing lazy-loading boundaries and shared instances when narrowing imports;
clearer dependencies alone do not establish a smaller bundle.

## Primitives

`elements/primitives.ts` owns DOM factories for inputs, labels, badges,
toggles, icons, loading states, and submit/explain buttons. Pass semantic style
and icon IDs rather than raw duplicated class sets or Material glyph names.

Icon-only controls use two layers: the control owns interaction outline and
stacking; its direct Material span owns icon geometry. `icons.css` is the sole
owner of the icon box, glyph size, line height, and optical offsets. Component
styles may position, color, stack, or hide the icon.

## Document editor menus

Toolbar menus anchor to their own triggers (title anchoring is reserved for
entity action menus), size to content capped by the viewport, and use shared
combobox positioning (flipping alignment before shifting into the viewport while
retaining preferred placement across resize). Menu actions preserve editor
selection and delegate to existing TipTap commands and autosave (including
table insertion, row/column edits, and toggling the first row as header from any
cell). Tool descriptors in `elements/editor/config.ts` declare active-state
checks (`editor.isActive`), menu trigger states, and optional deactivation
commands so `Toolbar` and `ToolbarMenuItem` stay declarative without per-command
switches. Contextual editor overlays (`SelectionBubbleMenu`, `SlashCommandMenu`,
`ImagePopover`, `TablePopover`, `ImageUploadController`, `MarkdownPastePrompt`,
`DocumentAIStatus`, and lazy `DocumentOutline`) mount through
`EditorUIControllers` and register editor-surface DOM events and teardown with
the `EditorUI` TipTap extension (`elements/editor/extensions/ui.ts`).

## Messaging and mention elements

`MessageComposer` is a shared modal form with a single User `FacetsBox`, a
required plain-text body capped at 1,000 characters, and a stable operation ID
across request retry. Existing conversation replies use a separate inline form
whose exact conversation pair is checked by the server.

The editor's `LagniappeMention` atom and `MentionSuggestions` controller own
`@query` search, keyboard/pointer selection, and occurrence metadata. New
occurrences remain in the document's pending checkpoint/offline record until
the server accepts the document save. Readonly/public editors render saved
mentions but do not install suggestions.

## Change checklist

- Keep durable schema normalization on the backend.
- Give every field an explicit data, readonly, clear, and teardown contract.
- Evaluate conditional visibility from normalized values.
- Use primitives and semantic styles for shared DOM roles.
- Put layout/focus/native-event behavior in E2E tests; deterministic field
  algorithms may use the JavaScript suite.
