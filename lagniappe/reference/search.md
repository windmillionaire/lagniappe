---
title: Searching Lagniappe
category: getting_started
keywords:
  - search
  - quick jump
  - keyboard shortcuts
  - recently viewed
  - find
  - lookup
  - facets
  - help search
  - clear search
  - ranking
  - file text
  - form values
  - keywords
  - recent searches
  - prefix
  - stopwords
  - completed tasks
  - notes
  - all results
  - record picker
  - add new
related:
  - filters
  - navigation
  - permissions
  - tables
  - notes
  - upload_file
  - offline
---
Search finds accessible workspace records and Lagniappe Help articles across names, descriptions, document text, text-based form values, and search-indexed file content, while Quick-Jump lets you jump straight to recently viewed items and navigation destinations.

Press **`Ctrl/Cmd+K`** or **`/`** anywhere outside open modals and text inputs (including the Form Builder), or click **Search...** in the top-right header:
- **Empty search box or 1 character**: Shows up to **10 Recently viewed** items stored in your browser alongside permission-filtered **Go to** destinations (`Home`, `My Page`, `Messages`, `Active Tasks`, `Forms`, `Users`, `Analytics`, `Admin`, `Help`, `Manual`, `Account Settings`), filtered locally as soon as you type 1 character.
- **2+ characters**: Queries the server (requires a live connection) for up to **10** live suggestions (plus **All Results** when more match) while still appending matching **Go to** destinations. Press `Enter` for the full results page (**10** results per page with **Previous** / **Next**), click **×** to clear, or press `Escape` twice to close and blur. See [Search & Filters](/manual/search) and [Notes & Documents](/manual/documents#file-search).

## Matching rules and facets

- **Prefix and AND matching**: Non-alphanumeric punctuation is stripped (there is no quoted-phrase, `OR`, `-exclude`, or `field:` syntax). Single-character words and common English stopwords (`the`, `and`, `for`, etc.) are ignored, and global search also strips conversational question words (`how`, `what`, `can`, `do`, etc.) unless doing so would leave no terms. Every remaining word automatically uses **prefix matching** (`term*`), and **all** remaining words must match somewhere in the record.
- **Multi-select facets**: The results page displays facet tabs with live counts in this order: **All**, **Categories**, **Pages**, **Projects**, **Tasks** (includes project model tasks), **Help**, **Files**, **Forms**, and **Users**. Click multiple facets to combine them, or click **All** to clear selections.
- **Snippets**: Matching text is highlighted in snippets; a Help match on title or keywords shows its opening summary.

## What is indexed vs. not indexed

| Scope | Included / Excluded |
| --- | --- |
| **Indexed records** | Non-reserved **Categories**, **Pages** (excluding signed-in public users' personal pages), **Projects**, **Tasks** (both active and **completed** — completed tasks show a checked icon), **Model Tasks**, attached **Files** (filename always; extracted text from PDFs, images, plain text, and `.docx`/`.xlsx` files plus AI summaries and retrieval terms when search indexing is enabled in [Uploading Files](/help/upload_file)), non-reserved **Forms**, non-public **Users**, **Help** articles, and **User Groups** (shown under **All** when you have Users/group view access; no dedicated facet tab). |
| **Indexed form values (4 types only)** | **Input (Text)**, **Text (Textarea)**, **Todo List**, and text/textarea **Table** cells only. |
| **Not indexed** | **Notes** (Home or Page), **Task completion history**, **Messages & Notifications**, **AI Plans & Reports**, **Automations**, public users' personal pages, reserved system records (`Uncategorized Pages`, `Users` category, reserved forms), non-text form field types (**Select**, **Radio Group**, **Checkbox**, **Number**, **Date**, **Time**, **Email**, **Phone Number**, **Link**/**Bookmark**, **Location**, **Signature**, **Document**, **Status**), and any record you lack permission to view. |

> [!TIP]
> To query exact non-text form values (Select, Radio Group, Checkbox, Number, Date, Time, Links, and Table sub-columns), use [Category and Project Filters](/help/filters) instead of global Search.

## Ranking, Help articles, and record pickers

- **Ranking weights**: Search weights `name` highest, followed by `description`, document/file text, and form values, with an extra boost when all terms appear in a category, project, or page name. Base record-type weights prefer **Categories/Pages** → **Projects** → **Forms/Users/Groups** → **Tasks/Model Tasks** → **Help** → **Files** as a soft bias rather than rigid grouping.
- **Help articles**: Help hits show a question-mark icon (`?`), open standalone articles with a **Help Topics** breadcrumb (`/help/`) and a **Close** link back to Home, and are readable by any signed-in user without granting administrative permissions.
- **Record selectors**: Pickers inside forms search eligible records by **name prefix** only, enforce action-specific permissions (such as edit, assign, or message), never include Help articles, and offer inline **`Add New`** quick-creation for Categories, Forms, Pages, and Projects when permitted.
