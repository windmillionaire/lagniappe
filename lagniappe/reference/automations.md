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
  - clear run history
  - pause schedule
  - revise with ai
related:
  - ai_tools
  - ai_email
  - user_settings
  - task_scheduling
---
Automations save reusable AI prompts that you can trigger on demand with live browser inputs or run automatically on a personal daily, weekly, or monthly schedule from Home's Automations card.

Every automation is strictly personal to the managed user who created it (hidden and blocked for signed-in public accounts; read-only for demo guests) and keeps its own run history separate from Plans & Reports. See [AI Integration](/manual/ai#automations).

## Creating, revising, and managing an automation

1. Open **Home → Automations → +**, describe in plain English what should happen, when it should run, and any live inputs or delivery you want, then click **Draft Automation**.
2. Review the drafted title (up to **100 characters**), trigger, run mode, runtime inputs (text placeholder up to **160 characters**), delivery options, and saved prompt (up to **8,000 characters**). Unsupported requests — such as SMS, emailing other people, external calendars/webhooks, background geofencing, sub-daily schedules, automatic deletions, or live inputs on scheduled runs — are called out in **Notes from draft** with the closest supported fallback.
3. Click **Save Automation** (or **Redraft**). Later, open the automation's detail page to **Edit** (**Save changes**) or **Revise with AI**, or open **Automation actions** (`⋯`) to **Rename**, **Pause schedule** / **Resume schedule** (resuming resets the consecutive-failure counter to `0`), or **Delete** (deletes the automation, schedule, run history, and report-only uploads while leaving created workspace records intact).

## Running on demand and live browser inputs

**Both manual and scheduled automations** (even paused schedules) can be run on demand anytime via their Play button on Home or **Run now** on the automation's detail page. Manual automations can enable any combination of four inline runtime inputs:

- **Location**: Captures browser coordinates and fetches up to **5** nearby places. Indicates **Precise** (**≤ 100 m**, typically phone GPS — auto-selects without a picker if exactly 1 place matches) or **Approximate** (common on desktop or OS Approximate Location), with **None of these — search nearby** and **Use coordinates / address** fallbacks.
- **Voice**: Records **1** browser audio clip up to **180 seconds (3 minutes)** (auto-stops at limit; becomes optional with `Record`/`Stop`/`Re-record`/`Remove` when paired with **Image**). Uploaded as temporary evidence unless drafted to keep the audio file and requested in the prompt.
- **Text**: Prompts for a short one-line note or topic right before the run starts.
- **Image**: Requires **1** image (up to **100 MiB**; **10 MiB** if applied as a Page Image) via **Camera** (mobile), **Choose**, drag-and-drop, or **Paste**.

## Schedules, limits, and delivery

- **Schedule options**: **Daily**, **Weekly** (choose specific `Mon`–`Sun` days), or **Monthly** (`1st`–`28th` or **Run on the last day of the month**), picked in 30-minute time increments. Scheduled runs execute unattended (cannot use live browser inputs) using your **browser-detected timezone** (auto-synced to your account via your browser session, falling back to `UTC` — there is no manual timezone picker in User Settings).
- **Quotas and reliability**: There is no hard cap on total automations, and up to **10 active scheduled automations** per user. Overlapping runs are skipped, and a scheduled automation pauses automatically after **3 consecutive failures** with a notification.
- **Delivery**: Toggle **In-app notification** and/or **Email me** (creator-only, when site email delivery is configured). Check **Only if something to report** on alert-style checks to skip notifications/email when no executable actions exist and nothing new is reported (`Nothing to report · Delivery skipped`). Runs paused for review (`Needs review →`) **always** send an in-app notification even if **In-app notification** is unchecked.

## Run modes, permissions, and run history

- **Run modes**: **Auto-run safe changes** applies low-risk workspace changes automatically whenever you have **Create** AI access and site-wide **Allow automatic plan execution** is enabled (it does *not* depend on the Account Settings default checkbox; form schema edits, record deletes, removing/replacing page images, updating published HTML artifacts, review items, and flagged issues still pause for browser review). **Review plan first** saves a reviewable proposal in the automation's history; **Answer only** saves read-only answers or digests.
- **Permissions**: **Ask** access allows read-only automations; **Create** access is required to draft or execute workspace changes. Ordinary workspace permissions apply to every run.
- **History retention vs. `Clear run history`**: Auto-pruning retains the **20 most recent finished runs** (completed, skipped, failed, or cancelled) while preserving runs waiting for review (`Needs review →`). **Caution**: Clicking **Clear run history** deletes **all non-running runs — including runs still waiting for review** (skipping only runs currently in progress). Use the per-run trash button to delete individual runs instead. See [Create a Plan](/help/ai_tools) for inspecting proposals, executing, and creating corrective plans.
