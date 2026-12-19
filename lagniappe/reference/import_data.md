---
title: Importing Data
category: pages_and_forms
keywords:
  - import
  - import data
  - csv
  - tsv
  - template
  - spreadsheet
  - bulk import
  - verify page import
  - verify task import
  - fuzzy match
  - delete all
  - rollback
  - desktop only
  - 30 mb
  - admin
  - migrate
  - notion
  - obsidian
  - ai migration
  - mcp
  - export data
related:
  - create_form
  - create_page
  - tasks
  - upload_file
  - backups_archives
  - external_ai
---
Import structured data into Lagniappe either from a `.csv` / `.tsv` spreadsheet through **Admin → Import Data** (Administrators and Owner) or from another tool (Notion, Obsidian, Apple Notes, Trello, or JSON exports) using an AI assistant connected over Remote MCP or the External API.

Use **Import Data** when every row represents a workspace record rather than a file you simply want to store on a page. For downloadable snapshots and disaster recovery, use [Backups and Archives](/help/backups_archives); for a side-by-side overview of imports, exports, and backups, see [Data & Backups](/manual/data#importing).

## Importing spreadsheets (CSV and TSV)

1. Format your `.csv` or `.tsv` file (up to **30 MB**) with a clear header row and one type of record per file (blank rows are skipped automatically; delimiters `,`, tab, `;`, and `|` and UTF-8 / UTF-8-BOM / CP1252 / UTF-16 / ISO-8859-1 encodings are auto-detected).
    - To align column headers automatically with an existing Form, Category, Project, or Model Task, anyone with **Create** permission on that target (non-public accounts) can open its actions (`⋯`) menu and choose **Download CSV template** for a ready-to-fill 1-row UTF-8 header file.
2. Upload the `.csv` or `.tsv` file under **Navigation menu → Admin → Import Data** (`+ Import`, **Import CSV / TSV** when empty, or the **Import CSV** shortcut in a Category or Project actions menu) so Lagniappe can inspect headers, row counts, and inferred field types (sampled from the first 50 non-empty values; multi-value columns split on `;` or `|`).
3. Open the desktop-only import wizard (`1024px+`) to verify columns, choose **Page** or **Task**, select or create a Category/Project (plus optional **Model Name** for Tasks), create or pick a matching form (optionally setting it as the default form, and choosing a **Multi-value separator** — `Auto-detect (; | ,)`, Semicolon, Pipe, Comma, or None — when importing into an existing form), and map spreadsheet columns to form fields (or **Ignore** them; `Signature`, `Document` HTML blocks, and `Status` fields are not importable).
    - On **Page** imports, you can map a long-form notes or Markdown column to **Document** to seed each new Page's collaborative document automatically (mapping multiple columns to the same field joins values cleanly for Text, Textarea, and **Document**; Checkboxes recognize `false`/`0`/`no`/`off`/blank as unchecked; Bookmarks accept valid URLs; Todo Lists parse newline- or `;`-separated checklists with `[ ]`/`[x]` markers; partially mapped Table columns preserve all non-empty rows; and **Task** imports also accept **Task Name**, **Due Date** [multiple columns use the latest date], and **Completed On** [multiple columns generate completion history entries]).
4. Review **Verify Page Import** or **Verify Task Import** carefully — configure per-field **Fuzzy Match** toggles (for Select, Radio Group, entity-link, and Task **Page Index Field** matching), and on **Task** imports optionally enable **Combine rows matching the same page and task name into one task's history** to merge repeated rows into a single task's completion history (including appending to an existing task with the same name and form on that page) — then start **Import**.

### Permissions, progress, and rollback

- **Permissions and progress**: **Admin → Import Data** (and the **Import CSV** menu shortcuts) require **Administrator or Owner** access, while **Download CSV template** is available to non-public users with **Create** permission on the Category, Project, Model Task, or Forms. Imports execute in durable batches of **25 rows** with **Importing**, **Stop Import**, **Restart Import** (safely resumes from the last batch without duplicating already-created rows), and **Import Complete** showing created records alongside row-level warnings or errors (you can close the page and revisit later, and a completion notification links back to the target). Lagniappe's CSV exports also join multi-select values with `; ` and preserve negative numbers and international phone numbers for cleaner round-trips.

> [!WARNING]
> **Duplicates and rollback (`Delete All`)**: Re-importing the same file a second time creates **duplicate** pages or tasks (unless **Combine rows matching the same page and task name into one task's history** appends completions to an existing task). To roll back a CSV/TSV import during or after completion, click **Delete All** (**Delete Imported Records**) to delete every page, task, or appended completion history snapshot created by that import while keeping the uploaded file, error report, and any pre-existing tasks intact.

## Migrating from another tool with AI

When moving rich Markdown notes, attachments, boards, or multi-collection exports (such as Obsidian vaults, Notion folders, Apple Notes, Trello boards, or JSON exports), an AI client connected to your Lagniappe workspace via **Remote MCP** or the **External API** (see [External AI & MCP](/manual/mcp)) can migrate content directly within your ordinary workspace permissions — or reshape large tabular exports into a clean CSV/TSV for **Import Data**:

1. Open **Navigation menu → Admin → Import Data** and copy the prompt from the **Import from another tool with AI** card.
2. Paste it into your connected AI assistant (Claude, ChatGPT, Codex, Antigravity, Pi, etc.) and point it at your local export folder or file.
3. The prompt directs the assistant to load Lagniappe's `import_migration` guidelines (`get_guidelines(task="import_migration")`), inspect your existing Categories, Forms, Projects, and Model Tasks first to avoid duplicates, propose reusable structure before batching records within plan limits, and leave uncertain or destructive mappings for your review.
