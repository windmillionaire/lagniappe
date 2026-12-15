# Remote MCP Adapter and External Tool Contracts

This guide covers the Cloud Run remote MCP service (`mcp/src/lagniappe_mcp/`),
read-tool projections, file transfers, interactive artifacts, and specialized
proposal actions shared by MCP and direct REST clients.

For REST policy, security model, workflow, and code ownership, see
[AI_EXTERNAL_API.md](AI_EXTERNAL_API.md). For cURL and Python client examples,
see [AI_EXTERNAL_API_EXAMPLES.md](AI_EXTERNAL_API_EXAMPLES.md).

## Remote MCP service

Remote Streamable HTTP on Cloud Run is the only supported MCP transport. The
adapter in `mcp/src/lagniappe_mcp/` wraps the `/api/v1` REST API and owns tool
catalog caching, validation, result projection, and file transfer mechanics. No
remote argument selects a server filesystem path.

- **Identity & grants:** OAuth grants belong to the consenting Lagniappe user
  and client independently of browser sessions; clients (ChatGPT, Codex,
  Antigravity, Claude, Claude Code, Pi) can be connected and revoked separately.
  Review links still require the report creator's browser session.
- **Live catalog validation:** Workers verify the live actor on every request
  and compare the API's discovery/tool-catalog digest before reusing cached tool
  definitions for the actor's current execution capability.
- **Contract forwarding:** The API owns proposal and `file_usage` validation.
  Before `submit_plan`, MCP fetches the summary contract to confirm the
  submission target and forwards the supplied payload unchanged, preserving API
  error codes, paths, and numeric bounds without echoing submitted values.
- **Compact starters:** `answer_question` returns lightweight answering context
  without creating a Plan. `start_plan(actions=[...])` returns selected permitted
  schemas in `context.contract` (`actions=[]` returns the saved-answer schema);
  omitting `actions` returns a compact summary (`proposal_schema: null`), and
  follow-up `get_plan_contract(actions=[...], view="schema")` or `view="full"`
  loads additional schemas on the same Plan. Upload and `page_image`
  (`get_from_url`) responses return the same compact working contract plus
  `upload_inventory`, `file_checklist`, and `file_usage_schema`.

## Read tools and projections

### Application reference (`get_help`)
- Accepts exactly one of `query` (short keywords) or `topic_id` (canonical ID)
  and returns up to three complete Markdown articles with URLs and related IDs.
- Direct lookup reads packaged source without Redis; no Plan or model call is
  needed. `search_entities` remains workspace-only and excludes Help.

### Discovery and compact task lists
- `list_workspace_resources` includes the user's personal Page and accepts
  optional `category_id` / `project_id` filters to scope the inventory.
- `get_category_pages(names_only=true)` returns lightweight name/hash/kind/URL
  rows (up to 100/page) vs. 10/page for detail views.
- `get_page_tasks(id=..., compact=true)` returns active and completed tasks
  (default limit 25, max 100, cursor-paginated) with descriptions bounded to 500
  chars, without running full task serialization or loading form submissions.
  Cursors bind to viewer, page, scope, and ordered task revision snapshot.
- `get_page_details(compact_tasks=true)` uses the same compact projection for
  active tasks (`task_limit`, `task_cursor`, or `exclude_tasks=true`).
- `get_entities(ids=[...])` fetches 1–20 heterogeneous IDs in one positional
  batch. Viewable Pages and Projects include compact `document_images` metadata
  (`ref`, `mimetype`, optional `alt`/`caption`/`size`) for live embedded
  document images, and Pages with a Page Photo include `has_image: true`. Use
  `view="edit"` (or `get_page_tasks(view="edit")`) for complete descriptions,
  exact answer IDs, revisions, relationships, and shared schemas. Editable Pages
  also expose `has_image` (boolean) and `page_document_markdown` (up to 64 KiB)
  with `page_document_markdown_complete` / `page_document_markdown_truncated`
  flags.
- **Deduplicated form schemas:** Multi-entity read tools (`get_entities`,
  `query_workspace_filter`, `get_category_pages`, `get_page_details`,
  `get_page_tasks`) hoist shared attached `Form.schema` definitions into a
  top-level `schemas` map keyed by form hash reference (consistent across
  on-site AI, REST, and MCP).

### Schemas and task history
- `get_schema(id=<Page or Task>, include_values=true)` returns the schema and
  current actor-aware AI values keyed by exact field ID:
  - tables: `{"rows": [{"<column_id>": value}]}`
  - todos: `{"items": [{"text": "...", "checked": false}]}`
  - checkboxes: JSON booleans; unset fields omitted; Forms return `values: null`.
