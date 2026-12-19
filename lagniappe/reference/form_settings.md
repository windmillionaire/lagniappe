---
title: Form Component Settings
category: pages_and_forms
keywords:
  - form settings
  - component settings
  - visibility rules
  - conditional logic
  - required field
  - input type
  - link type
  - columns
  - default
  - editor
  - status
  - replace or delete
  - options
  - multiple select
  - placeholder
related:
  - form_builder
  - form_components
  - form_element_changes
---
Select any component on the Form Builder canvas to open its Settings panel and tailor its label, validation, choices, columns, status rules, and conditional visibility.

Controls shown depend on the component type selected. When no component is selected, the right-hand **Settings** column instead displays form-level **Form settings** (**Generate** with AI and **Access Restrictions**) — see [Form Builder](/help/form_builder). For interactive conditional-field examples, see [Forms](/manual/forms#visibility).

## All component settings

- **Title** *(all 13 components)*: The visible label shown to users — keep it specific and self-explanatory.
- **Placeholder** *(Input, Text, Select)*: Example text shown inside an empty box (disappears as soon as someone starts typing).
- **Required** *(Input, Link, Location, Text, Checkbox, Radio Group, Select, Signature — unavailable on Table, Todo List, Bookmark, Document, Status)*: Enforced **only when completing a Task** (`0` satisfies a required Number; a required Checkbox must be checked; saving a Task draft or Page Info is never blocked, and hidden conditional required fields do not block completion). In inline table editing, Required prevents clearing a Radio or Select cell.
- **Input Type** *(Input only)*: Picks `Text`, `Phone Number`, `Number`, `Email`, `Date`, or `Time`.
- **Link Type** *(Link only)*: Picks `External` (default) or `Internal`.
- **Default** *(Checkbox only)*: Sets whether the checkbox starts checked on new submissions.
- **Options** *(Radio Group, Select)* and **Multiple** *(Select only)*: Add, edit, reorder (**Move up** / **Move down**), or remove choices, and enable **Multiple** for multi-select dropdowns.
- **Columns** *(Table only)*: Add, rename, reorder, change type, or remove table columns across the 9 allowed column types.
- **Editor** *(Document only)*: Opens the **Text Editor** to author formatted guidance and upload inline images.
- **Status** *(Status only)*: Adds alert rules matching a **Checkbox**, **Radio Group**, or **Select** field and sets the custom **Status Message** displayed when matched (rules ignore controlling fields that are currently hidden).
- **Visibility** *(all components except Bookmark, Signature, Status)*: Dynamically shows or hides a component based on answers elsewhere on the form.
- **Replace or Delete** *(all non-reserved components)*: Opens conversion and deletion controls — see [Converting and Deleting Form Elements](/help/form_element_changes).

## Conditional Visibility rules and runtime behavior

- **Eligible controlling fields**: Any **Checkbox**, **Radio Group** (with ≥ 1 option), or **Select** (with ≥ 1 option) anywhere on the form — **regardless of field order** (a field below can control a field above), except the selected element itself.
- **Exact operators**: **Checkbox** supports **`is checked`** and **`is unchecked`**; **Radio Group** and **Select** support **`has the value`** (matching a chosen option — for multi-select, matches when that option is included). There are no `not equal`, numeric comparison, `contains`, or `is empty` operators.
- **AND / OR logic and transitive visibility**: Multiple conditions referencing the **same** controlling field combine with **`OR`** (any match); conditions referencing **different** controlling fields combine with **`AND`** (all must match). A controlling field must itself be **visible** to activate downstream Visibility or Status rules — if an upstream condition hides the controlling field, dependent fields hide automatically and any Status messages driven by it clear immediately.
- **Hidden field values**: Hiding a field hides it visually and exempts it from Required completion checks, but **does not automatically clear** a value already typed into it during that session. Deleting or converting a controlling field or option automatically cleans up broken conditions in your draft.

## What locks after a field is saved

- **Input Type**: Cannot be changed via the radio list once saved — use **Replace or Delete** instead (reserved Page `name`/`description` types cannot be changed).
- **Multiple** (Select) and **Link Type** (Link): Permanently **disabled** once saved.
- **Removing saved options or columns**: Displays a warning, previews any **Affected Saved Filters** on **Save**, and triggers a background migration that clears values for the removed choice or column and automatically cleans up broken saved filter conditions.
- **Changing a saved Table column type**: Restricted to deterministic (non-AI) conversions; unconvertible cell values are cleared on Save.
