"""Function declaration and handler for on-demand AI guideline bundles."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User

from google.genai import types

from lagniappe.core.tools.ai.debug import ai_debug
from lagniappe.core.tools.ai.external.connector_guidance import (
    EXTERNAL_CONNECTOR_GUIDELINES,
)
from lagniappe.core.tools.ai.guidelines import (
    CATEGORY_GENERATION_GUIDELINES,
    FORM_ENTITY_BOUNDARIES,
    IMPORT_MIGRATION_GUIDELINES,
    REPORT_DOCUMENT_GUIDELINES,
    FORM_AUTOFILL_RULES,
    LAGNIAPPE_WORKSPACE_CONCEPTS,
    FILE_ORGANIZATION_GUIDELINES,
    REPORT_PROPOSAL_GUIDELINES,
    PROJECT_COMPLEXITY_GUIDELINES,
    PROJECT_GENERATION_GUIDELINES,
    REPORT_TASK_SCHEDULING_GUIDELINES,
    SCHEMA_TYPE_GUIDELINES,
    SCHEMA_EVOLUTION_GUIDELINES,
    SUBMISSION_OUTPUT_REQUIREMENTS,
    SUMMARY_GENERATION_GUIDELINES,
    WORKSPACE_DESIGN_GUIDELINES,
)


SCHEMA_FIELD_TYPES = (
    "checkbox",
    "html",
    "input",
    "link",
    "location",
    "radio",
    "select",
    "signature",
    "table",
    "textarea",
    "todo",
)

SCHEMA_DEFINITION_RULES = {
    "input": "Specify input: text, number, email, tel, date or time.",
    "textarea": "Multi-line plain text. Use for narrative answers.",
    "checkbox": (
        "Boolean answer. A required checkbox must be checked to complete the task: "
        "use it for mandatory affirmative acknowledgements, not questions where No is valid. "
        "For a required Yes/No answer, use a radio or single selection with distinct "
        "non-empty string option values. An optional checkbox may remain unchecked."
    ),
    "radio": "Supply options as {value, label} objects with unique nonempty string values.",
    "select": (
        "Supply options as {value, label} objects with unique nonempty string values. "
        "Set multiple: true only for multiple choices."
    ),
    "table": (
        "Supply columns with exact row-prefixed IDs, titles and types. Columns allow "
        "input (with its input subtype), checkbox, and link. Include the actual "
        "column types in field_types when requesting guidance."
    ),
    "todo": "Ordered checklist; available only in Task Forms.",
    "link": "Specify location: in for a related workspace entity, out for an external URL.",
    "location": "Address field with place lookup. Use for geographic addresses.",
    "signature": "Electronic signature capture for consent or approval.",
    "html": (
        "Supply nonempty content_markdown, never raw html. Use only essential static "
        "information; omit generic instructions and filler."
    ),
}

FORM_DESIGN_GUIDELINES = """
### Form purpose

