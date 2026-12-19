---
title: Creating Categories
category: pages_and_forms
keywords:
  - category
  - create category
  - category actions
  - default form
  - rename category
  - edit table inline
  - export csv
  - csv template
  - delete category
  - ai generation
  - group pages
related:
  - create_page
  - filters
  - tables
  - import_data
  - permissions
---
Categories organize related pages into shared collections with optional default forms, live filters, CSV export, and editable index tables.

A single page can belong to multiple categories so you can organize records across different views without duplicating them. Creating new categories requires **Models: Create** permission; adding or editing pages inside an existing category requires **Edit** permission on that category.

## Creating and configuring a category

1. Open **Home → Categories (+)** (or type a new category name and choose **Add New Category** inside a creatable Category picker when you have **Models: Create**).
2. Enter a **Name** and optional **Description** manually, or toggle **Generate** (requires **Create** AI access) to have AI draft the name, description, and optionally a new **Page Form** attached as the category's default form.
3. Optionally pick a **Default Form** (requires Forms **View**; you can also type a new form name to quick-create a Page Form inline) so new pages created in this category start with shared structured fields.
4. Create the category, then add new pages (**+** **New Page**) or attach existing pages from each page's **Info** tab.

## Managing an open category

### Category actions (`⋯` next to the title)

- **Rename** and **Add description** / **Edit description** (requires Category **Edit**).
- **Set default form** / **Change default form** (requires Category **Edit** and Forms **View**; opens an autosaving **Default Form** combobox with **Open** to jump into the Form Builder, **Clear** to remove the default form, and **Done** — changing it reloads the category to sync table columns, filters, and page creation).
- **Ask AI / Create Plan** (or **Ask AI** for Ask-tier users) to launch a scoped AI request pre-focused on this category.
- **Share via Message** to share a verified link to this category with a managed teammate.
- **Edit table inline** (desktop only, requires Category **Edit**; see [Inline Table Editing](/help/quick_tasks)). Toggle the header **`Σ`** button to show the opt-in **Summary row** ([Tables and Inline Editing](/help/tables)).
- **Export CSV** (available to all viewers of the category; see [Data & Backups](/manual/data#importing)).
- **Download CSV template** (non-public users with Category **Create** permission — downloads a 1-row UTF-8 header aligned with the category's form) and **Import CSV** (Administrators/Owner — opens **Admin → Import Data**; see [Importing Data](/help/import_data)).
- **Star** / **Unstar** (unavailable to demo guests).
- **Delete** (requires Category **Delete**).

### Forms and access control

- **Default form vs. per-page forms**: A category's default form is a starting point — individual pages can still use different Page Forms, though filters and index columns work most smoothly when pages share the category default.
- **Permissions and restrictions**: Categories themselves do not have access restrictions; broad and per-category access is configured under [Permissions](/help/permissions), while individual records can be narrowed under Page **Info → Restrictions** or Form **Form settings → Access Restrictions** ([Page and Form Restrictions](/help/restrictions)).

## Deleting a category

> [!WARNING]
> Deleting a category removes its saved filters and **permanently deletes every page whose *only* category is this category** — along with all tasks, notes, documents, uploaded files, and **attached user accounts** on those pages.

Pages that also belong to at least one other category are unlinked from the deleted category and preserved.
