---
title: Create a Plan
category: ai_and_automation
keywords:
  - create a plan
  - plans and reports
  - ai tools
  - ai plan
  - execute proposal
  - revise plan
  - auto execute
  - run safe changes automatically
  - undo completed actions
  - executed
  - answers
  - cancel retry
related:
  - automations
  - ai_email
  - external_ai
  - upload_file
  - analytics
---
Create a Plan answers workspace questions, analyzes uploaded evidence, and prepares reviewable workspace changes from Home's Plans & Reports card.

Start with a question, supporting files, or both—an answer and proposed workspace updates can live in the same saved plan.

## From request to result

1. Open **Plans & Reports → + (Create a Plan)** on Home, enter your request, attach any supporting files, and choose **Start** (check **Run safe changes automatically** when offered if you want low-risk changes applied automatically).
2. Watch progress or use **Cancel** / **Retry generation** if a run stalls. When ready, inspect the saved answer and every proposed action, including file destinations and edits to existing records.
3. Use **Revise Plan** to refine proposals before applying them, or choose **Execute Proposal** when everything looks right.

Questions without mutations finish once the answer is saved; proposed changes never run until executed. Files submitted alone ask the AI to organize them, whereas evidence-only files stay on the plan without being filed onto pages or tasks if you tell the planner not to file them. After execution, **Result** lists completed actions and any errors; **Retry Proposal** continues interrupted runs, and **Undo Completed Actions** reverses completed steps when offered.

## Saved reports and filters

Home's **Active**, **Executed**, and **Answers** tabs filter saved reports (badges reflect counts including items hidden by other tabs). **Active** tracks pending proposals and items needing attention, **Executed** lists completed proposals (with **Delete all executed proposals** to clear old reports, undo history, and report-only uploads while leaving created workspace records untouched), and **Answers** holds saved read-only answers.

## Access levels and reliability

- **Ask** permits workspace questions and uploaded evidence; **Create** also allows proposals and other generation tools. Both govern Lagniappe's configured AI provider while ordinary record permissions remain enforced.
- AI can search permitted workspace records and application help ([External AI Connections](/help/external_ai) cover your own MCP or REST client). Always double-check important claims against the linked records or files.