Add structured answers specific to the Page or Task. Avoid duplicating its name,
description, category, files, document, parent Page, project, assignee or due date
unless the user requests a separate field. Prefer useful repeatable data over
generic filler. Mark a field required only when its answer is necessary.
"""
ACTION_GUIDELINES = {
    **{name: 'Use data.entity and data.changes with exact references. Omitted fields are unchanged. Patch selected answers with changes.submission keyed by exact field IDs. Reassigning a Form requires a complete target submission, including empty values. Pair answer migration and description cleanup in one action. Use $action_id to refer to an earlier created Form or model task. Only active tasks can be restructured. Model defaults affect future tasks only. Project model_tasks must include every model exactly once. Example data: {"entity":"hash:012345abcdef","changes":{"submission":{"textarea-notes":"Updated notes"}}}.' for name in ("update_task", "update_page", "update_project", "update_category", "update_model_task")},
    **{name: 'Permanently delete one exact existing record via data.entity (hash reference). Never target user personal pages or Uncategorized Pages. Plans containing deletes pause for browser confirmation on ordinary user accounts.' for name in ("delete_page", "delete_task", "delete_category", "delete_project", "delete_model_task", "delete_file")},
    "replace_page_document": "Replace one editable Page document only when explicitly requested. Read get_entities(view=edit) and verify page_document_markdown_complete before editing the projection. Supply the complete replacement in document_markdown. Preserve existing page-owned images via their exact ![alt](doc-image:image_...) tokens, and insert new verified raster image Files (staged with file_usage='document_image' or viewable in the workspace) via ![alt](doc-image:hash:<12-character-hash>) (optional \"Caption\" title); external image URLs are rejected. The server pins the previous version, adds trusted source/time attribution, and applies a normal collaborative edit. Unsaved collaborative edits stop execution for retry. Concurrent/offline edits follow normal CRDT rules.",
    "append_page_document": "Add only the requested text in document_markdown to one editable Page (page or page_action). Starts a missing document; never replaces existing text. New inline images may reference verified raster image Files (staged with file_usage='document_image' or viewable in the workspace) via ![alt](doc-image:hash:<12-character-hash>) (optional \"Caption\" title); external image URLs are rejected. The server adds trusted source/time attribution. Read existing content first. Unsaved collaborative edits or an uninitialized older document stop execution for a safe retry. Inline edits belong in the editor.",
    "replace_project_document": "Replace one editable Project document only when explicitly requested. Read get_entities(view=edit) and verify project_document_markdown_complete before editing the projection. Supply the complete replacement in document_markdown. Preserve existing project-owned images via their exact ![alt](doc-image:image_...) tokens, and insert new verified raster image Files via ![alt](doc-image:hash:<12-character-hash>).",
    "append_project_document": "Add only the requested text in document_markdown to one editable Project (project or project_action). Starts a missing document; never replaces existing text. Read existing content first.",
    "complete_task": "Check off one exact existing Task via data.task at the current execution time. No name-based matching, replacement submission, or historical completed_on override. For a source-dated completed occurrence, use create_task with completed=true, completed_on, and the exact task reference when reusing a Task. Preserve existing fields and attachments; normal required-field and recurring-task rules apply at browser execution. Put update_task first and list its action id in depends_on when completing with details. An already-completed Task is a no-op.",
    "reopen_task": "Reopen one exact completed editable Task via data.task, archiving its completed run into TaskHistory and clearing its live submission and due date. An already-open Task is a no-op. To reopen and edit/fill a task in one plan, place reopen_task before update_task targeting the same Task.",
    "create_form": "Create forms before actions that reference them; use the matching page_form or task_form bundle.",
    "create_category": "Create a category only for a durable collection; reference an earlier default page-form action only when the collection is homogeneous.",
    "create_project": "Create a project before its model tasks and use it for a durable area of goal-directed work. Optional document_markdown initializes the Project document.",
    "create_model_task": "Create a model task after its Project and optional task Form; model tasks describe reusable work types.",
    "create_page": "Choose the stable subject, compare plausible existing Pages, use an executable Category/Form reference, and include grounded final submission values when the workflow requires them. Optional document_markdown may embed verified raster image Files (staged with file_usage='document_image' or viewable in the workspace) via ![alt](doc-image:hash:<12-character-hash>) (optional \"Caption\" title); external image URLs are rejected.",
    "create_artifact": "Save a self-contained interactive HTML document as a File on the editable Page. Put all JavaScript, CSS and data inside the document, and use script elements with event listeners. External URLs cannot supply runtime dependencies.",
    "update_artifact": "Update an existing editable interactive HTML artifact File in place via data.file without recreating it or breaking its hash, ownership, or published public URL. Read the current HTML first via get_file (returned in content), then supply either full replacement data.artifact_html or ordered search-and-replace data.edits ([{old_text, new_text, replace_all?}]) plus optional data.name. Updating a published public artifact pauses for browser confirmation on ordinary user accounts.",
    "set_page_image": "Set or replace the Page Image (Page Photo card) on an editable Page (data.page) or earlier create_page action (data.page_action) using data.file (a verified JPEG, PNG, GIF, or WebP File up to 10 MiB from this Plan's uploads or staged URL images with file_usage='page_image', or an existing viewable workspace File). Uploads classified as page_image stay unattached and need no attach_file or summarize_file action. Use at most one Page Image action per Page. Replacing an existing Page Image pauses for browser confirmation on ordinary user accounts.",
    "remove_page_image": "Remove the current Page Image from an exact editable existing Page via data.page. Use at most one Page Image action per Page. Plans containing remove_page_image pause for browser confirmation on ordinary user accounts.",
    "create_note": "Save a short Note with non-empty data.body. Omit data.page and data.page_action to create a personal Home note (visibility defaults to 'private'; 'everyone' on Home requires site edit permission). Supply an editable data.page or earlier data.page_action to attach a Note to that Page (visibility 'private' or 'everyone'). Use Notes for brief reminders, observations, or quick captures—use Page documents for longer structured reference content.",
    "update_note": "Edit an existing Note via its exact hash token in data.note (from get_notes or get_page_details). Supply data.body and/or data.visibility ('private' or 'everyone'; making a Home note visible to everyone requires site edit permission).",
    "delete_note": "Permanently delete an existing Note via its exact hash token in data.note (from get_notes or get_page_details). Pauses for browser confirmation on ordinary user accounts.",
    "create_task": "Use an editable Page or earlier page action, a stable work name, and task Forms only. For one source-dated completed occurrence, use one create_task with completed=true and completed_on from the source; supply the exact task reference to reuse an existing Task, plus the required name and page/page_action. Future-dated work must remain open. Do not invent a second completion for today. To check off existing work now while preserving its details, use complete_task. Only when evidence contains multiple occurrences, create the latest dated completion first, then another create_task with task_action pointing to that earlier action and the older completed_on date. Both actions supply name and page/page_action; the older occurrence leaves the latest completion intact.",
    "update_form_schema": "Preview exact-ID schema operations, explain destructive changes, and place the update before actions that use it. The user reviews the plan.",
    "attach_file": "Attach the exact report file ref to data.entity (an editable existing Page, Task or task history) or data.entity_action (an earlier create_page/create_task action). Each File has one owning Page or Task. Unowned uploads acquire that owner; repeating the same attachment is a no-op. A different owner is rejected: use move_file only for an explicit ownership change, or link to the existing File URL elsewhere. This does not convert the File into document text. Completed-occurrence evidence targets that occurrence and remains owned by its live Task.",
    "move_task": "Use exact editable source and destination references; propose only requested moves.",
    "move_file": "Use an exact file and editable source/destination; preserve evidence attachments required by the plan.",
    "suggest_page_deletion": "Return only as a final manual-cleanup suggestion after useful content is preserved; the runner does not automatically delete it.",
    "summarize_file": "Summarize only uploads classified as organize, once per exact report file ref, with a grounded full-file summary, two distinct broad retrieval terms, and normally search=true. Evidence-only uploads and existing workspace files do not require summary actions. Correct existing File descriptions with update_file.",
    "update_file": "Edit an existing File's name and/or description with data.entity and data.changes. Read get_entities(view=edit) first. Omitted fields are preserved; description=null clears it. Name must be nonempty. File contents, filename, attachments, and processing settings are preserved; description search follows whether the description is nonempty, as in File Info. No upload, retrieval terms, or file_usage entry is needed for the existing File. Current File edit permission is checked at review and execution.",
    "skip": "Use only when an artifact truly should not be saved or the user explicitly excluded it.",
    "needs_review": "Use when a real human judgment remains; do not use it to avoid documented schema or reference work.",
}


GUIDELINE_BUNDLES = {
    "filing": {
        "description": "Organize uploaded or existing workspace files from evidence and context.",
        "instructions": (
            "Settle targets and structure, then author all final form submissions "
            "and updates in the same proposal. Use the current action contract. "
            "Read specialized guidelines only for rules not already supplied."
        ),
        "sections": (
            LAGNIAPPE_WORKSPACE_CONCEPTS,
            FILE_ORGANIZATION_GUIDELINES,
        ),
    },
    "category": {
        "description": "Rules for proposing a new category and optional page form.",
        "sections": (
            CATEGORY_GENERATION_GUIDELINES,
            "Read page_form guidance if proposing a default Page Form; a category does not require one.",
        ),
    },
    "project": {
        "description": "Rules for proposing projects, model tasks, and model-task forms.",
        "sections": (
            PROJECT_GENERATION_GUIDELINES,
            PROJECT_COMPLEXITY_GUIDELINES,
            "Read task_form guidance if proposing a Form for a model task.",
        ),
    },
    "page_form": {
        "description": "Rules for proposing a reusable page form schema.",
        "sections": (FORM_DESIGN_GUIDELINES,),
    },
    "task_form": {
        "description": "Rules for proposing a reusable task form schema.",
        "sections": (FORM_DESIGN_GUIDELINES,),
    },
    "form_autofill": {
        "description": "Rules for filling a page or task submission from context/files.",
        "sections": (
            FORM_AUTOFILL_RULES,
            SUBMISSION_OUTPUT_REQUIREMENTS,
            SCHEMA_TYPE_GUIDELINES,
        ),
    },
    "page_document": {
        "description": "Rules for optional report page document Markdown.",
        "sections": (REPORT_DOCUMENT_GUIDELINES,),
    },
    "file_summary": {
        "description": "Rules for deciding when and how a file summary should support search.",
        "sections": (SUMMARY_GENERATION_GUIDELINES,),
    },
    "schema_evolution": {
        "description": "Rules for reviewed schema edits, affected-entity previews and AI conversions.",
        "sections": (SCHEMA_EVOLUTION_GUIDELINES,),
    },
    "report_actions": {
        "description": "Detailed report action and output contract.",
        "sections": (REPORT_PROPOSAL_GUIDELINES,),
    },
    "workspace_design": {
        "description": "Rules for designing a cohesive new tracking setup across categories, projects, model tasks, and forms from a user goal.",
        "sections": (
            LAGNIAPPE_WORKSPACE_CONCEPTS,
            FORM_ENTITY_BOUNDARIES,
            WORKSPACE_DESIGN_GUIDELINES,
        ),
    },
    "import_migration": {
        "description": "Rules for migrating notes, pages, databases, tasks, and files from another tool or export folder into Lagniappe.",
        "sections": (
            LAGNIAPPE_WORKSPACE_CONCEPTS,
            FORM_ENTITY_BOUNDARIES,
            IMPORT_MIGRATION_GUIDELINES,
        ),
    },
    "external_connector": {
        "description": "Runbook for building deterministic, zero-AI external API connectors via MCP setup and /api/v1 runtime sync scripts.",
        "sections": (
            LAGNIAPPE_WORKSPACE_CONCEPTS,
            EXTERNAL_CONNECTOR_GUIDELINES,
        ),
    },
}



EXTERNAL_FORM_AUTOFILL_BUNDLE = {
    "description": "Final form submissions and grounded field updates for external proposals.",
    "instructions": (
        "Author final values in the current external action schema. For "
        "update_task, return only the selected grounded updates; "
        "do not copy unrelated existing values into data.changes.submission."
    ),
    "sections": (
        FORM_AUTOFILL_RULES.replace(
            "- Preserve every non-empty value in the existing submission unchanged. Treat\n"
            "  blank or absent values as the fields available for autofill.",
            "- Preserve existing non-empty values by default. Fill blank or absent "
            "fields from evidence. Replace an existing value only when the user "
            "requests a grounded correction or the assigned evidence clearly "
            "supersedes it; preserve unresolved conflicts for review.",
        ),
        SUBMISSION_OUTPUT_REQUIREMENTS.replace(
            "- Submission objects should contain all properties from the partial submission (if provided) unaltered.",
            "- New submission objects retain supplied partial values unless a "
            "grounded correction is required. For update_task, "
            "include only grounded changes using exact schema field ids.",
        ),
        SCHEMA_TYPE_GUIDELINES,
    ),
}


SUBMISSION_PATCH_BUNDLE = {
    "description": "Grounded changes to selected existing form fields.",
    "instructions": "Return final updates in the current workflow's action schema.",
    "sections": (
        "Use exact Page/Task references and schema field ids. Reuse known schema "
        "and values, or get_schema(include_values=true) when needed. Include only "
        "requested, evidence-supported changes; omitted fields remain unchanged. "
        "Do not invent missing facts or silently resolve conflicting evidence. "
        "For newly added fields, depend on the preceding update_form_schema action. "
        "Use data.entity for the exact target and data.changes.submission for an "
        "object keyed by field IDs. Form reassignment requires all target fields; "
        "an unchanged Form accepts selected fields only.",
        SCHEMA_TYPE_GUIDELINES,
    ),
}


GET_GUIDELINES = types.FunctionDeclaration(
    name="get_guidelines",
    description=(
        "Return detailed prompt guidelines for one or more report-planning subtasks "
        "in a single call. Supply either task (one bundle) or tasks (an array of "
        "bundles, e.g. tasks=[\"filing\", \"report_actions\"] with actions=[...]). "
        "Include filing when organizing uploaded or existing workspace files; "
        "evidence-only questions do not need filing guidance. "
        "Include workspace_design when designing a new tracking setup from scratch. "
        "Include import_migration when migrating data from another tool or export folder. "
        "Include external_connector when building a deterministic external API connector script. "
        "Use the other bundles for detailed rules about generated structure, form "
        "schemas, form submissions, page documents, file summaries, or action data."
    ),
    parameters=types.Schema.model_validate({
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "enum": sorted(GUIDELINE_BUNDLES),
                "description": "Single guideline bundle to retrieve. Omit when using tasks.",
            },
            "tasks": {
                "type": "array",
                "items": {"type": "string", "enum": sorted(GUIDELINE_BUNDLES)},
                "description": (
                    "Multiple guideline bundles to retrieve in one call, deduplicated "
                    "into a single response. Omit when using task."
                ),
            },
            "field_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(SCHEMA_FIELD_TYPES)},
                "description": (
                    "Optional actual schema element types, including nested table "
                    "column types. For schema_evolution include source and destination "
                    "types. Filters both schema definitions and value guidance."
                ),
            },
            "actions": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": sorted(ACTION_GUIDELINES),
                },
                "description": (
                    "Required nonempty selection when report_actions is requested; "
                    "returns exact schemas and rules for those proposal action types. "
                    "For form_autofill alone, select [update_task] and/or [update_page] "
                    "for patch guidance instead of full autofill."
                ),
            },
        },
    }),
)


def execute_get_guidelines(args: Mapping[str, object], _user: User) -> Mapping[str, object]:
    """Return guidelines for the built-in provider's current workflow stage."""
    return _guidelines_result(args, external=False)


