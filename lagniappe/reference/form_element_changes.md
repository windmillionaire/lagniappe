---
title: Converting and Deleting Form Elements
category: pages_and_forms
keywords:
  - convert field
  - replace or delete
  - replace with
  - delete element
  - ai conversion
  - conversion instructions
  - form update
  - form migration
  - existing answers
  - retry form update
  - view changes
  - before and after
  - table columns
  - remove option
related:
  - form_builder
  - form_settings
  - task_history
---
Replace or Delete stages schema conversions and deletions inside your Form Builder draft and migrates existing pages or tasks once you click Save.

Builder **Undo** reverses staged draft edits *before* saving; once you save and migration runs, Undo cannot roll back converted or cleared answers. Renames, reorders, additions, Required/Default/Visibility/Status updates, and deleting static **Document** or **Status** blocks save immediately without locking — only deleting answer-bearing fields, type conversions, removing saved options, or removing/converting saved Table columns trigger a migration. See [Form Builder](/help/form_builder) and [Forms](/manual/forms#changing-forms).

## Converting field values

1. Select a saved or draft element on the canvas, click **Replace or Delete**, pick a target from **Replace With** (grouped into **Deterministic conversions** and **AI conversions**), and click **Convert**.
2. **Deterministic conversions**: Follow predictable rules (for example, `"42"` converts to a Number while `"unknown"` clears). Form **Edit** permission alone authorizes deterministic conversions and deletions.
3. **AI-assisted conversions**: Require Form **Edit** permission, **Create** AI access, and **View** access on **every affected page or task** (if any attached record is restricted and hidden from you, the update is rejected before modifying anything and must be run by an Administrator). You can add up to **4,000 characters** of **Conversion instructions (optional)** per AI-converted field before saving.
4. **Target configuration before Save**:
   - When converting to **Table** via AI, define your destination columns before clicking **Save** (only the 6 scalar Input subtypes, **Checkbox**, and **External Link** columns are accepted — **Internal Link** columns are rejected).
   - **Multiple** on **Select** stays disabled on saved fields (even after converting to Select), and converting between single and multi-select is not offered in the builder UI.

## Conversion compatibility matrix

- **Input (Text)** → *Deterministic*: `Text` (Textarea), `Number`, `Email`, `Phone Number`, `Date`, `Time`.
- **Input (Number, Email, Phone Number, Date, Time)** → *Deterministic*: `Input (Text)`, `Text` (Textarea) only.
- **Text (Textarea)** → *Deterministic*: `Input (Text)` (newlines become spaces); *AI*: `Table`, `Todo List` *(Task Forms only)*.
- **Checkbox** → *Deterministic*: `Input (Text)` (`True`/`False`), `Radio Group`, `Select` (single; auto-creates `True` and `False` options).
- **Radio Group ↔ Select (single)** → *Deterministic*: `Input (Text)` (selected label) and each other (keeps options).
- **Select (multiple)** → *Deterministic*: `Input (Text)` (flattened labels), `Radio Group` (keeps options; records with > 1 selected choice clear).
- **External Link** → *Deterministic*: `Input (Text)` (URL), `Bookmark` *(Page Forms)*.
- **Bookmark** → *Deterministic*: `Input (Text)`, `Text` (Textarea), `External Link`, `Radio Group`, `Select`.
- **Location** → *Deterministic*: `Input (Text)` (comma-joined place/address).
- **Table** → *Deterministic*: `Text` (Textarea as Markdown table); *AI*: `Todo List` *(Task Forms only)*. Editing an individual saved Table column supports deterministic conversions only.
- **Todo List** → *Deterministic*: `Text` (Textarea as Markdown checklist); *AI*: `Table`.
- **Delete-only (cannot be converted)**: **Internal Link**, **Signature**, **Document**, and **Status**. Reserved Page fields (`name`, `description`) cannot be deleted or converted.

## Deleting elements, saved filter cleanup, completed tasks, and monitoring updates

- **Affected Saved Filters confirmation preview**: Before saving a breaking schema change, Lagniappe checks whether any Category or Project saved filters reference removed fields, incompatibly converted fields, or removed options/Table columns. If any are affected, an **Affected Saved Filters** modal lists each visible filter (**Will be updated** or **Will be deleted** with exact dropped conditions, plus a privacy-safe count of any affected filters in restricted categories or projects) so you can **Cancel** or **Continue & Save**. Once the migration publishes, affected saved filters are automatically pruned (or deleted if no conditions remain).
- **What changes on Save**: Deleting removes the field and clears its values from live submissions (and clears pending AI autofill reviews on affected records). **Archived Task History** entries are immutable and stay faithful to their original form generation (and **Expanded Task History** merges compatible fields while keeping incompatible conversions distinct with `(vN)` generation suffixes). **Currently completed tasks** (not yet reopened) have their live submission updated while automatically snapshotting the pre-change submission so editors see **View Original Submission** and can choose which version to archive on reopen — see [Task Completion and History](/help/task_history).
- **Locking, Retry, and `View changes`**: While migrating, builder panels turn inert (`Schema migration in progress, Save temporarily disabled`), attached records cannot save edits, and form filters/columns pause temporarily (records/forms exceeding **900 KB** fail safely without partial writes). When finished, the builder reports **Form update finished.** or **Form update needs attention.** with error details, links to visible affected records, and **Retry** (resumes from the checkpoint without re-running completed records; pre-apply rejections leave your draft intact). Affected incomplete tasks and pages display **This form was updated. View changes** comparing **Before** vs. **Converted value** / **After the update** until the next save, completion, or reopen.
