---
title: AI Models
category: site_administration
keywords:
  - ai models
  - primary model
  - utility model
  - image model
  - automatic plan execution
  - auto execute
  - global endpoint
  - model selection
  - gemini
related:
  - ai_tools
  - automations
  - site_settings
  - user_settings
  - analytics
---
Choose which models handle primary reasoning, lightweight utility jobs, and image generation — and control whether users can opt into automatic plan execution — from **Admin → Site Settings → AI Models**.

This section appears when `AI_ENABLED` is turned on for the installation (and when only `EXTERNAL_AI_ENABLED` is turned on, it appears as **External API & Plan Execution** showing only the **Allow automatic plan execution** gate and External API & MCP status without Vertex AI model pickers). When built-in AI is enabled, it also displays read-only **External API & MCP** and **AI Email** status badges plus quick links to **AI Usage Analytics** (when AI Observability is enabled), **Automations**, and **Manage User AI Access**. Authorized Administrators and the Owner can save changes anytime without redeploying. See [AI Integration](/manual/ai#execution).

## Model roles, defaults, and endpoint

- **Primary Model** *(default: `gemini-4-neon`)*: Powers AI Plans, workspace answers, form/category/project generation, page/task autofill, document text generation, and heavier reasoning workflows.
- **Utility Model** *(default: `gemini-helium`)*: Handles focused, lightweight tasks such as short parsing, aspect-ratio choice, and file summaries.
- **Image Model** *(default: `gemini-nano-banana-3`)*: Generates page cover images and inline document images where image generation is enabled.
- **Endpoint**: Read-only and fixed to **`global`** (`AI_LOCATION`) to reduce pay-as-you-go rate-limit (`429`) pressure across Google Cloud regions.

## Automatic plan execution (`Allow automatic plan execution`)

- **Off by default**: Checking **Allow automatic plan execution** (`AI_AUTO_EXECUTE`) enables the site-wide gate so users with **Create** AI access can run low-risk on-site Plans, Automations, and API/MCP plans without clicking Execute manually.
- **Built-in safety pauses**: Even when enabled, plans with form schema changes, record deletions, removing or replacing existing Page Images, updating published public HTML artifacts, review items, or flagged issues still pause for browser review — and **inbound AI email always requires browser review**.

## Discovery catalog, applying changes, and testing

- **Takes effect immediately**: New requests use saved selections right away (reading live Datastore first, falling back to deployed config if unreadable); in-flight generations finish on the model they began with. Running `./setup.sh update` (Windows: `.\setup.cmd update`) also syncs saved AI settings back into `lagniappe_settings.yaml`.
- **Model discovery and limits**: Dropdowns query Vertex AI live discovery (`global`, cached **6 hours** on success and **60 seconds** on failure; falls back to the curated catalog on failure), filtering text models to Gemini `4+` and post-4 unnumbered releases (such as `gemini-helium`), keeping `2.5+` and Nano Banana image models, and excluding `audio`, `cyber`, `embedding`, `live`, `robotics`, `transcribe`, and `tts` families, capped at **10 options** per role. Arbitrary free-text model IDs are not accepted; if a previously saved model drops out of discovery, it stays selectable as **`Current custom model:`**.
- **Pricing and verification**: A model appearing in the list does not guarantee project quota or workflow compatibility — review the panel's **Pricing** link and test each role directly (ask a question for Primary, summarize a file for Utility, generate a cover image for Image). Model settings never change any user's **None / Ask / Create** tier or workspace permissions.