def execute_external_get_guidelines(args: Mapping[str, object], _user: User) -> Mapping[str, object]:
    """Compose external authoring guidance from trusted API dispatch context."""
    return _guidelines_result(args, external=True)


def _selected_tasks(args: Mapping[str, object]) -> tuple[list[str] | None, dict[str, object] | None]:
    has_task = "task" in args and args.get("task") is not None
    has_tasks = "tasks" in args and args.get("tasks") is not None
    if has_task and has_tasks:
        return None, {"error": "Supply either task or tasks, not both."}
    if not has_task and not has_tasks:
        return None, {
            "error": "Supply task or a nonempty tasks array.",
            "available": sorted(GUIDELINE_BUNDLES),
        }
    if has_task:
        task = args.get("task")
        if not isinstance(task, str) or task not in GUIDELINE_BUNDLES:
            ai_debug(
                "tool.get_guidelines.result",
                task=task,
                error="unknown",
                available=sorted(GUIDELINE_BUNDLES),
            )
            return None, {
                "error": "Unknown guidelines task.",
                "available": sorted(GUIDELINE_BUNDLES),
            }
        return [task], None

    raw_tasks = args.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        return None, {
            "error": "tasks must be a nonempty array.",
            "available": sorted(GUIDELINE_BUNDLES),
        }
    normalized = list(dict.fromkeys(str(item).strip().casefold() for item in raw_tasks))
    invalid = [item for item in normalized if item not in GUIDELINE_BUNDLES]
    if invalid:
        ai_debug(
            "tool.get_guidelines.result",
            tasks=normalized,
            error="unknown",
            available=sorted(GUIDELINE_BUNDLES),
        )
        return None, {
            "error": "Unknown guidelines task.",
            "invalid": invalid,
            "available": sorted(GUIDELINE_BUNDLES),
        }
    return normalized, None


