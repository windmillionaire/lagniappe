---
title: Form Components
category: pages_and_forms
keywords:
  - form components
  - fields
  - input
  - text
  - checkbox
  - radio
  - radio group
  - select
  - link
  - table
  - location
  - bookmark
  - signature
  - todo
  - todo list
  - document
  - rich text
  - status
related:
  - form_builder
  - form_settings
  - form_element_changes
  - create_form
---
Components are the 13 field types and content blocks you drag or `+`-add into the Form Builder to collect structured answers or display guidance.

Eight components work on **both** Page Forms and Task Forms; **Bookmark** is Page-Form-only (**max 1** per form); and **Todo List**, **Signature** (**max 1**), **Document**, and **Status** (**max 1**) are Task-Form-only. See [Forms](/manual/forms#fields) for field-selection examples.

## Components available on both Page Forms and Task Forms

- **Input**: Captures one compact value using **6** subtypes — **Text** (searchable), **Phone Number** (normalized to E.164, displayed in US format, sorted lexically in tables), **Number** (finite numeric sorting, range filters, table summary calculations, and history charts), **Email** (validated, clickable `mailto:` link, sorted lexically in tables), **Date** (`YYYY-MM-DD`, stored UTC, rendered in viewer's timezone), and **Time** (`HH:MM`, sorted chronologically and chartable in Task History). *(Use **Link** for URLs; there is no datetime or currency subtype.)*
- **Text**: Multi-line plain-text box preserving line breaks; indexed in workspace Search and filterable.
- **Checkbox**: Yes/no toggle with an optional **Default** checked state; filterable, sortable, and usable as a controlling field for Visibility and Status (`is checked` or `is unchecked`).
- **Radio Group**: Single-choice radio list with reorderable **Options**; usable as a controlling field for Visibility and Status, and editable inline as a dropdown in tables.
- **Select**: Searchable dropdown with reorderable **Options** and an optional **Multiple** toggle (displays chips in read mode); usable as a controlling field for Visibility and Status.
- **Link**: Configured via **Link Type** — **External** (default; URL plus optional label that auto-fetches the webpage title when omitted, opens in a new tab) or **Internal** (searchable reference picker across viewable Pages, Categories, Projects, Tasks, Model Tasks, Forms, Files, Users, and User Groups; excludes Help; automatically stays in sync if renamed/deleted, populates **Referenced by** backlinks on linked pages' Info tabs, and Internal Page links on a Task also link the task to those pages). Both Link types sort lexically by title/name in tables.
- **Table**: Repeatable structured rows with custom **Columns** supporting **9** column types (all 6 **Input** subtypes, **External Link**, **Internal Link**, and **Checkbox** — no Textarea, Radio, Select, Location, Signature, Todo List, or nested Tables). Runtime rows support **Add row**, **Edit row**, **Move row up**, **Move row down**, and **Delete row**; there are no per-table formula or total rows. Table sub-columns can be queried individually in [Category and Project Filters](/help/filters) (`[Table] Column`), internal page links inside Table cells populate **Referenced by** backlinks, and in index tables Table cells show row counts and expand inline.
- **Location**: Google Places autocomplete (triggers at 3+ characters, biased within 25 km of your browser session location) with manual free-text fallback (`Use "..."`) and an optional `Apt, suite, unit` field. Stores Place ID, name, address, and unit (not raw GPS coordinates or an embedded map), sorts lexically in tables, and renders a clickable Google Maps link.

## Page-Form-only component

- **Bookmark** (**max 1 per form**): Captures a URL and optional label, fetches webpage metadata (title, description, image) on save, and provides 3 checkboxes — **Replace page photo with link image**, **Replace page description with link description**, and **Replace page name with link title** — to populate the page directly.

## Task-Form-only components

- **Todo List**: Dynamic in-form checklist where teammates add, rename, check/uncheck, and remove items while working on a task (items are not pre-defined in the builder). Has no **Required** setting and unchecked items never block task completion. Reopening clears the checklist, while **Use last** restores prior items unchecked; index tables display `X of Y complete`.
- **Signature** (**max 1 per form**): Touch/mouse/stylus canvas drawing pad with a **Clear signature** button. Saves as a PNG image asset, renders compact thumbnails in index tables, filters as signed/unsigned (**Has Signature**), and is excluded from CSV templates and **Use last**.
- **Document** (default title **Rich Text**): Read-only formatted guidance block authored in the builder's **Text Editor** (supports formatting and uploaded images). Collects no submission answer and is excluded from CSV templates.
- **Status** (**max 1 per form**): Computed alert banner that evaluates rules against **Checkbox** (`is checked` or `is unchecked`), **Radio Group** (`has the value`), or **Select** (`has the value`) fields and displays each matching rule's custom **Status Message** (multiple matches stack; rules referencing currently hidden controlling fields clear automatically). Active messages also populate the task's **Status** table column and **Has Status** filter.

Choose the most specific field for the data you want back — a **Number** or **Date** Input is far easier to filter and sort reliably than free-form text. See [Form Component Settings](/help/form_settings) to configure each component.
