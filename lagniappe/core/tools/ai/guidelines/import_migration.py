"""Guidelines for migrating content from external tools into Lagniappe."""

IMPORT_MIGRATION_GUIDELINES = """
### Importing and Migrating Data from Another Tool

Use these rules when migrating notes, pages, databases, boards, tasks, or
attachments from another tool (such as Notion, Obsidian, Apple Notes, Trello,
Airtable, or JSON/Markdown exports) into Lagniappe.

#### 1. Inspect the Existing Workspace First
- Call `list_workspace_resources` before proposing any new Category, Project,
  Form, or Model Task.
- Call `get_category_pages(names_only=true)` (following `next_cursor` when
  `has_more` is true) on relevant Categories before creating Pages so you
  reuse existing Pages instead of creating duplicates.
- Call `get_category_forms` and `get_schema` when an existing Category or Form
  already fits the source data.

#### 2. Choose the Right Import Path
- **Direct MCP / External API Plans:** Best for rich Markdown documents,
  mixed images and file attachments, nested exports, Trello boards, Apple
  Notes, Obsidian vaults, Notion folders, and small-to-medium collections.
- **CSV / TSV via Admin → Import Data:** Best when migrating hundreds or
  thousands of uniform tabular rows (for example, spreadsheets, inventories,
  or Airtable exports). Instead of submitting dozens of large Plans, transform
  the source data into a clean UTF-8 `.csv` or `.tsv` file aligned to the
  target Form's headers (admins can download a 1-row CSV template from any
  Form or Category menu, and Page imports support a `Document` column for
  Markdown bodies) and instruct the user to upload it in **Admin → Import Data**.

#### 3. Structure-First Batching and Plan Limits
- **Plan 1 (Structure):** Propose reusable structure first — `create_form`,
  `create_category`, `create_project`, and `create_model_task` — ordered before
  dependants using `$action_id` and `depends_on`. Do not bundle large data
  imports into the same Plan as brand-new schema creation when batching is
  needed.
- **Subsequent Plans (Data Batches):** Split records safely within Plan limits
  (**100 actions**, **10 uploaded files**, and **750 KiB** proposal size per
  Plan). Keep related items together (for example, a Page with its Tasks and
  attachments, or one Category batch per Plan).
- **Use native Lagniappe primitives:**
  - `create_page` with `submission` for structured Form answers and
    `document_markdown` for long-form notes/articles (embed verified raster
    images via `file_usage="document_image"` and
    `![alt](doc-image:hash:<12-character-hash>)`; external image URLs are
    rejected).
  - `set_page_image` (`file_usage="page_image"`) for Page cover photos.
  - `create_task` with `completed=true`, `completed_on`, and `schedule` for
    active tasks, recurring schedules, and source-dated historical completions.
  - `create_note` for brief remarks or standalone Home/Page notes.
  - `prepare_file_uploads` / `finalize_file_uploads` with `attach_file` and
    `summarize_file` for standalone File attachments (`file_usage="organize"`).
- Fetch `get_guidelines(task="report_actions", actions=[...])` (plus
  `page_form`, `task_form`, `page_document`, or `form_autofill` as needed)
  before authoring action payloads.

#### 4. Review Safety and Transparent Mapping Notes
- Keep destructive changes, schema modifications, or uncertain mappings
  review-gated (`require_review=true`, or `needs_review` when real human
  judgment is needed to resolve ambiguity).
- Never invent missing facts, dates, or links. If source fields, cross-links,
  formulas, embeds, or unsupported attachments cannot be mapped cleanly,
  preserve the facts in `document_markdown` or a text field where practical
  and list every unmapped or degraded source element in the Plan `summary` and
  `issues`.
"""
