---
title: Form Builder
category: pages_and_forms
keywords:
  - form builder
  - edit form
  - preview form
  - undo redo
  - save form
  - copy form
  - delete form
  - download csv template
  - form settings
  - access restrictions
  - generate with ai
  - read only
  - keyboard shortcuts
  - conflict
  - desktop only
related:
  - create_form
  - form_components
  - form_settings
  - form_element_changes
  - restrictions
---
The Form Builder lets you assemble, preview, and update a Page Form or Task Form in a live draft before saving changes to existing records.

Changes remain an unsaved draft until you click **Save**. Form editing requires a desktop viewport (`1024px+`) — on smaller screens you see **Editing is desktop-only** (or **Read-only preview** without Edit access), shortcuts (**Back to Forms** when you have Forms **View**, and **Go to Home**), and an inert read-only preview of the form below. Users with Forms **View** only on desktop see **Read-only mode**, where you can inspect and preview fields without saving. See [Forms](/manual/forms#building-forms).

## Header, Form actions, and Form settings

- **Top bar**: Use the **Forms /** breadcrumb to return to **Form Index**, click the title to rename inline (`Enter` or blur commits to your draft without auto-saving; `Escape` reverts), step through changes with **Undo** / **Redo**, toggle **Preview**, watch the **Saved** / **Save** / **Saving…** pill (disabled while offline or during migrations), or click `?` for this guide. Global Quick-Jump (`Ctrl/Cmd+K` or `/`) also works in the Form Builder outside text inputs and open dialogs.
- **Form actions (`⋯` next to the title)**:
  - **Copy Form** (requires Forms **Create**): Creates `"Copy of ..."` from your **current unsaved draft** (including unsaved Document images) without saving the original form.
  - **Download CSV template** (non-public users with **Models: Create** permission): Exports a 1-row UTF-8 CSV header for bulk [Importing Data](/help/import_data).
  - **Delete Form** (requires Forms **Delete**): Deletes the form while archiving its final generation for existing completed task history.
- **Form settings (right-hand Settings column)**: Opens automatically whenever no field is selected; click the **Form settings** gear in the Settings column header to return to it while editing a field:
  - **Generate** (requires Forms **Edit** + **Create** AI access): Drafts new fields, edits titles/placeholders/option labels/column names, or updates Document blocks — it **cannot delete or convert existing saved fields** (editing the draft while generating prompts you to **Regenerate**).
  - **Access Restrictions** / **Who has access**: Administrators and the Owner edit **Administrators only** or **Group Restrictions** (saving immediately via **Save Restrictions**, independent of the draft **Save** pill; blocked if the form is used by any public page or file) and view a **Who has access** summary; non-administrators see a privacy-safe read-only **Access restrictions** summary when the form is restricted.

## Building, Undo/Redo, and Preview

- **Adding and arranging fields**: Drag components from **Components** onto the **Fields** canvas or click a component's **`+`** (**Add**) button to append it, then drag fields on the canvas to reorder. Select any element to configure it in [Form Component Settings](/help/form_settings).
- **Undo / Redo**: Tracks up to **100 steps** (`Ctrl/Cmd+Z` to undo, `Ctrl/Cmd+Shift+Z` or `Ctrl/Cmd+Y` to redo when not typing inside an input or rich-text box). **Document** (`html`) blocks maintain their own independent rich-text undo history. Undo/Redo are disabled during migrations and hidden in Preview.
- **Preview mode**: Expands the canvas to test interactive inputs, conditional **Visibility**, **Status** alerts, and **Document** rich text without touching live submissions. Preview does not include a submit/complete button (so **Required** validation and saving new **Table** rows cannot be tested in Preview — test those on a real task/page after saving).
- Put instructions people need while typing in field labels or **Document**/**Text** blocks rather than placeholders alone, since placeholders vanish once typing starts.

## Saving, conflicts, and background updates

- Leaving the page with unsaved changes prompts a browser warning. If another session saves the form before you do, your draft is preserved and a banner offers an **Open saved form** link.
- Renaming labels, reordering, adding fields/options/columns, and editing Visibility/Status save immediately without locking. Converting or deleting saved answer-bearing elements checks for impacted saved filters first (opening an **Affected Saved Filters** confirmation preview when any saved filters will be updated or deleted automatically) and triggers a background migration ([Converting and Deleting Form Elements](/help/form_element_changes)): builder panels become inert (`Schema migration in progress, Save temporarily disabled`), attached records lock until **Form update finished.** appears, and any failure reports **Form update needs attention.** with error details, affected record links, and **Retry**.