- `get_task_history(id=..., include_original=true)` adds `original_completion`
  (`{generation, schema, schema_available, values}`) for a currently completed
  Task using its saved completion schema even after live Form migration.
  Requires edit access; private raw keys are never substituted when a historical
  definition is unavailable.

## File transfers and original inspection

### Uploading files
- **Hosted clients (ChatGPT):** Call `upload_files` with attachment objects; the
  MCP service fetches and uploads bytes through the application pipeline.
- **Terminal clients (direct GCS transfer):** No local upload helper or repo
  checkout is required:
  1. Call `prepare_file_uploads(plan_id, files=[{filename, content_type, size}])`
     to receive scoped GCS resumable upload URLs (`uploads[i].session_url`) and
     an `upload_batch_id`.
  2. Upload each file directly to its `session_url` with a single HTTPS `PUT`
     (declared `Content-Type` and byte length, no `Authorization` header, no
     cookies, no redirects).
  3. Require HTTP `200` or `201` for every file, then call
     `finalize_file_uploads(plan_id, upload_batch_id)`. Timeouts, errors, or
     HTTP `308` leave the batch pending.
- Treat upload manifests as temporary credentials: save mode `600`, keep URLs
  out of CLI args, answers, and logs, and delete temp files after upload.
- Upload MIME types normalize to lowercase base media types; recognized text
  formats (including `.vcf`) decode inline for `get_file`.

### Inspecting original files (`get_file`) and document/page images (`get_document_images`)
- Extracted text is returned by default. Call `get_file(id=..., include_original=true)`
  when original bytes are needed.
- MCP returns inline media blocks for image/audio files up to 4 MiB. PDFs, other
  formats, and larger media return `delivery: {"kind": "download", "mime_type": ...}`
  with a five-minute signed `original_file.download_url` without buffering the
  file in Cloud Run.
- Fetch `download_url` with plain HTTPS `GET` (no Authorization, cookies, or
  redirects). Never persist signed URLs in answers, reports, or logs; cite the
  normal File page URL instead. Repeat `get_file(..., include_original=true)` if
  the signed URL expires.
- For Page Photos (`"page_image"`) and live embedded Page/Project document
  images (`"doc-image:image_..."` or `"image_..."`), call `get_document_images`
  with `all=true` (or omitted `images`) or specific `images=[...]` (up to 6 per
  call; `omitted_images` lists any remaining tokens when `truncated` is true).
  REST returns authenticated `preview_url` paths under
  `GET /api/v1/document-images/{entity_id}/{image_name}` serving bounded
  JPEG/PNG/WebP previews (≤1024 px, ≤512 KiB); MCP downloads those previews
  concurrently, strips `preview_url`, and returns inline `ImageContent` blocks
  indexed by `delivery.content_index`. Deploy App Engine and Cloud Run MCP
  together so the adapter recognizes `get_document_images`.

## Specialized proposal actions

### Interactive HTML artifacts (`create_artifact`)
- Dedicated flow: `start_plan(instructions=..., actions=["create_artifact"])`,
  then call MCP `create_artifact(plan_id, page, name, html)` (or REST
  `POST /api/v1/plans/{plan_id}/artifacts`).
- Multi-action plans may submit a `create_artifact` action with `data.name`,
  `data.artifact_html`, and `data.page` or `data.page_action`.
- Limits: 512 KiB UTF-8 HTML (including bundled JS/CSS/data), 750 KiB total
  serialized proposal. The sandboxed File preview allows inline scripts/styles,
  blocks external subresources and Fetch/XHR, and expects `addEventListener`.

### Page Images (`page_image`, `set_page_image`, `remove_page_image`)
- Unified MCP tool `page_image` supports three operations on an existing draft
  Plan:
  - `operation: "get_from_url"`: calls `POST /api/v1/plans/{plan_id}/uploads/from-url`
    to fetch a public HTTPS `JPEG`, `PNG`, `GIF`, or `WEBP` image (at most
    10 MiB, verified via Pillow under SSRF-hardened `PAGE_IMAGE_POLICY`),
    stages it as an unattached Plan `File` (usable for either `set_page_image`
    with `file_usage: "page_image"` or inline `document_markdown` with
    `file_usage: "document_image"`), and returns `{file, plan, upload_inventory, context}`.
  - `operation: "add"`: calls `POST /api/v1/plans/{plan_id}/page-image` to
    submit a standalone `set_page_image` Plan using a staged Plan `File` or an
    existing viewable workspace `File` (supports `execute` + `operation_id` when
    enabled).
  - `operation: "remove"`: calls `POST /api/v1/plans/{plan_id}/page-image` to
    submit a standalone `remove_page_image` Plan.
