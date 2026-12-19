---
title: Creating Forms
category: pages_and_forms
keywords:
  - create form
  - new form
  - forms
  - page form
  - task form
  - form index
  - copy form
  - delete form
  - csv template
  - form permissions
  - quick create
  - template
  - reusable fields
related:
  - form_builder
  - form_components
  - form_settings
  - form_element_changes
  - permissions
---
Forms define reusable fields for pages or tasks so structured information stays consistent across categories, projects, and checklists.

Open **Navigation menu → Forms** (**Form Index**, listing `Name`, `Form Type`, `Categories`, `Projects`, and `Modified`) and click **`+` (New Form)** in the header to open **Create a Form**. Inside any creatable form selector (on Categories, Page Info, Model Tasks, or Tasks), you can also type a new name and pick **`+ Add New Form:`** to quick-create an empty form of that context's type. See [Forms](/manual/forms#page-or-task) for an introduction.

## Choosing a form type (cannot be changed later)

- **Page** (**Page Form**): Describes a record — such as a client, recipe, inventory item, or contact. Supports **9** components (including **Bookmark**). Page Form values can be queried in [Category and Project Filters](/help/filters) and edited in [Tables and Inline Editing](/help/tables). Note that **Required** is not enforced when saving Page Info (it only prevents clearing required Radio/Select cells during inline table editing).
- **Task** (**Task Form**): Captures submissions on checklists or repeatable work — such as an inspection, intake, review, or approval. Supports **12** components (adding **Todo List**, **Signature**, **Document**, and **Status**, and omitting **Bookmark**). Visible **Required** fields block completing the task until answered.
- Once created, a form's type (**Page** vs. **Task**) is **permanent** and cannot be switched later.

## From creation to reuse and management

1. In **Create a Form**, enter a **Name**, select **Form Type** (**Page** or **Task**), and click **Create Form**.
2. Open the [Form Builder](/help/form_builder) on desktop to drag or `+`-add components, or use the open **Form settings** panel's **Generate** tool (requires Forms **Edit** and **Create** AI access) to draft a layout, test conditional visibility in **Preview**, and click **Save**.
3. Attach Page Forms on a page's **Info** tab (**Attached Form**) or as a category's default form (a single Page Form can be reused across categories, and one category can hold pages with different forms). Attach Task Forms directly on tasks or to project [Model Tasks](/help/model_tasks).
4. From the Form Builder's **Form actions** menu, you can **Copy Form** (duplicates the current draft as `"Copy of ..."`), **Download CSV template** (non-public users with **Models: Create** permission — exports a 1-row UTF-8 import header), or **Delete Form** (archives its final generation so completed task history stays viewable).

## Permissions and editing live forms

- **Forms** permissions are global: **View** (default — browse Form Index and open the builder read-only), **Edit** (rename, edit, and save), **Delete** (delete forms), and **Create** (create new forms, quick-create in selectors, and Copy Form). **Access Restrictions** are **Administrator/Owner-only** (while non-administrators see a privacy-safe read-only summary when restricted). **Download CSV template** requires **Models: Create** permission (non-public accounts).
- Because reusing one form links all attached pages or tasks, replacing or deleting saved elements previews impacted saved filters and updates every attached record — see [Converting and Deleting Form Elements](/help/form_element_changes) before modifying live forms.