def _bundle_sections(
    task: str,
    *,
    external: bool,
    field_types: list[str] | None,
    actions: list[str] | None,
    use_patch_bundle: bool,
) -> tuple[dict[str, object], list[str], str]:
    bundle: dict[str, object] = dict(GUIDELINE_BUNDLES[task])
    if task == "form_autofill":
        if use_patch_bundle:
            bundle = dict(SUBMISSION_PATCH_BUNDLE)
        elif external:
            bundle = dict(EXTERNAL_FORM_AUTOFILL_BUNDLE)
    raw_sections = bundle["sections"]
    assert isinstance(raw_sections, tuple)
    section_items: tuple[str, ...] = tuple(str(item) for item in raw_sections)
    if task in {"page_form", "task_form", "schema_evolution"}:
        section_items = (
            *section_items,
            _schema_definition_guidance(field_types, page_form=task == "page_form"),
        )
        bundle = {**bundle, "sections": section_items}

    sections: list[str] = []
    for section in section_items:
        if section == SCHEMA_TYPE_GUIDELINES and field_types is not None:
            section = _schema_type_guidance(field_types)
        sections.append(section)
    if task == "report_actions":
        assert actions
        sections.extend((
            _selected_action_guidance(actions),
            "### Output Boundary\n\nUse the action fields and final JSON "
            "shape defined by the current report response schema.",
        ))

        if "create_task" in actions:
            sections.append(REPORT_TASK_SCHEDULING_GUIDELINES)
        if "summarize_file" in actions:
            sections.append(SUMMARY_GENERATION_GUIDELINES)

    instructions = str(
        bundle.get(
            "instructions",
            "Apply these guidelines when deciding or shaping report proposal action "
            "data. Do not change the final report JSON shape.",
        )
    )
    if external and task == "report_actions":
        instructions = (
            "Apply only the actions and fields in the current external plan "
            "contract; author all final submission/update values before saving "
            "the proposal. Read tools never execute the proposal."
        )
    return bundle, sections, instructions


