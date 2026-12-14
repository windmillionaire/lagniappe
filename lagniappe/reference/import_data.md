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
---
Import structured data into Lagniappe either from a `.csv` / `.tsv` spreadsheet through **Admin → Import Data** or from another tool (Notion, Obsidian, Apple Notes, Trello, or JSON exports) using an AI assistant connected over MCP or the External API.

Use **Import Data** when every row represents a workspace record rather than a file you simply want to store on a page. If you are looking to create a downloadable snapshot of your workspace, use **Backups & Archives** portable archives instead—see [Backups and Archives](/help/backups_archives).

## Importing spreadsheets (CSV and TSV)

1. Format your `.csv` or `.tsv` file with a clear header row, remove blank rows or stray summary notes, and keep one type of record per file.
    - To align column headers automatically with an existing Form or Category, open that Form's or Category's **⋯** action menu and choose **Download CSV template** for a ready-to-fill 1-row UTF-8 header file.
2. Upload the `.csv` or `.tsv` file through **Navigation → Admin → Import Data** so Lagniappe can inspect headers, row counts, and inferred field types.
3. Open the import wizard to choose **Page** or **Task**, select or create a matching form, map spreadsheet columns to form fields, and pick the target category/page context.
    - On **Page** imports, you can map a long-form notes or Markdown column to **Document** to seed each new Page's collaborative document automatically.
4. Review **Verify Page Import** or **Verify Task Import** carefully, then start **Import**.

While running, status displays **Importing** and finishes with **Import Complete**, listing created records alongside row-level warnings or errors (you can close the page and revisit the import file later). Choose accurate field types for dates, numbers, links, and multi-value columns, and keep in mind ordinary permissions govern every destination and record created.

## Migrating from another tool with AI

When moving rich Markdown notes, attachments, boards, or multi-collection exports (such as Obsidian vaults, Notion folders, Apple Notes, Trello boards, or JSON exports), an AI client connected to your Lagniappe workspace via **Remote MCP** or the **External API** (see [Connect Your AI (MCP)](/manual/mcp)) can migrate content directly—or reshape large tabular exports into a clean CSV/TSV for **Import Data**:

1. Open **Navigation → Admin → Import Data** and copy the prompt from the **Import from another tool with AI** card.
2. Paste it into your connected AI assistant (Claude, ChatGPT, Codex, Antigravity, etc.) and point it at your local export folder or file.
3. The prompt directs the assistant to load Lagniappe's `import_migration` guidelines (`get_guidelines(task="import_migration")`), inspect your existing Categories, Forms, Projects, and Model Tasks first to avoid duplicates, propose reusable structure before batching records within plan limits, and leave uncertain or destructive mappings for your review.
