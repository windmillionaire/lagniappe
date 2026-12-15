"""Page submission and report-document guidelines."""


SUBMISSION_OUTPUT_REQUIREMENTS = """
### Submission Output Requirements

- A valid submission is a JSON object with properties consisting of the `id` fields of the schema elements with values formatted according to the guidelines for that element's `type`.
- Submission objects should contain all properties from the partial submission (if provided) unaltered.
- Missing fields should be filled with data from your knowledge (including the web if search tools have been provided), attached file content, or user context if possible.
- If no relevant data is available for a field, do not add that field to the submission.
- Do not fill fields that are clearly intended for the user's personal input — fields like "want to read", "personal opinion", "my rating", "notes to self", "wishlist", "personal review", or similar subjective/user-action fields should always be left empty.
- If the role of a given schema element is unclear or confusing, do not add that field to the submission.
"""

REPORT_DOCUMENT_GUIDELINES = """
### Report Page Document Guidelines

- A page's name and description are always canonical. When a form is attached,
  its structured submission is the primary additional content.
- Only include `document_markdown` when freeform text adds meaningful value
  beyond the name, description, and form fields.
- Write ordinary Markdown. Trusted application code converts it through the
  shared sanitized, editor-compatible renderer before execution.
- Use create_page.document_markdown for a new Page, or append_page_document
  for an existing Page's document (including a missing document). For an append,
  read the existing content and supply only the requested addition, never a
  rewritten copy. For an explicitly requested whole-document replacement, use
  replace_page_document with the complete replacement; the previous version is
  pinned before the collaborative edit. Read get_entities(view=edit) first. Use page_document_markdown for a replacement only
  when page_document_markdown_complete is true. A partial projection needs the editor.
- The server begins each new document/addition with a source and UTC timestamp
  quote. Do not invent or supply that header yourself. Manual editing is unchanged.
- Use headings, paragraphs, emphasis, links, block quotes, tables, fenced code,
  and Markdown task lists when they improve the document. Rich editor blocks are
  also supported in clean Markdown:
  - Callouts: GitHub alert syntax (`> [!NOTE]`, `> [!TIP]`, or `> [!WARNING]`
    on the first line, followed by `> ` body lines).
  - Collapsible toggles: `<details>` (or `<details open>`) with a
    `<summary>...</summary>` title and ordinary Markdown inside the body.
  - Prompt blocks: fenced code blocks tagged ```` ```prompt ```` for reusable
    AI prompts, alongside standard language fences (e.g. ```` ```python ````).
  - Existing inline images: page-owned document images appear in
    `page_document_markdown` as opaque tokens — `![alt text](doc-image:<name>)`
    (uncaptioned) or `![alt text](doc-image:<name> "Caption text")` (captioned) —
    and in `document_images` metadata on Page/Project reads. Call
    `get_document_images` (with `all=true` or specific tokens, including
    `"page_image"` for a Page's Page Photo) when visual inspection is needed.
    Keep those exact `doc-image:<name>` tokens when replacing a document to
    preserve the images and their editor layout (`width`, `float`, alignment).
    You may move them, edit their alt text or caption title (up to 500 chars),
    or remove them when asked.
  - Inserting new inline images: in `create_page.document_markdown`,
    `append_page_document`, or `replace_page_document`, embed a verified JPEG,
    PNG, GIF, or WebP File (up to 10 MiB) — either a Plan upload staged with
    `file_usage: "document_image"` (including images staged via
    `stage_image_from_url`, `uploads/from-url`, or
    `page_image(operation="get_from_url")`) or an existing viewable workspace
    image `File` — using `![alt text](doc-image:hash:<12-character-hash>)` or
    `![alt text](doc-image:hash:<12-character-hash> "Caption text")`. Uploads
    classified as `document_image` stay unattached (no `attach_file` or
    `summarize_file` needed); execution copies their verified bytes into isolated
    page-owned document storage. Do not invent unknown `doc-image:` tokens or
    arbitrary external image URLs (they are rejected).
- Do not hand-author arbitrary raw HTML or inline CSS beyond `<details>` /
  `<summary>` toggles.
- When a read tool returns both a related entity's `url` and `name`, Markdown
  links may use those exact values.
- Keep documents concise and complementary; do not duplicate structured form
  values merely to make the document longer.
"""
