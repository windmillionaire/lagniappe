---
title: Uploading Files
category: pages_and_forms
keywords:
  - upload file
  - files
  - attachments
  - preview
  - text content
  - extracted text
  - ocr
  - summarize
  - pdf
  - audio
  - video
  - docx
  - xlsx
  - artifact
  - 2 gb
  - expand preview
  - download
  - move file
  - file actions
  - reload to view text
related:
  - html_artifacts
  - document_settings
  - ai_tools
  - import_data
  - tasks
  - page_info
  - search
---
Attach documents, images, audio, video, spreadsheets, PDFs, and interactive HTML artifacts to any Page or Task while preserving untouched original downloads alongside optional text extraction and AI summaries.

Open a page's **Files** tab and click **Upload** (available on both desktop and mobile; requires **Edit** permission on the page), or attach files inside a task's **File** chip (viewable task attachments also appear on the owning page's **Files** tab under a collapsible **From tasks** section). Signed-in public accounts cannot upload, edit, move, or delete files (and the **Files** tab is hidden on a public user's own page). See [Notes & Documents](/manual/documents#files) and [PDF search indexing](/manual/documents#file-search).

## Upload limits and processing options

- **Limits and input methods**: Upload single or multiple individual files via file picker, drag-and-drop, or clipboard paste up to **2 GB per file** via direct resumable Cloud Storage upload (folders/directories are not supported). Plain-text preview and Office `.docx`/`.xlsx` extraction cap at **30 MB**; interactive HTML artifacts cap at **512 KiB**.
- **Further Processing on upload**:
  - **Edit File Name**: Shown for single-file uploads (hidden on multi-file batches).
  - **Extract text** (PDFs, images, and `.docx`/`.xlsx` files): Extracts text (OCR for PDFs/images, direct local extraction for `.docx`/`.xlsx`) and unlocks **Add file text to search index** (defaulting **on** when **Extract Text** is enabled; plain-text files show **Add file text to search index** directly).
  - **Summarize file content** (requires **Create** AI access): Generates an AI summary and retrieval terms (multi-file batches summarize together) and unlocks **Add file summary to search index** (indexing both the summary and AI retrieval terms into workspace Search).
- **Processing later and inline Retry on File Info**: On an uploaded file's **File Info** tab, you can inspect **Inherited access**, rename **Display Name**, edit **Description**, change **Owner**, or trigger **Extract Text** / **Summarize File Content** later (**Update File**). Live progress polls automatically while processing (`Text extracted successfully.` when finished); if either job fails, editors see an inline **Retry extract text** or **Retry summarize file content** checkbox under the error so they can re-queue cleanly via **Update File**. When extraction finishes, a top banner shows **Text extraction complete.** with a **Reload to view text** button to switch to **Text Content**.

## Supported formats by feature

- **Plain text (read directly up to 30 MB, no OCR)**: `.txt`, `.md`, `.py`, `.js`, `.html`/`.htm`, `.css`, `.json`, `.xml`, `.yaml`/`.yml`, `.csv`, `.tsv`, `.rtf`, `.vcf`.
- **Text Extraction (OCR & Office)**: **PDF and raster images** (`GIF`, `TIFF`, `JPEG`, `PNG`, `BMP`, `WebP`) via Document AI OCR, plus **Office `.docx` and `.xlsx`** (up to **30 MB**) via direct local text extraction (also read on demand by AI `get_file`). Audio, video, and legacy `.doc`/`.xls`/`.pptx` files are not text-extractable.
- **AI Summarization (`Create` AI tier)**: PDF, plain-text/code/data files, images (`PNG`, `JPEG`, `WebP`, `HEIC`, `HEIF`), audio (`WAV`, `MP3`, `MP4`, `AAC`, `OGG`, `WebM`, `FLAC`), video (`MP4`, `MPEG`, `MOV`, `AVI`, `FLV`, `MPG`, `WebM`, `WMV`, `3GPP`), and **Office `.docx` and `.xlsx`** (up to 30 MB).
- **Native `Preview` tab**: Images (`JPEG`/`JPG`, `PNG`, `GIF`, `WebP`, `BMP`), **PDF** (built-in PDF.js viewer), **Video** (`MP4`, `WebM`, `OGG`), **Audio** (`MP3`/`MPEG`, `MP4`, `WAV`, `WebM`, `OGG`), and [Interactive HTML Artifacts](/help/html_artifacts) (sandboxed iframe). Includes fullscreen **Expand** and **Publishing** (when you hold **Publish** permission).
- **Header controls**: Click the file title (when previewable) for raw preview, click the header **Download** icon for the untouched original file, or open **File actions** (`⋯` next to the title) to **Ask AI / Create Plan**, **Share via Message**, **Star** / **Unstar**, or **Delete** (deleting permanently removes the file and unlinks it from its page or task). Linked badges jump directly back to the owning page or task.

## Ownership, moving, and visibility

- **Single owner**: Every uploaded file belongs to one Page or one Task. Changing **Owner** in **File Info** moves the file rather than copying it and requires **Edit** access on both the file and the destination record. **Public files cannot be moved to a restricted page or task** until switched back to private first.
- **AI plan evidence**: Files uploaded onto an AI plan (up to 12 per on-site plan) stay readable inside that plan without entering workspace [Searching Lagniappe](/help/search) unless an executed action moves them onto a page or task.
- **Public sharing separation**: Publishing a page's document never publishes files uploaded to that page; publish individual previewable files or artifacts separately via [Publishing Pages and Files](/help/document_settings).
