# Frontend Editor

The editor system (`src/script/elements/editor/`) provides a rich text document editor built on TipTap (ProseMirror). It supports two modes: collaborative editing with Yjs CRDT synchronization, and independent editing for standalone document fields.

## Architecture

```
Widget (CollaborativeDocument or IndependentDocument)
  ├── Editor (TipTap)
  │     ├── StarterKit (bold, italic, lists, links, etc.)
  │     ├── Extensions (custom content, paste handling, tracked ranges)
  │     └── Collaboration (Yjs -- collaborative mode only)
  ├── Toolbar
  │     ├── Tool buttons (OPTION_REGISTRY)
  │     ├── Menu dropdowns (FORM_REGISTRY)
  │     └── UserManager (collaborative mode only)
  └── Container (<div data-role="editor">)
```

## Document Types

### CollaborativeDocument (`collaborative.ts`)

Used for entity documents (project documents, page documents). Manages real-time collaboration via Yjs CRDT and server-side update polling.

**Initialization flow:**

1. Creates the editor container and loading placeholder.
2. Initializes the TipTap editor with collaboration extensions.
3. Creates the toolbar when not headless or readonly.
4. If the widget has a fingerprint and a view `SyncManager`, fetches remote
   state through `SyncManager.state(this)`.
5. Waits for the editor `create` event and the container `loaded` attribute,
   then calls `sync()` to apply remote/offline state for mounted editors.
6. Mounted editors wait for the next paint before they mark the container
   `initialized`; headless replay marks `initialized` immediately after editor
   creation because there is no visible surface and background tabs may pause
   animation frames.
7. The view-scoped `SyncManager` handles revisioned document polling and deltas.

**Collaboration:**

- **Yjs document**: A `Y.Doc` instance tracks all changes as CRDT operations.
- **Update queue**: Local Yjs updates are queued in `updateQueue`. `syncData`
  merges the queue into a base64 delta and includes the full base64 `ydoc`
  snapshot for the server cache.
- **Remote updates**: Document poll results contain revisioned Yjs deltas.
  `CollaborativeDocument.sync()` applies them with `"remote"` origin so they
  do not re-queue.
- **Saving**: On blur, the editor dispatches `sync-save`. `saveData` includes
  the merged delta, full `ydoc`, and rendered `html`; document HTML persistence
  happens through the `/l/sync` route when `html` is present.
- **Offline/headless replay**: `headless.ts` owns `loadHeadlessWidget(...)` and
  its registry. It lazily imports the collaborative controller to construct a
  detached document, allowing an offline record to merge and replay even when
  the widget is not mounted on the current route. `SyncManager` retains
  responsibility for initialization, remote/offline state, replay, and cleanup.

**State encoding:** Yjs state vectors and updates are serialized as base64
strings for transport. Shared helpers `base64ToUint8Array` and
`uint8ArrayToBase64` handle conversion. The collaborative controller imports
these and `waitForAttribute` directly from `shared/utilities.ts`; sync service
acquisition remains lazy through the view.

### IndependentDocument (`independent.ts`)

Used for standalone rich text fields (e.g. HTML form elements). No collaboration, no Yjs -- just TipTap with history (undo/redo).

Static Form HTML is an executable `innerHTML` boundary. New editor writes are
cleaned by the Form-content server policy before storage, and every GET/JSON
projection is cleaned again so legacy stored values remain safe without a
global migration. Only images owned by that Form field survive; their URLs and
bounded width/float/alignment layout are canonicalized. External images,
active markup, event attributes, arbitrary classes, and arbitrary CSS are
removed.

The editor remains inert until its GET returns `ok`. A failed initial load does
not publish blank content or set `loaded`; it shows an inline Retry action. The
authoritative response becomes `acknowledgedContent` only after successful
load.

`flush()` compares normalized editor HTML with that acknowledged baseline and
returns `Promise<boolean>`. PUTs are serialized. If content changes while a
request is active, the latest value is coalesced into one follow-up PUT. Only an
`ok` response advances `acknowledgedContent`; a failed response retains
`dirtyContent` and exposes the same inline Retry action.

TipTap's empty forms (`<p></p>` and `<p><br></p>`) normalize to `""`. Sending
that value is an intentional clear and causes the form HTML asset to be deleted
by the backend. Empty content is therefore different from an omitted save.

Blur starts a keepalive-compatible flush. Payloads whose encoded JSON body
exceeds 64 KiB fall back to an ordinary PUT; eligible keepalive delivery remains
best effort and shares the browser's request quota. The owning `FormBuilder`
also flushes registered independent documents when the view becomes hidden and
after connectivity recovers. `destroy()` performs cleanup only; it never starts
an unowned save, does not block navigation, and does not create an IndexedDB
draft.

