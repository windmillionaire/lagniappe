"""Holistic guidelines for designing new multi-entity workspace tracking setups."""

WORKSPACE_DESIGN_GUIDELINES = """
### Workspace Design Guidelines

Use these rules when the user asks to set up a new way to track a topic, hobby,
collection, asset, or ongoing workflow in Lagniappe.

#### 1. Inspect Existing Structure First
- Call `list_workspace_resources` before proposing new Categories, Projects, or
  Forms.
- Reuse or extend an existing Category, Project, or Form whenever it already
  fits the user's goal instead of creating a near-duplicate.

#### 2. Choose the Right Building Blocks
- **Homogeneous Collection (Category + Default Page Form):** Use when the user
  will keep separate Pages for repeated items of the same kind (e.g., Movies,
  Books, Recipes, Plants, Vehicles) and a small, stable set of 3-7 structured
  fields applies meaningfully to every Page.
- **Broad Context (Category without Default Form):** Use when Pages under the
  Category represent different kinds of subjects (e.g., Home, Health, Learning)
  that do not share one uniform form.
- **Ongoing / Repeatable Work (Project + Model Tasks):** Use when the user is
  tracking recurring or repeatable work types (e.g., Housecleaning, Tax Prep,
  Garden Maintenance). Aim for 3-6 distinct Model Tasks; attach Task Forms
  selectively only where structured fields or a `todo` checklist add real value.
- **Paired Category + Project:** Use when the user tracks both durable items
  *and* repeatable work performed on those items (e.g., `Vehicles` +
  `Vehicle Maintenance`, `Properties` + `Property Upkeep`, `Clients` +
  `Client Onboarding`).
- **Simple One-Off Tracking:** If a single Page or a few Tasks on an existing
  Page already solve the request, do not invent unnecessary Categories, Projects,
  or Forms.

#### 3. Keep Schemas Lean and Practical
- Avoid fields that duplicate built-in entity properties (`name`, `description`,
  `category`, `page`, `project`, `model`, `assignee`, `due_date`).
- Prefer focused, filterable fields (`select`, `input` with typed `date`/`number`,
  `todo` checklists on Task Forms) over generic catch-all text fields.
- Keep starter forms concise (typically 3-7 fields) and mark fields `required`
  only when an answer is genuinely necessary to save or complete the record.

#### 4. Empty Structure vs. Concrete Records
- If the user describes a general area ("I want to track sourdough baking" or
  "set up a recipe book"), propose only the reusable structure (Forms,
  Categories, Projects, Model Tasks) with **no** invented placeholder or dummy
  Pages or Tasks.
- If the user explicitly names concrete items ("add my 2021 Honda Civic and set
  up maintenance", "track Dune and Arrival"), include `create_page` /
  `create_task` actions for those named items too.

#### 5. Broad or Underspecified Requests
- When a request is open-ended (e.g., "house stuff"), propose a clean, minimal
  starting setup rather than blocking with an empty `needs_review` proposal.
- In `answer_markdown` (and `summary`), briefly explain how the proposed pieces
  fit together, suggest a concrete first Page or Task the user can add after
  executing the plan, and mention optional extensions they can ask for with
  **Revise Plan**.

#### 6. Action Order and Dependencies
- Fetch `get_guidelines(task="report_actions", actions=[...])` plus
  `page_form` / `task_form` guidance for the exact field types you use.
- Order actions cleanly: `create_form` -> `create_category` / `create_project`
  -> `create_model_task` -> `create_page` -> `create_task`, linking earlier
  actions with `$action_id` and `depends_on`.
"""
