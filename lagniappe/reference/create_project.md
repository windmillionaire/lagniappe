---
title: Creating Projects
category: pages_and_forms
keywords:
  - project
  - create project
  - project actions
  - model tasks
  - tasks expand
  - export tasks csv
  - download document
  - workflow
  - milestone
related:
  - model_tasks
  - tasks
  - filters
  - tables
  - documents
  - permissions
---
Projects pull related tasks together across pages and optionally define reusable Model Tasks and a shared Project Document.

Tasks attached to a project remain on their originating pages — projects give your team one coordinated view of progress without moving records out of context. Creating new projects requires **Models: Create** permission; viewing, editing, or deleting an open project uses that project's **View**, **Edit**, and **Delete** grants.

## Creating and organizing a project

1. Open **Home → Projects (+)**, enter a **Name** and optional **Description**, or toggle **Generate** (requires **Create** AI access) to have AI draft the project name, description, **Model Tasks**, and attached **Task Forms** in one step.
2. Add **Model Tasks** in the **Model Tasks** panel (left card on desktop, dedicated tab below `1024px`) for repeatable steps such as Intake, Review, or Approval, reorder them with the up/down arrows, and attach Task Forms where consistent answers are needed — see [Model Tasks](/help/model_tasks).
3. Link real tasks to the project or its model tasks, click **Completed** or **In Progress** on a model task (or build live queries in the **Tasks** tab's [Category and Project Filters](/help/filters)), toggle **`Σ Summary`** for column calculations ([Tables and Inline Editing](/help/tables)), and use **Edit** on desktop to edit supported cells inline ([Inline Table Editing](/help/quick_tasks)).
4. Use the **Document** tab (shown whenever a document exists or you hold Project **Edit**; active tabs and filters stay synced in the URL) for shared instructions — on-site AI Plans and MCP/REST assistants can also read and update Project Documents. On desktop, the **Expand** / **Show Model Tasks** toggle widens the **Tasks** tab by hiding the Model Tasks sidebar; for full-screen writing inside the Project Document, use the editor toolbar's **Toggle Focus** button ([Documents, Saving, and Collaboration](/help/documents)).

## Managing and deleting an open project

### Project actions (`⋯` next to the title)

- **Rename** and **Add description** / **Edit description** (requires Project **Edit**).
- **Ask AI / Create Plan** (or **Ask AI** for Ask-tier users) to start a scoped AI request pre-focused on this project.
- **Share via Message** to share a verified link to this project with a managed teammate.
- **Export tasks CSV** (available to all viewers).
- **Download CSV template** (non-public users with Project **Create** permission) and **Import CSV** (Administrators/Owner — opens **Admin → Import Data**).
- **Download document (.md)** and **Download document (.html)** whenever a Project Document exists (see [Notes & Documents](/manual/documents#documents)).
- **Star** / **Unstar** (unavailable to demo guests).
- **Delete** (requires Project **Delete**).

### Access control and deletion

- **Access control**: Projects do not have a separate Settings or Restrictions panel. Project access is configured through User Group [Permissions](/help/permissions). Linking tasks to a project lets project members discover matching tasks according to permissions without automatically granting edit access to the underlying pages.
- **Deleting a project**: Deletes the project, its **Project Document**, its **saved filters**, all attached **Model Tasks**, and any **Task Forms used exclusively by those deleted Model Tasks**. **Real tasks referencing the project are not deleted** and remain intact on their originating pages.