### Shared Behavior

Both document types:

- Create a container div with `data-role="editor"` and the editor styles
- Wait for content to load before allowing edits (via the `loaded` attribute)
- Save on blur (with a `requestAnimationFrame` check to skip if focus moved to the toolbar or a dropdown)
- Have `destroy()` methods that clean up the editor, toolbar, and (for collaborative) the Yjs document

Independent documents expose `hide()`/`show()` for tab visibility and delegate
final flush ownership to `FormBuilder`. Collaborative documents leave
visibility and final save behavior to the widget/component lifecycle plus
`SyncManager`.

## Document versions (`versions.ts`)

Collaborative documents own a `DocumentVersions` controller. History selections
open an isolated read-only editor with **Back to current** and **Restore this
version** controls. The hidden current editor continues syncing. Restoration
first pins its current HTML, then makes one replacement edit in its existing Yjs
document. Failed pin saves leave the current document untouched.

The history menu also offers **Storage backups**, a paginated, dated list loaded
only on request. Selecting a backup downloads one retained generation into the
same preview; restoring it follows the same recovery-pin flow. Expired backups
show an error rather than loading current content in their place.

Remote replacements carry a recovery-pin reference in the CRDT. Active editors
and headless replay preserve local drafts before merging them, then active
editors display a dismissible notice linking previous/recovered content. See
[document sync](SYNC_DOCUMENTS.md#versions-and-recovery) for persistence and
concurrency details.

## Editor Construction (`editor.ts`)

Three factory functions create TipTap `Editor` instances with shared extension configuration:

Private `createFormattingExtensions()` and `createEditingExtensions()` helpers
construct the common blocks. Each call creates fresh arrays and configured
extensions. The factories retain StarterKit history settings and constructor
options explicitly; collaborative setup inserts Collaboration and remote-change
highlighting between the common blocks, then appends mentions. Its Yjs document
and undo-origin set remain local to that editor instance.

**`collaborativeEditor(target, ydoc, editable = true)`** -- includes `Collaboration` extension (Yjs), `FlashRemoteChanges`, disables built-in history (Yjs handles undo).

**`independentEditor(target, content)`** -- enables built-in history, no
collaboration extensions. Initial HTML is passed to the editor constructor so
loading it creates no Undo step; the first Undo only reverses a user edit.

**`previewEditor(target, content)`** -- a read-only history/backup preview with
the document formatting and mention extensions, without collaboration or undo.

The document editors include: `StarterKit` (with underline; built-in links and code blocks replaced by custom extensions), `CustomLink`, `Typography`, `TableKit` (with column resizing on fine-pointer editable views), `Color`, `TextStyle`, `TextAlign`, `Superscript`, `Subscript`, `Youtube`, `CustomImage`, `FontFamily`, `Callout`, `CustomCodeBlock`, `Details`, `DetailsSummary`, `CharacterCount`, `TrackedRanges`, `SelectionHighlight`, `MarkdownSource`, `EditorPaste`, `ImageUploadPlaceholder`, and `TabCharacter` (code-block indent/outdent). Collaborative and independent toolbars also mount `SelectionBubbleMenu` (selection-triggered formatting on fine-pointer devices), `SlashCommandMenu` (`/` block insertion), `ImageUploadController` (direct paste/drop image upload with non-persisted placeholders), `ImagePopover` (click-selected image floating bar, drag-to-resize handles, and inline alt text / captions on fine-pointer devices), and `TablePopover` (caret-triggered floating table controls on fine-pointer devices).

## Custom Extensions (`extensions/`)

### Callout and Collapsible Toggle (`callout.ts`, `details.ts`)

- **`Callout`**: Block container (`content: "block+"`) with `kind` (`"note" | "tip" | "warning"`). Serializes to pure semantic `<aside data-type="callout" data-callout="...">` (preserved by the narrow, Form-content, and public-document sanitizers and `document_crdt.py`). Editable editors mount a NodeView with a click-to-cycle badge (`Note → Tip → Warning`), `Backspace` unwrap at the start of the first paragraph, and double-`Enter` / `Mod-Enter` exit; read-only and public renders use plain `<aside>` markup with CSS-only labels.
- **`Details` / `DetailsSummary`**: Collapsible block (`content: "detailsSummary block+"`, `detailsSummary` restricted to `inline*` so headings cannot nest inside `<summary>`). Serializes to native HTML5 `<details [open]><summary>...</summary>...</details>` so read-only and public pages work natively with zero JS. Editable editors wrap it in a custom NodeView with a dedicated chevron toggle (preventing native `<summary>` click/Space interference), auto-open collapsed toggles when selection or Document Outline jumps inside, and support `Enter` jump/split from summary, `Backspace` unwrap, and double-`Enter` / `Mod-Enter` exit.
- **`CustomCodeBlock` (`codeBlock.ts`, `codeLanguages.ts`, `syntaxHighlight.ts`)**: Extends TipTap's `CodeBlock` with a quiet header bar holding a native language `<select>` (read-only label on previews/public pages) and a one-click **Copy** button. Includes non-highlighted `Plain text` and `Prompt` (`data-language="prompt"`, wrapped proportional prose on a soft card surface with decorated single-line `` `inline code` `` spans and `Mod-e` backtick toggling) options alongside 20 curated highlightable languages. Serializes cleanly as `<pre><code class="language-...">` (preserved by backend HTML sanitization, `document_crdt.py`, and Markdown projection). Syntax highlighting (`highlight.js/lib/core`) lives in the lazy `editor-syntax` chunk and is dynamically imported only when a document contains a highlightable code block (or when a public page has `<pre><code>` via `shared/publicCodeBlocks.ts`), rendering as non-persisted ProseMirror inline decorations so Yjs and saved HTML stay clean.

### CustomLink (`link.ts`)

Extends TipTap's `Link` extension to normalize internal application links.
Same-origin links are saved without the origin, open in the current tab, and
receive a `text-*` class based on the first route prefix. For example, a link to
`https://example.test/pages/abc` on the same origin is saved as `/pages/abc`
with `class="text-page"` and no `target`. TipTap's built-in click opener is
disabled so `CustomLink` can keep internal links in the current tab while
external links still use a new tab.

### CustomImage (`image.ts`)

Extends TipTap's `Image` extension with width, float, alignment, and optional caption attributes. Renders uncaptioned images as bare `<img>` elements with inline layout styles and captioned images as semantic `<figure data-type="image" style="..."><img><figcaption>...</figcaption></figure>` blocks so width, alignment, and float apply to the image and caption as one unit.

**Attributes:**

| Attribute | Default | Description |
|---|---|---|
| `caption` | `null` | Optional sanitized plain-text caption (up to 500 characters) |
| `width` | `"100%"` | Image/figure width as percentage |
| `float` | `"none"` | CSS float (`left`, `right`, `none`) |
| `alignment` | `"center"` | Horizontal alignment when not floating |

**Commands:**

| Command | Description |
|---|---|
| `setImageWidth(delta)` | Adjust width by delta percentage (clamped 10-100%) |
| `setImageWidthPercent(width)` | Set exact percentage width (clamped 10-100%) |
| `setImageFloat(float)` | Set float direction, resets alignment to center |
| `setImageAlignment(alignment)` | Set alignment, resets float to none |
| `setImageAlt(alt)` | Set sanitized alt text (up to 500 characters) |
| `setImageCaption(caption)` | Set or clear sanitized caption text (up to 500 characters) |

Uses a custom `addNodeView()` that renders an `<img>` when uncaptioned or `<figure data-type="image"><img><figcaption>` when captioned, updating attributes in-place without recreating DOM while the caption presence is unchanged.
`renderHTML()` exports the same inline layout CSS used by that node view.
Width, float, alignment, and captioned `<figure>` markup are preserved by the
editor parser, `document_crdt.py`, Form-content sanitizer, and public-document
sanitizer (which strips orphan `<figure>`/`<figcaption>` elements if an unowned
image is rejected); raw layout attributes are not exported. Both collaborative
documents and independent/Form Document fields use this serialization.

### FlashRemoteChanges (`remote.ts`)

A ProseMirror plugin that briefly highlights text inserted by remote collaborators. When a Yjs update arrives with `y-sync$` metadata, the plugin diffs the old and new document text, finds changed regions, and adds inline decorations with the remote user's color over a translucent highlight wash. Decorations gently fade in, hold briefly, and dissolve back to normal text over 2.2 seconds (`FLASH_FADE_DURATION_MS = 2200`, respecting `prefers-reduced-motion`) before removal.

**How the diff works:**

1. For each transaction step, extracts text before and after
2. Finds the changed region via prefix/suffix matching
3. Maps text positions to document positions using a position map
4. Maps through remaining steps to get final positions
5. Creates inline decorations on the changed text nodes

### SelectionHighlight (`highlight.ts`)

Preserves the visual selection highlight when focus moves away from the editor
(e.g. to a toolbar form). Its saved selection uses the shared `TrackedRanges`
extension so document edits continue to map it correctly. Provides commands:

| Command | Description |
|---|---|
| `setSelectionHighlight()` | Saves the current selection range and shows a blue highlight decoration |
| `clearSelectionHighlight()` | Removes the highlight |
| `getSelectionHighlightRange()` | Returns `{from, to}` if a highlight is active |

### TrackedRanges (`trackedRanges.ts`)

Maintains independently named ProseMirror ranges across local, remote, and
appended transactions. A range can be registered on the same transaction that
creates its content, avoiding a selection-position guess after collaborative
normalization. Selection highlighting, AI insertion, and Markdown paste
replacement share this range mechanism.

### MarkdownSource and EditorPaste (`markdownSource.ts`, `paste.ts`)

`EditorPaste` conservatively detects Markdown, literal HTML source, and likely
soft-wrapped prose in plain-text clipboard data. Rich HTML clipboard payloads
keep the browser/TipTap paste path. Detected plain text is inserted immediately
as an editable `MarkdownSource` node, which is visually code-like but uses a
light document background and persists as a distinct document node.

The toolbar displays a nonmodal decision form for that tracked source block:

- **Convert** posts the source to the authenticated internal `/l/markdown`
  route and replaces exactly the tracked block with the returned sanitized
  editor HTML.
- **Keep as text** (or `Escape`) closes the prompt and unwraps the temporary
  source block back into normal plain-text paragraphs.

Conversion uses the backend's shared Markdown renderer, also used by Markdown
file previews. It removes source newlines from flow text before TipTap's
whitespace-preserving HTML insertion, while preserving fenced code and explicit
Markdown hard breaks. GFM task-list syntax is normalized to TipTap's
`taskList`/`taskItem` markup and displayed with native checkbox controls. The
backend owns parsing and sanitization; the frontend only detects candidate text
and manages the explicit decision and range-safe replacement. If the source
changes during an active conversion, the request is discarded and the user can
convert the updated text again.

AI document text is model-authored Markdown. The server normalizes returned
workspace references, renders it through this same Markdown pipeline, and
returns sanitized editor-compatible HTML; models do not author editor HTML.

Anonymous public Pages use a separate, narrower presentation policy. They keep
the semantic document subset and page-owned images but omit private-editor
features such as arbitrary styling, external images, mentions as identity
nodes, controls, YouTube embeds, and other active content. Private Yjs content
is not migrated by public rendering.

## Toolbar (`toolbar.ts`)

The toolbar is shared between both document types. It creates tool buttons and dropdown menus, manages toolbar forms (color picker, image settings, link insertion), and tracks the active editor state.

Feature configuration lives beside the toolbar in `elements/editor/config.ts`:
`TOOLBAR_TOOLS`, `TOOLBAR_MENUS`, `IMAGE_GROUPS`, `COLOR_MENU`, `FONT_MENU`, and
`USER_COLORS`. This module contains only configuration data. Toolbar options
remain lazy through the literal registries in `options/registry.ts`.
Editor commands, extensions, and the independent controller import shared
helpers directly from their endpoint, request, error, query-lifecycle, utility,
or modal owners.

### Initialization

1. Creates a container div with toolbar styles
2. Loads primary tool buttons from `TOOLBAR_TOOLS` config (via `OPTION_REGISTRY`)
3. Loads dropdown menus from `TOOLBAR_MENUS` config
4. Creates a `UserManager` (for collaborative mode)
5. Binds delegated submit handler, editor click/key listeners, and document capture-click dismissal for toolbar forms

`Ctrl-K` / `Cmd-K` opens the link form while focus is inside the editor, and `Ctrl-F` / `Cmd-F` (or `Ctrl-H` / `Cmd-Alt-F`) opens the lazy-loaded in-editor Find & Replace bar. Clicking or tapping outside the toolbar closes non-persistent forms (`addLink`, `addImage`, `addYouTube`, `generateText`, `pinVersion`); the toolbar checks `Core.isDragging` before closing so drag-selection does not immediately dismiss the form. Forms that stay open alongside editor interaction (`setColor`, `setFontFamily`, `setImage`, `findReplace`) opt out via `usedWithEditor = true`. Trailing toolbar utility buttons (`[data-role="toolbar-utilities"]`) expose Find & Replace, Document Outline (`options/documentOutline.ts`, auto-hidden when a document has no headings, anchored as a popover in normal mode and docked in the left gutter during wide Focus Mode), and Toggle Focus; Find & Replace and Document Outline live in the lazy `editor-dialogs` chunk.

The live save indicator (`[data-role="save-status"]`) renders as a floating text-only translucent badge anchored just below the bottom-right corner of the sticky toolbar (`pointer-events: none`), keeping toolbar wrapping completely independent of save state across desktop, split-layout, mobile, and fullscreen focus viewports. It stays hidden while reading (`idle`) or actively typing (`dirty`), shows `Saving…` during sync, displays `Saved` briefly before hiding automatically, and shows a calm `Queued` badge when changes are queued locally for sync later (`offline`/`error`).

### Deferred Document AI (`aiStatus.ts`)

Both `generateText` (simplified to a prompt with inline **Append** / **Inline** radios plus an optional selection-focus chip, or direct HTML replacement in Form Builder drafts) and `addImage` (AI image generation) queue `document-ai` deferred jobs. Submitting flushes pending local edits, resets and closes the form immediately, and displays a quiet text-only status line in the toolbar (`DocumentAIStatus`) showing phase, elapsed time, and a red **Cancel** action; completion text (`AI edit applied` / `AI image added`) auto-hides after a brief delay. Collaborative Pages and Projects persist updates server-side via CRDT (auto-pinning a `"Before AI edit"` version on replacement) and immediately pull the update via `SyncManager.pull(...)` (even when the browser window is unfocused side-by-side); Form Builder drafts fetch the completed payload from `/assets/<key>/document/ai/<job_key>` and apply it directly to the draft editor.

### Option and Form Registries (`options/registry.ts`)

**`OPTION_REGISTRY`** maps command names to lazy-loaded toolbar button/menu item modules. These handle simple toggle commands (bold, italic, lists, undo/redo) and one-shot commands (heading, alignment, horizontal rule).

**`FORM_REGISTRY`** maps command names to lazy-loaded toolbar form modules. These provide inline forms that appear below the toolbar for more complex operations:

| Form | Purpose |
|---|---|
| `setColor` | Color picker |
| `setFontFamily` | Font family selector |
| `setImage` | Image width/float/alignment controls (shown when an image is selected) |
| `addLink` | Link picker for typing/pasting URLs, selecting global search results, editing one existing link, or clearing a link |
| `addImage` | Image upload/URL for inserting images |
| `addYouTube` | YouTube URL input |
| `generateText` | AI text generation prompt |
| `findReplace` | In-editor Find & Replace bar (`Cmd/Ctrl+F`, `Cmd/Ctrl+H`) |

### State Tracking

On transactions (coalesced via `requestAnimationFrame`), the toolbar reads the current marks and node attributes from the editor state, enables/disables the corresponding toolbar options and Undo/Redo availability, reflects active heading/list/alignment/style/table state on dropdown triggers, and syncs the `setImage` form when an image node is selected. Editable collaborative documents also display a quiet word count and reading time below the editor when non-empty.

### Toolbar Dropdowns (`dropdowns.ts`)

`toolbarDropdown(menu, items)` creates a menu button with a `Dropdown` combobox. After creating the dropdown, it queries the rendered `[role="option"]` elements and assigns them back to the toolbar items as `.button` references, so toolbar options can update their own visual state (active/inactive).

`createMenuButton(settings)` is the shared factory for menu trigger buttons (icon + label + chevron).

## UserManager (`users.ts`)

Tracks active and known collaborators in a collaborative document to assign stable colors and author labels for `FlashRemoteChanges` without rendering a toolbar presence menu.

**User colors** are assigned from a predefined palette (`USER_COLORS` from
config). Colors are stable for the mounted document session, including after a
collaborator leaves live presence.

**`setUsers(users)`** is called by `CollaborativeDocument.sync()` after
the document poll returns a changed co-viewer list so collaborators keep stable in-memory color assignments before edits arrive.

**`remoteUpdate(userHash, user)`** is called by
`CollaborativeDocument.sync()` when a remote revision arrives. Ordinary deltas
carry their individual author hashes and a poll response supplies minimal
identity projections for the authors it references. A checkpoint snapshot
carries an author only when all compacted revisions have the same author and an
already-connected client fell behind the compaction. New clients do not flash
historical document content, and mixed-author snapshots are left uncolored
rather than attributed incorrectly. The author color and name are selected
immediately before each attributed Yjs update because the ProseMirror
decoration is created synchronously during that update. The first fragment of
each temporary highlight displays an absolutely positioned author badge and
also exposes `Edited by {name}` as a native-tooltip fallback; neither changes
editor layout.

**`getUserColor(hash)`** returns the color assigned to a user, used by `FlashRemoteChanges` to color remote edit highlights.