- Mixed or multi-action plans (including `create_page` + `page_action`) submit
  `set_page_image` / `remove_page_image` directly via `submit_plan` (at most one
  Page Image action per Page; staged image uploads use `file_usage: "page_image"`).
- Security & atomicity: non-public users with Page `EDIT` access only; SVG,
  HTML, BMP, corrupted bytes, and payloads over 10 MiB fail fast with HTTP 422.
  Browser review renders a same-origin `/assets/...` thumbnail preview.
  Execution writes an isolated GCS object (deleted by exact generation on batch
  discard) and deletes replaced/removed blobs only after Datastore commit.
  Standard auto-execution pauses for browser confirmation on `remove_page_image`
  and whenever `set_page_image` replaces an existing `page.image`.

### File ownership & updates (`attach_file`, `update_file`, `move_file`)
- Each File has one owning Page or Task. `attach_file` binds an unowned upload
  to `entity` or `entity_action` (repeating the same attachment is a no-op;
  attaching to another owner fails and directs the caller to `move_file` or a
  URL link). Completed-occurrence evidence stays on that occurrence under its
  live Task.
- `update_file` edits an existing File's display `name` and/or `description`
  (`description: null` clears it) without re-uploading bytes, changing location,
  requiring `file_usage`, or triggering AI processing.

### Page document edits (`append_page_document`, `replace_page_document`, inline images)
- Take `page` or `page_action` plus `document_markdown`. Append adds only new
  content; replace takes the full document (use only when `page_document_markdown_complete`
  is true) and preserves a pinned previous version.
- Supports clean Markdown for Callouts (`> [!NOTE]`, `> [!TIP]`, `> [!WARNING]`),
  collapsible Toggles (`<details><summary>...</summary>` with inner Markdown),
  and ```` ```prompt ```` fenced code blocks.
- **Preserving existing inline images:** Page-owned inline images project in
  `get_entities(view="edit")` as opaque `![alt](doc-image:image_<id>)` or
  `![alt](doc-image:image_<id> "Caption")` tokens (`page_document_markdown_complete: true`).
  Keeping those tokens during `replace_page_document` preserves editor layout
  (`width`, `float`, alignment) while applying updated alt text and captions (up
  to 500 chars).
- **Inserting new inline images (Contract v12):** In `create_page.document_markdown`,
  `append_page_document`, or `replace_page_document`, embed a staged Plan upload
  (`file_usage: "document_image"`, staged via `prepare_file_uploads`/`upload_files`
  or `page_image(operation="get_from_url")`) or an existing viewable workspace
  image `File` using `![alt](doc-image:hash:<12-character-hash>)` or
  `![alt](doc-image:hash:<12-character-hash> "Caption")`. Non-public signed-in
  users only; SVG, corrupt bytes, >10 MiB files, and arbitrary external image
  URLs fail fast with HTTP `422`. Browser review renders safe same-origin
  `/assets/...` thumbnail previews. Execution copies verified bytes into isolated
  page-owned `image_*` storage (deleted by exact GCS generation on `ExecutionBatch`
  discard); staged `document_image` uploads stay unattached and are cleaned up
  when the Report is deleted. Because Contract v12 updates the shared contract
  version and `wire_schemas.json`, deploy App Engine and Cloud Run MCP together.
- Server-generated UTC timestamp/source headers distinguish Application, Email,
  Remote MCP, and External API intake from manual typing.
- Execution requires a checkpointed collaborative baseline (unsaved edits pause
  for retry; older HTML-only docs must be opened and saved once first) and
  applies as a normal CRDT edit. See [SYNC_DOCUMENTS.md](SYNC_DOCUMENTS.md#reviewed-document-edits).

### Form schema evolution (`update_form_schema`)
- Supports `add_field`, `add_select_option`, `update_field` (`schema_id` +
  partial `patch`), `remove_field`, and `reorder_fields` (`ids`) with stable IDs.
- Read the `schema_evolution` guideline and call `preview_form_schema_update`
  (`id`, `operations`, `include_values=true`, paginated `limit` 1–50 / `cursor`)
  across every cursor with unchanged operations. Restricted members block the
  entire migration with a generic admin-required error.
- Supply `baseline`, `scope_fingerprint`, and every populated AI conversion
  entry in `data.conversions` as `{entity, schema_id, source_fingerprint, value}`
  or `{..., unresolved_reason}`. Empty collections cannot implicitly clear
  populated sources.
- Supported AI pairs: `textarea → table/todo`, `table → todo`, `todo → table`
  (`todo` is Task-only; `table/todo → textarea` is deterministic). External
  execution never invokes a site model and requires no site AI entitlement.
- Proposals are capped at 750 KiB; oversized migrations must be split or run in
  the on-site Builder.
