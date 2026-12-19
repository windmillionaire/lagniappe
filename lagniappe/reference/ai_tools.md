---
title: Create a Plan
category: ai_and_automation
keywords:
  - create a plan
  - ask ai
  - plans and reports
  - ai tools
  - ai plan
  - execute proposal
  - revise plan
  - revise response
  - rerun
  - save as automation
  - corrective plan
  - skip action
  - interactive artifact
  - html artifact
  - auto execute
  - run safe changes automatically
  - executed
  - answers
  - cancel retry
related:
  - automations
  - html_artifacts
  - ai_email
  - external_ai
  - upload_file
  - analytics
---
Create a Plan answers workspace questions, analyzes uploaded evidence, drafts interactive HTML artifacts, and prepares reviewable workspace changes from Home's Plans & Reports card or directly from any Page, Project, Category, File, or Filter view.

Start with a question, supporting files, or both — an answer and proposed workspace updates can live in the same saved plan. Available to managed accounts with **Ask** or **Create** AI access (hidden and blocked for signed-in public accounts). See [AI Integration](/manual/ai) for a walkthrough.

## From request to review and execution

1. Start from **Home → Plans & Reports → +** (**Create a Plan** for **Create** tier, or **Ask AI** for **Ask** tier; also prefillable from a Home text note's **AI Plan** chip) — or open **Ask AI / Create Plan** (**Ask AI**) from any **Page**, **Project**, **Category**, or **File** actions (`⋯`) menu, or the **Filter bar** / saved filter dropdown, which opens a stay-in-place modal pre-focused on that item (with a removable scope pill to widen back to the whole workspace). Enter your request, optionally attach up to **12 non-empty files** on Home (via picker, drag-and-drop, or pasted screenshots; Page Images cap at **10 MiB** and inline text/Office `.docx`/`.xlsx` extraction at **30 MiB**), and click **Start** (or press **`Ctrl/Cmd+Enter`**).
    - When site-wide **Allow automatic plan execution** is enabled and you hold **Create** access, a **Run safe changes automatically** checkbox appears (its default checked state follows your [User Settings](/help/user_settings), and you can toggle it per request).
2. Watch progress or use **Cancel** / **Retry generation** if a run stalls. Saved reports open across **Answer**, **Plan**, and **Result** tabs (showing only applicable tabs), show any focused scope or Automation badge in the header, and include expandable **Proposal JSON** / **Result JSON** plus a **Plan actions** (`⋯`) menu to **Rename** (up to **120 characters**), **Re-run fresh**, **Save as Automation**, or **Delete**.
3. Inspect the answer and every proposed action (including creating/updating Pages, Tasks with optional `assigned_to`, `reopen_task`, Notes, Project and Page Documents, Forms, Categories, Projects, Files, and HTML artifacts). Before executing, you can toggle **Skip action** / **Restore action** on individual steps, click **Revise Plan** (or **Revise Response** on answer-only reports — including on ready API-originated plans when you have **Create** access; submit with **`Ctrl/Cmd+Enter`**) to refine the output, or click **Execute Proposal** to apply the changes.
4. On finished non-automation reports with saved instructions, use **Re-run** to start a fresh run with the same prompt and scope (without re-attaching files) or **Save as Automation** to turn the prompt and scope into a reusable scheduled or manual automation. After execution, **Result** lists completed actions and any errors, **Retry Proposal** continues interrupted runs, and **Create corrective plan** (requires **Create** access; 250 KiB snapshot cap) drafts a linked follow-up plan if additional adjustments are needed while keeping completed work intact (approving a corrective plan supersedes the original report and blocks further retries on it).

- **Files without instructions**: For **Create** users, files uploaded alone ask the planner to organize them; explicitly say when files are evidence-only and should stay on the plan without being filed onto pages or tasks. For **Ask**-only users, uploaded files are always treated as evidence-only.
- **Interactive HTML Artifacts**: Plans with **Create** access and Page **Edit** permission can create or update self-contained HTML artifacts attached to a page — see [Interactive HTML Artifacts](/help/html_artifacts).

## What pauses automatic execution

Even when **Run safe changes automatically** is checked, Lagniappe pauses the entire plan for browser review (`Automatic execution paused for review`) if it includes any of the following:

- Any **form schema change** (`update_form_schema` — submission migrations cannot be undone and clear removed/unconvertible values).
- Any **record deletion** (page, task, category, project, model task, file, or note).
- **Removing a Page Image** or **replacing an existing Page Image**.
- **Updating a published public HTML artifact**.
- Any action marked **needs review**, any non-empty **proposal issues**, or an external plan marked `require_review`.

Plans can never modify user accounts, User Groups, site settings, or page/form access restrictions.

## Saved reports, AI tiers, and other inline AI tools

- **Home filters**: **Plans & Reports** filters into **Active** (pending proposals, items needing attention, and Automation runs waiting for review labeled **Automation**), **Executed** (completed proposals), and **Answers** (read-only answers). Each tab includes a **Delete all** action (**Delete all active proposals**, **Delete all executed proposals**, or **Delete all answers**) that deletes all eligible reports across the tab while skipping any in-progress items, removing report-only uploads and leaving workspace records untouched. Lists scan up to **200** recent reports at **10** per page with step-by-step **Previous** / **Next** pagination.
- **Access levels**: **Ask** permits workspace questions, evidence analysis, and read-only automations; **Create** also unlocks proposals, artifacts, and Lagniappe's inline AI tools outside Plans & Reports (Form Builder **Generate**, Page/Task **Autofill**, AI Form Element Conversions, Category/Project generation, Document **Generate Text** / image generation, Page cover image generation, File Summarization, and AI Schedule Parsing). Ordinary record permissions remain strictly enforced throughout, and AI can also read Help articles ([External AI Connections](/help/external_ai) cover your own MCP or REST client). Always verify important claims against linked records or files.
