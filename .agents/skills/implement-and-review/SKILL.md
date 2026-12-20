---
name: implement-and-review
description: >-
  End-to-end feature implementation and interactive visual QA review workflow.
  Use when the user asks to "implement and review", "build and QA", "build and
  verify", or generate an interactive HTML QA checklist (with per-item notes and
  pasted screenshots) for a feature, wave, or bug-fix batch.
---

# Implement and Review Workflow

Use this runbook whenever the user wants to implement a feature or change batch
and review it visually via an interactive HTML checklist in `reports/qa/`.

## Helper Scripts

- **Checklist generator:** [build_checklist.py](./scripts/build_checklist.py)
  (renders [checklist-template.html](./resources/checklist-template.html) into
  `reports/qa/<slug>-checklist.html`).
- **Feedback unpacker:** [unpack_feedback.py](./scripts/unpack_feedback.py)
  (safely unpacks exported `*-qa-bundle.zip` files into `reports/qa/feedback/`
  and prints flagged items alongside exact screenshot paths).

## Step-by-Step Procedure

### 1. Align on Scope

- If requirements or UX choices are open-ended, clarify the key decisions before
  coding (or suggest `/grill-me` for larger multi-part changes).
- Keep the review unit cohesive so the checklist stays scannable (typically
  1–6 sections, 4–25 concrete checks).

### 2. Implement, Build, and Test

- Implement the change following `AGENTS.md` and `lagniappe-ui` conventions
  (reuse Lagniappe Jinja macros, TS primitives, and semantic styles).
- Rebuild generated frontend assets when frontend code or styles change
  (`npm run dev` or `npm run build` as appropriate).
- Run focused validation before handing off for visual QA:
  - Targeted tests (`venv/bin/python run.py test <path-or-suite>`)
  - Relevant static checks (`venv/bin/python -m ruff check .`,
    `venv/bin/python -m ty check`, `npm run typecheck`, `npm run check`)
  - Relevant contract checks when touching templates, styles, or entity
    mutations (`run.py ui-contracts --changed --check`,
    `run.py style-contracts --check`, `run.py template-contracts --changed --check`).

### 3. Deploy and Seed Fixtures (When Reviewing Live)

- Check the active checkout's configured target per `AGENTS.md` before deploying
  or linking to a live instance; never hardcode an installation URL into tracked
  files.
- Deploy when the user wants to test against the configured instance (e.g.
  `./setup.sh update` after verifying target settings).
- If any checklist check requires specific records (pages, categories, forms,
  tasks, notes, messages), create realistic fixtures up front (using the active
  installation's authorized MCP/tools when available) and reference their exact
  names/paths in the checklist items.

### 4. Generate the Interactive HTML Checklist

Build a concise JSON specification and pipe it into `build_checklist.py` (using
`venv/bin/python`):

```sh
venv/bin/python .agents/skills/implement-and-review/scripts/build_checklist.py - \
  --output reports/qa/<slug>-checklist.html <<'EOF'
{
  "slug": "feature-a-r1",
  "title": "Feature A — Visual QA Checklist",
  "badge": "Round 1",
  "targetUrl": "https://your-configured-app-origin",
  "targetLabel": "your-configured-app-origin",
  "scope": "Concise summary of what changed",
  "calloutHtml": "<strong>Fixtures ready:</strong> describe any seeded test items or preconditions.",
  "defaultChecked": [],
  "sections": [
    {
      "id": "core-flow",
      "title": "Core Interaction",
      "items": [
        {
          "id": "shortcut-opens-panel",
          "title": "Shortcut opens the panel without hijacking text inputs",
          "detailHtml": "Press <kbd>Ctrl</kbd>+<kbd>K</kbd> on Home, then verify typing inside a note textarea is unaffected."
        }
      ]
    }
  ]
}
EOF
```

Checklist authoring rules:

- Write **observable, click-by-click** verification steps (`detailHtml` supports
  `<code>`, `<kbd>`, `<strong>`, and `<a target="_blank" rel="noopener noreferrer">`;
  use plain `detail` when no inline formatting is needed).
- Give every item a short, stable, unique `id` (it becomes the screenshot
  filename prefix in exported bundles and carries over into follow-up rounds).
- Save generated checklists under `reports/qa/` (untracked by Git, gcloud, and
  Docker) and give the user a clickable `file://` link to open in their browser.
- Remind the user they can click any item (or its notes box) and press
  `Ctrl/⌘+V` (or drag & drop) to attach screenshots directly to that item, then
  click **Export** (downloads a `.zip` bundle whenever screenshots are attached,
  or `.md` for text-only notes).

### 5. Process Returned QA Feedback & Iterate

When the user returns feedback:

- **Exported `.zip` bundle:** Run `unpack_feedback.py` to extract `qa-notes.md`,
  `qa-feedback.json`, and `screenshots/*` into `reports/qa/feedback/<bundle>/`:
  ```sh
  venv/bin/python .agents/skills/implement-and-review/scripts/unpack_feedback.py <path-to-bundle.zip>
  ```
- **Read everything before fixing:** Read the extracted `qa-notes.md` (or
  user-supplied `.md` / folder) **and** inspect every attached screenshot with
  `read_file` so visual context informs the diagnosis.
- **Fix, re-verify, and emit a focused follow-up checklist (Round 2+):**
  - Bump `slug` (e.g. `feature-a-r2`) so the new HTML file has a fresh browser
    storage key and doesn't collide with Round 1 state.
  - Pre-check already-passed items using `defaultChecked` (copy `checkedIds`
    from `qa-feedback.json`, excluding any items that were re-opened or fixed).
    Sections whose items are all pre-checked start collapsed automatically.
  - Mark every newly fixed item with `"recheck": true` (displays a
    `Fixed — re-check` pill) and summarize what changed in `calloutHtml`.

### 6. Commit on Sign-Off

- Do not commit until the user confirms the visual review passes.
- Verify `git status` only contains intended source/test changes (everything in
  `reports/qa/` remains untracked).
- Commit with a concise message matching repository conventions.

## Using From a Parent Wrapper Workspace

Antigravity discovers `.agents/skills/` natively when this repository is the
workspace root. When working from a parent deployment directory that contains
`lagniappe/` as a subdirectory, add a `.agents/skills.json` file in that parent
directory:

```json
{
  "entries": [
    {
      "path": "lagniappe/.agents/skills"
    }
  ]
}
```