def _guidelines_result(args, *, external):
    ai_debug("tool.get_guidelines.request", task=args.get("task"), tasks=args.get("tasks"))
    requested_tasks, error = _selected_tasks(args)
    if error or not requested_tasks:
        return error

    field_types, error = _selected_values(
        args.get("field_types"), SCHEMA_FIELD_TYPES, "field_types"
    )
    if error:
        return error
    actions, error = _selected_values(
        args.get("actions"), tuple(ACTION_GUIDELINES), "actions"
    )
    if error:
        return error

    has_report_actions = "report_actions" in requested_tasks
    has_form_autofill = "form_autofill" in requested_tasks
    if has_report_actions and not actions:
        return {"error": "report_actions requires a nonempty actions array."}

    patch_only_actions = bool(actions) and set(actions or ()) <= {"update_task", "update_page"}
    if actions is not None and has_form_autofill and not has_report_actions:
        if not patch_only_actions:
            return {"error": "form_autofill actions must select update_task and/or update_page."}
    elif actions is not None and not has_report_actions:
        return {"error": "actions is supported only for task=report_actions or form_autofill."}

    use_patch_bundle = has_form_autofill and patch_only_actions

    descriptions: list[str] = []
    instruction_lines: list[str] = []
    combined_sections: list[str] = []
    seen_sections: set[str] = set()
    for task in requested_tasks:
        bundle, sections, instructions = _bundle_sections(
            task,
            external=external,
            field_types=field_types,
            actions=actions,
            use_patch_bundle=use_patch_bundle,
        )
        description = str(bundle["description"])
        if description not in descriptions:
            descriptions.append(description)
        if instructions not in instruction_lines:
            instruction_lines.append(instructions)
        for section in sections:
            cleaned = section.strip()
            if cleaned and cleaned not in seen_sections:
                seen_sections.add(cleaned)
                combined_sections.append(cleaned)

    guidelines = "\n\n".join(combined_sections)
    combined_instructions = " ".join(instruction_lines)
    combined_description = " ".join(descriptions)
    ai_debug(
        "tool.get_guidelines.result",
        tasks=requested_tasks,
        description=combined_description,
        section_count=len(combined_sections),
        chars=len(guidelines),
    )
    content = f"{combined_instructions}\n\n{guidelines}"
    result: dict[str, object] = {
        "task": requested_tasks[0] if len(requested_tasks) == 1 else ",".join(requested_tasks),
        "description": combined_description,
        "guidelines": content,
        "content_bytes": len(content.encode("utf-8")),
        "section_count": len(combined_sections),
        "filters": {
            **({"field_types": field_types} if field_types is not None else {}),
            **({"actions": actions} if actions is not None else {}),
        },
    }
    if len(requested_tasks) > 1:
        result["tasks"] = requested_tasks
    if has_report_actions:
        assert actions
        from ..reporting.contracts.schema import report_proposal_response_schema, external_report_proposal_response_schema

        schema = (
            external_report_proposal_response_schema(allowed_actions=actions, include_submission_fields=True, require_file_summary_terms=True)
            if external else report_proposal_response_schema(actions, include_submission_fields=True)
        )
        items = schema["properties"]["actions"]["items"]
        assert isinstance(items, dict)
        result["action_schema"] = {**items, **({"$defs": schema["$defs"]} if "$defs" in schema else {})}
    return result


