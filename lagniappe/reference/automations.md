---
title: Automations
category: ai_and_automation
keywords:
  - automations
  - saved prompt
  - scheduled digest
  - manual automation
  - location capture
  - nearby places
  - voice
  - text
  - image
  - photo
  - screenshot
  - run mode
  - auto execute
  - email digest
  - skip if empty
  - run history
  - revise with ai
related:
  - ai_tools
  - ai_email
  - user_settings
  - task_scheduling
---
Automations save reusable AI prompts that you can trigger on demand with live browser inputs or run on a personal daily, weekly, or monthly schedule from Home's Automations card.

Every automation is strictly personal to the user who created it and keeps its own run history separate from Plans & Reports.

## Creating and revising an automation

1. Open **Automations → +** on Home, describe in plain English what should happen, when it should run, and any live input or email delivery you want, then choose **Draft Automation**.
2. Review the drafted title, trigger, run mode, runtime inputs, delivery options, and saved prompt. Any unsupported request (such as SMS, emailing other people, or sub-daily schedules) is called out in **Notes from draft** with the closest supported fallback.
3. Save the automation, or open its detail page later and use **Edit** (including **Revise with AI**) to update any field.

## Manual triggers and live inputs

Manual automations run whenever you press their Play button on Home or **Run now** on the automation's detail page. You can enable any combination of four inline runtime inputs for manual runs:

- **Location**: captures your browser's current coordinates and suggests nearby places so you can pick the exact spot in one tap. The picker shows whether your browser returned a **Precise** fix (typically phone GPS, within ~100 m) or an **Approximate** fix (common on desktop browsers or when OS Approximate Location is enabled).
- **Voice**: records audio in your browser and uploads it as temporary evidence for the run (audio files are only attached to workspace records when your prompt explicitly asks to keep them).
- **Text**: prompts for a short one-line note or topic right before the run starts.
- **Image**: requires a single image before the run starts—choose or take a photo on mobile, or choose, drag-and-drop, or paste a screenshot on desktop. The image is analyzed as temporary evidence or attached, set as a Page Image, or embedded according to your saved prompt.

## Schedules and delivery

- **Daily**, **Weekly**, and **Monthly** automations run automatically at your chosen local time using the timezone configured in [User Settings](/help/user_settings). Scheduled runs execute unattended and cannot use live browser inputs.
- Each user can have up to **10 active scheduled automations**. Overlapping runs are skipped, and a scheduled automation pauses automatically after **3 consecutive failures** with a notification.
- Enable **In-app notification** or **Email me** (creator-only, when site email delivery is configured). Check **Only if something to report** on alert-style checks so quiet runs skip notifications and email.

## Run modes, permissions, and history

- **Auto-run safe changes** applies low-risk workspace updates automatically when permitted by your account and site settings (form schema edits and flagged actions still pause for review). **Review plan first** saves a reviewable proposal in the automation's history, and **Answer only** saves read-only answers or digests.
- **Ask** access allows read-only automations; **Create** access is required to draft or execute workspace changes. Ordinary record permissions apply to every run.
- Each automation's detail page keeps the **20 most recent completed runs** while automatically preserving any run waiting for review; use **Clear run history** or the per-run trash button to remove runs manually. See [Create a Plan](/help/ai_tools) for how proposals, execution, and undo work.
