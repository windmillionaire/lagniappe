---
title: Model Tasks
category: tasks_and_collaboration
keywords:
  - model tasks
  - task template
  - workflow phase
  - project tasks
  - default form
  - attached form
  - export tasks csv
  - delete model task
  - in progress
  - completed
  - reorder model tasks
related:
  - create_project
  - tasks
  - create_form
  - filters
---
Model tasks define reusable workflow phases or templates inside a Project — such as Intake, Inspection, Approval, or Follow-up — each with a Name and an optional attached Task Form.

Open a [Creating Projects](/help/create_project) view to manage model tasks in the **Model Tasks** panel (left card on desktop — collapsible via **Expand** / **Show Model Tasks** while viewing Tasks — and a dedicated **Model Tasks** tab on screens narrower than `1024px`).

## Creating, reordering, and attaching forms

- **Fields and forms**: A Model Task stores a **Name** and an optional **Attached Form** (**Default Form**, restricted to **Task Forms**; requires Forms **View**). Model Tasks themselves do not have a description field — descriptions live on each real task linked to the phase.
- **Linking real tasks**: When you link a real task to a Project and Model Task via the task's **Project** chip, that real task stays on its originating page and automatically picks up the Model Task's form (when you have Forms **View**). Changing a Model Task's form later affects newly linked tasks without retroactively overwriting forms on existing linked tasks.
- **Reordering**: Use the up/down arrows to arrange workflow phases on both **desktop and mobile** (disabled while offline).

## Progress views, CSV export, and deleting a Model Task

- **In Progress and Completed views**: Clicking **In Progress** or **Completed** on a Model Task switches to the Project's **Tasks** tab with a live filter for that phase and status, and makes that model's form fields available as table columns — see [Category and Project Filters](/help/filters).
- **Model task actions (`⋯`)**: Offers **Export tasks CSV** (exports tasks linked to that phase), **Download CSV template** (non-public users with Project **Create** permission), and **Delete** (requires Project **Delete**).
- **Deleting a Model Task (important form warning)**: Real tasks linked to a deleted Model Task are **not** deleted — they remain intact on their pages and project. **However**, if the Model Task's attached **Form** is not attached to any other Model Task or Category, **deleting the Model Task also deletes that Form** (archiving its final generation first for completed task history).

## Permissions

- Creating, editing, and reordering Model Tasks require **Edit** permission on the Project; deleting requires **Delete** permission on the Project.
- Signed-in public accounts cannot link tasks to Projects or Model Tasks. A Model Task is a phase template rather than a completable record itself; ordinary page, form, and assignee permissions still govern each linked real task.