def _selected_values(value, allowed, field):
    if value is None:
        return None, None
    if not isinstance(value, list):
        return None, {"error": f"{field} must be an array."}
    normalized = list(dict.fromkeys(str(item).strip().casefold() for item in value))
    invalid = [item for item in normalized if item not in allowed]
    if invalid:
        return None, {
            "error": f"Unknown {field} value.",
            "invalid": invalid,
            "allowed": sorted(allowed),
        }
    return normalized, None


def _schema_type_guidance(field_types):
    from ..guidelines.field_types import schema_type_guidance

    return schema_type_guidance(field_types)


def _schema_definition_guidance(field_types, *, page_form=False):
    selected = SCHEMA_FIELD_TYPES if field_types is None else field_types
    sections = [
        "### Form schema definitions\n\n"
        "A Form schema is an array of field objects with id, type and title. "
        "New IDs use type- plus eight alphanumeric characters starting with a letter; "
        "table column IDs use row- instead. Preserve existing IDs during updates. "
        "Optional shared settings include placeholder and required (boolean). "
        "Visibility/status conditions must reference actual field IDs."
    ]
    for field_type in selected:
        if page_form and field_type in {"todo", "signature", "html"}:
            continue
        sections.append(
            f"#### `{field_type}` schema\n\n{SCHEMA_DEFINITION_RULES[field_type]}"
        )
    return "\n\n".join(sections)


def _selected_action_guidance(actions):
    lines = [
        "### Selected Action Planning",
        "",
        "Actions must be ordered before their dependants. Existing entities use "
        "exact tool-returned hash tokens; newly created entities use earlier action ids.",
    ]
    lines.extend(f"- `{action}`: {ACTION_GUIDELINES[action]}" for action in actions)
    return "\n".join(lines)
