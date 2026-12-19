---
title: Messages and Notifications
category: tasks_and_collaboration
keywords:
  - messages
  - direct message
  - notifications
  - message a user
  - share via message
  - clear all notifications
  - clear conversation
  - delete message
  - include a link to this page
  - notification email settings
  - unread
  - mention
  - mentions
  - email digest
  - five minute email
  - suppress email
  - allow site email
  - automations
  - autofill
related:
  - user_settings
  - tasks
  - documents
  - navigation
---
Exchange direct messages with eligible managed teammates and track mentions, task assignments and completions, completed AI work, imports, and form updates from the top-right notification menu.

Open **Navigation menu → Messages** (which shows an unread indicator dot when new messages are waiting) for full conversations, or open the top-right **Notifications** bell to view alerts with relative timestamps, click **Message a user** (when eligible recipients exist), click **Clear all notifications**, or jump to **Notification email settings** at the bottom of the dropdown. Opening any ordinary notification link automatically dismisses that notification; **Clear all notifications** deletes **only ordinary notifications** — unread direct messages (`N new message(s)`) stay listed until you read or clear those conversations. See [Collaboration](/manual/collaboration#notifications).

## Direct messages, links, and conversation controls

- **Eligibility**: Direct messaging is for **managed users only** (hidden and blocked for public accounts and demo guests; you cannot message yourself).
  - Starting a new conversation requires Administrator/Owner status, `Users: View`, membership in a shared/viewable User Group, or — to message an Administrator or the Site Owner — that person opting into **Send messages and mention me** under [User Settings](/help/user_settings).
  - Replying in an existing conversation remains allowed as long as both accounts stay active managed users (even if group membership or inbound opt-in changes later). If a participant is deleted, the thread remains read-only labeled `(deleted)` next to their name.
- **Composer, shortcuts, and verified links**: Messages support up to **1,000 characters** and submit with **`Ctrl/Cmd+Enter`**. You can start a message from **Notifications → Message a user**, from **Share via Message** inside any Category, Project, Page, Task, or File actions (`⋯`) menu (which pre-checks **Include a link to this page**), or from **Message ...** on a teammate's user page. Shared links (including named `/filters/...` links) are verified against the recipient's permissions and blocked if they cannot view that record. Inside a conversation, clicking the peer's name in the header links directly to their User Page (when viewable).
- **Deleting, clearing, pagination, and read receipts**:
  - Per-message **Delete** and **Clear conversation** hide messages **only for you** (the other participant's copy stays intact; clearing zeroes your unread count and removes the thread until a new message arrives, showing only messages sent after clearing).
  - Lagniappe does **not** send read receipts to senders. Lists paginate at **25 conversations**, **50 messages**, and **25 notifications** per page (**Load older…**).

## Document `@` mentions and in-app notification types

- **Document `@` mentions**: Supported **only** inside collaborative Page and Project documents (not notes, task descriptions, or messages). Mentions deliver on save/reconnect with a deep link to `?tab=document` and never grant access — mentioning someone who cannot view a private record sends no notification. Public and exported HTML renders mentions as plain `@Name` text.
- **What triggers in-app notifications**: Direct messages, `@` mentions, task assignments and **task completions** (notifying the person who assigned the task), AI Plans & Reports, **Automations** (finished, ready for review, failed, or auto-paused), **Form Autofill**, **Document AI**, **File processing/summaries**, **AI email failures**, **background form schema updates**, **CSV/TSV data imports**, and **offline sync confirmations**.

## Email notification preferences and suppression rules

- **Managed accounts** (**Navigation menu → Account Settings → Email Notifications**, or via **Notifications → Notification email settings**): Choose **No email**, **Email after five minutes**, or **Daily digest at 8:00 AM local time** (**default** for managed accounts), and optionally toggle individual categories under **Include in notification emails** (**Messages & @mentions**, **Task assignments & completions**, and **AI & Automations**). In-app notifications always appear regardless of email preference; switching to **No email** cancels already-queued notification emails. Automations that already sent their own direct digest email automatically suppress duplicate notification emails.
- **`Email after five minutes` coalescing and suppression**:
  - Direct messages use a **rolling 5-minute quiet window** per conversation so rapid back-to-back messages combine into one email after 5 quiet minutes.
  - Suppressed if you were active in the app within the last **10 minutes**; ordinary notifications are also suppressed if deleted/cleared before the 5-minute timer fires, and message emails are suppressed if you read, cleared, deleted, or replied to the conversation first.
- **`Daily digest at 8:00 AM local time`**: Follows your browser-synced timezone (fallback `UTC`), groups messages by sender, caps at **100 items** per email (with an overflow note), and **does not suppress** items you already viewed or cleared in the app.
- **Public accounts**: Do not receive managed notification digests; instead they see **Allow ... to email me** (unchecked by default) in their Account Settings.
