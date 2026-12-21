"""
AI tool declarations and execution handlers for Gemini function calling.

Provides tools that let the AI query the app's data at generation time:
- search_entities: ranked candidate search across the workspace
- get_entities: load full details of one or more known entities
- get_file: retrieve file content and attach supported small files for analysis
- get_category_pages: sample pages from a category to understand its content
- get_page_details: load a page, its model category, and optionally its tasks
- get_page_file_list: list files attached to a page
- get_page_tasks: load a page's tasks
- get_task_history: load completion history for a task
- get_category_details: load a page's model category
- list_workspace_resources: inventory categories, projects, model tasks, forms
- get_schema: load one form schema for a form, page, task, or model task
- get_form_instances: load pages/tasks using a form for reviewed batch updates
- get_filter_schema: describe project/category filter fields and comparators
- query_workspace_filter: filter project tasks or category pages via shared cache
- get_guidelines: retrieve detailed prompt guidelines on demand
- get_help: search, load, or list Lagniappe reference help articles
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict, cast, overload

if TYPE_CHECKING:
    from ...entities.user import User
    from .image_previews import ImagePreviewPart
    from .report_payloads import ReportToolPayloads
    from .reporting.url_images import StagedPreviewPart, StagedUrlImages
    from ...properties.file_assets import FilePart
    from ..deferred_jobs.control import DeferredExecutionControl

import json

from google.genai import types

from .function_definitions import (
    search,
    get_document_images,
    get_entity,
    get_file,
    get_forms,
    get_notes,
    get_pages,
    get_page_details,
    get_page_file_list,
    get_page_tasks,
    get_task_history,
    get_category_details,
    get_guidelines,
    get_help,
    get_schema,
    get_form_instances,
    preview_form_schema_update,
    list_resources,
    my_tasks,
    stage_image_from_url,
    workspace_filter,
)
from .debug import ai_debug, compact_value, debug_log
from .references import normalize_hash_references
from .function_definitions.output_schemas import OUTPUT_SCHEMAS, RESULT_PATHS

# Default for direct tool-enabled prompts without a workflow-specific limit.
type ToolMediaPart = FilePart | StagedPreviewPart | ImagePreviewPart
type ToolResult = Mapping[str, object] | list[dict[str, object]]
type ToolResponse = tuple[ToolResult, Sequence[ToolMediaPart]]


class _CompletedCall(Protocol):
    """A non-streaming provider call, after its argument fragments are assembled."""

    name: str
    args: dict[str, object]


class _SearchHandler(Protocol):
    def __call__(self, args: Mapping[str, object], user: User, *, candidate_search: bool) -> ToolResult: ...


class ToolDefinition(TypedDict):
    name: str
    description: str
    input_schema: dict[str, object]
    output_schema: Mapping[str, object]
    result_paths: Mapping[str, object]


MAX_TOOL_ITERATIONS = 12
TRACE_STRING_LIMIT = 500
TRACE_LIST_LIMIT = 5
TRACE_DEPTH_LIMIT = 2
FILE_PART_LIMIT_REASON = (
    "Original file was not attached because this tool turn reached the "
    "original-file attachment limit. Call get_file again for this file with "
    "include_original=true if the original is still necessary."
)


DECLARATIONS = {
    "get_help": get_help.GET_HELP,
    "search_entities": search.SEARCH_ENTITIES,
    "get_entity": get_entity.GET_ENTITY,
    "get_entities": get_entity.GET_ENTITIES,
    "get_file": get_file.GET_FILE,
    "get_document_images": get_document_images.GET_DOCUMENT_IMAGES,
    "get_category_pages": get_pages.GET_CATEGORY_PAGES,
    "get_category_forms": get_forms.GET_CATEGORY_FORMS,
    "get_page_details": get_page_details.GET_PAGE_DETAILS,
    "get_page_file_list": get_page_file_list.GET_PAGE_FILE_LIST,
    "get_page_tasks": get_page_tasks.GET_PAGE_TASKS,
    "get_task_history": get_task_history.GET_TASK_HISTORY,
    "get_category_details": get_category_details.GET_CATEGORY_DETAILS,
    "get_guidelines": get_guidelines.GET_GUIDELINES,
    "get_schema": get_schema.GET_SCHEMA,
    "get_form_instances": get_form_instances.GET_FORM_INSTANCES,
    "preview_form_schema_update": preview_form_schema_update.PREVIEW_FORM_SCHEMA_UPDATE,
    "list_workspace_resources": list_resources.LIST_WORKSPACE_RESOURCES,
    "get_my_tasks": my_tasks.GET_MY_TASKS,
    "get_notes": get_notes.GET_NOTES,
    "get_filter_schema": workspace_filter.GET_FILTER_SCHEMA,
    "query_workspace_filter": workspace_filter.QUERY_WORKSPACE_FILTER,
    "list_saved_filters": workspace_filter.LIST_SAVED_FILTERS,
    "run_saved_filter": workspace_filter.RUN_SAVED_FILTER,
}

# On-site planner tools that require an active report session and are not part of
# the stateless external REST read-only tool catalog.
PLANNER_ONLY_DECLARATIONS = {
    "stage_image_from_url": stage_image_from_url.STAGE_IMAGE_FROM_URL,
}

# Keep the original REST/call contract for existing clients and recorded prompts.
FUNCTION_TOOL = types.Tool(function_declarations=[
    declaration for name, declaration in DECLARATIONS.items() if name != "get_entity"
])


def build_function_tool(*names: str) -> types.Tool | None:
    """Build a types.Tool with only the requested function declarations."""
    declarations = [
        declaration
        for n in names
        if (declaration := DECLARATIONS.get(n) or PLANNER_ONLY_DECLARATIONS.get(n)) is not None
    ]
    if not declarations:
        return None
    return types.Tool(function_declarations=declarations)


HANDLERS: dict[str, Callable[[Mapping[str, object], User], ToolResult | ToolResponse]] = {
    "get_help": get_help.execute_get_help,
    "search_entities": search.execute_search,
    "get_entity": get_entity.execute_get_entity,
    "get_entities": get_entity.execute_get_entities,
    "get_file": get_file.execute_get_file,
    "get_document_images": get_document_images.execute_get_document_images,
    "get_category_pages": get_pages.execute_get_category_pages,
    "get_category_forms": get_forms.execute_get_category_forms,
    "get_page_details": get_page_details.execute_get_page_details,
    "get_page_file_list": get_page_file_list.execute_get_page_file_list,
    "get_page_tasks": get_page_tasks.execute_get_page_tasks,
    "get_task_history": get_task_history.execute_get_task_history,
    "get_category_details": get_category_details.execute_get_category_details,
    "get_guidelines": get_guidelines.execute_get_guidelines,
    "get_schema": get_schema.execute_get_schema,
    "get_form_instances": get_form_instances.execute_get_form_instances,
    "preview_form_schema_update": preview_form_schema_update.execute_preview_form_schema_update,
    "list_workspace_resources": list_resources.execute_list_workspace_resources,
    "get_my_tasks": my_tasks.execute_get_my_tasks,
    "get_notes": get_notes.execute_get_notes,
    "get_filter_schema": workspace_filter.execute_get_filter_schema,
    "query_workspace_filter": workspace_filter.execute_query_workspace_filter,
    "list_saved_filters": workspace_filter.execute_list_saved_filters,
    "run_saved_filter": workspace_filter.execute_run_saved_filter,
}


def _provider_schema_to_json(value):
    """Convert Google schema models into ordinary JSON Schema values."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", by_alias=True, exclude_none=True)
    if isinstance(value, dict):
        converted = {}
        for key, child in value.items():
            if key == "propertyOrdering":
                continue
            if key == "type" and isinstance(child, str):
                child = child.casefold()
            converted[key] = _provider_schema_to_json(child)
        return converted
    if isinstance(value, list):
        return [_provider_schema_to_json(child) for child in value]
    return value


TOOL_DEFINITIONS: dict[str, ToolDefinition] = {
    name: ToolDefinition(
        name=name,
        description=declaration.description or "",
        input_schema=cast(dict[str, object], _provider_schema_to_json(declaration.parameters)),
        output_schema=OUTPUT_SCHEMAS[name],
        result_paths=RESULT_PATHS[name],
    )
    for name, declaration in DECLARATIONS.items()
}


@overload
def tool_catalog(*, names: Iterable[str] | None = None, names_only: Literal[False] = False, transport: str | None = None) -> list[ToolDefinition]: ...
@overload
def tool_catalog(*, names: Iterable[str] | None = None, names_only: Literal[True], transport: str | None = None) -> list[str]: ...
@overload
def tool_catalog(*, names: Iterable[str] | None = None, names_only: bool, transport: str | None = None) -> list[ToolDefinition] | list[str]: ...
def tool_catalog(*, names: Iterable[str] | None = None, names_only: bool = False, transport: str | None = None) -> list[ToolDefinition] | list[str]:
    """Return the provider-neutral catalog used by external tool clients."""
    selected = list(DECLARATIONS) if names is None else list(dict.fromkeys(names))
    unknown = [name for name in selected if name not in DECLARATIONS]
    if unknown:
        raise ValueError(f"Unknown tool names: {', '.join(unknown)}")
    if names_only:
        return selected
    catalog: list[ToolDefinition] = []
    for name in selected:
        definition = TOOL_DEFINITIONS[name]
        if transport == "rest" and name == "get_file":
            definition = ToolDefinition(
                name=definition["name"],
                description=(
                    f"{definition['description']} In this REST API, "
                    "include_original=true returns a signed download_url that "
                    "expires after five minutes when original content is available; "
                    "treat that URL as a temporary credential and do not expose it."
                ),
                input_schema=definition["input_schema"],
                output_schema=definition["output_schema"],
                result_paths=definition["result_paths"],
            )
        elif transport == "rest" and name == "get_document_images":
            definition = ToolDefinition(
                name=definition["name"],
                description=(
                    f"{definition['description']} In this REST API, each "
                    "available image includes an authenticated preview_url "
                    "under /api/v1/document-images/ returning a bounded JPEG, "
                    "PNG, or WebP preview (at most 512 KiB) when fetched with "
                    "your Bearer API key."
                ),
                input_schema=definition["input_schema"],
                output_schema=definition["output_schema"],
                result_paths=definition["result_paths"],
            )
        catalog.append(definition)
    return catalog


def execute_registered_tool(name: str, args: object, user: User, *, external: bool = False) -> ToolResponse:
    """Execute one registered read tool without constructing provider parts."""
    if name not in HANDLERS:
        return {"error": f"Unknown function: {name}"}, []
    if not isinstance(args, dict):
        return {"error": "Tool arguments must be a JSON object."}, []

    # The bulk handler bounds its array before resolving hashes in the cache.
    normalized_args = args if name == "get_entities" else normalize_hash_references(args)
    if external and name == "get_guidelines":
        result = get_guidelines.execute_external_get_guidelines(normalized_args, user)
    elif external and name == "get_file":
        result = get_file.execute_get_file(normalized_args, user, external=True)
    elif external and name == "get_document_images":
        result = get_document_images.execute_get_document_images(
            normalized_args, user, external=True
        )
    elif name == "search_entities":
        search_handler = cast(_SearchHandler, HANDLERS[name])
        result = search_handler(normalized_args, user, candidate_search=True)
    else:
        result = HANDLERS[name](normalized_args, user)
    if isinstance(result, tuple):
        result, file_parts = result
    else:
        file_parts = []
    return result, list(file_parts or [])


def _trace_value(value, depth=0):
    """Return a compact, JSON-safe value for AI tool diagnostics."""
    return compact_value(
        value,
        depth=depth,
        max_depth=TRACE_DEPTH_LIMIT,
        max_string=TRACE_STRING_LIMIT,
        max_items=TRACE_LIST_LIMIT,
        mark_truncated_dict=False,
        include_sets=False,
    )


def _result_summary(result):
    """Summarize a tool result without copying full workspace data into logs."""
    if isinstance(result, dict):
        summary = {"type": "dict", "keys": list(result.keys())[:TRACE_LIST_LIMIT]}
        if "error" in result:
            summary["error"] = _trace_value(result["error"])
        return summary

    if isinstance(result, list):
        summary = {"type": "list", "count": len(result)}
        kinds = [
            kind
            for item in result
            if isinstance(item, dict) and (kind := item.get("kind"))
        ]
        if kinds:
            summary["kinds"] = sorted(set(kinds))[:TRACE_LIST_LIMIT]
        return summary

    if isinstance(result, str):
        return {"type": "str", "chars": len(result)}

    return {"type": type(result).__name__}


def summarize_function_calls(function_calls: Iterable[types.FunctionCall]) -> list[dict[str, object]]:
    """Compact function-call summary for exception context."""
    return [
        {"name": fc.name, "args": _trace_value(dict(fc.args))}
        for fc in cast(Iterable[_CompletedCall], function_calls)
    ]


def _mark_file_parts_omitted(
    result, *, tool_name: str | None = None, kept_count: int = 0
):
    if not isinstance(result, dict):
        return result

    if tool_name == "stage_image_from_url":
        marked = dict(result)
        marked["preview_attached"] = False
        marked["preview_omitted_reason"] = (
            "Visual preview was omitted because this tool turn reached the "
            "per-turn image attachment limit."
        )
        return marked

    if tool_name == "get_document_images":
        marked = dict(result)
        raw_images = result.get("images")
        if not isinstance(raw_images, list):
            return marked
        updated_images: list[object] = []
        omitted_tokens: list[str] = list(result.get("omitted_images") or [])
        attached_seen = 0
        for item in raw_images:
            if isinstance(item, dict) and item.get("attached") is True:
                attached_seen += 1
                if attached_seen > kept_count:
                    updated_item = dict(item)
                    updated_item["attached"] = False
                    updated_item["reason"] = get_document_images.OMITTED_PREVIEW_REASON
                    ref = updated_item.get("ref")
                    if isinstance(ref, str) and ref and ref not in omitted_tokens:
                        omitted_tokens.append(ref)
                    updated_images.append(updated_item)
                    continue
            updated_images.append(item)
        marked["images"] = updated_images
        marked["returned_count"] = kept_count
        marked["truncated"] = True
        if omitted_tokens:
            marked["omitted_images"] = omitted_tokens
        return marked

    original_file = result.get("original_file")
    if not isinstance(original_file, dict):
        original_file = {}
    marked = dict(result)
    marked["original_file"] = {
        **original_file,
        "supported": original_file.get("supported", True),
        "attached": False,
        "reason": FILE_PART_LIMIT_REASON,
    }
    return marked


def _media_part_display_name(media: ToolMediaPart) -> str | None:
    ref = media.get("report_file_ref")
    if isinstance(ref, str) and ref:
        return f"Fetched image preview for {ref}"
    label = media.get("file_label")
    if isinstance(label, str) and label:
        return label
    return None


def _build_function_response_parts(
    media_parts: Sequence[ToolMediaPart],
) -> list[types.FunctionResponsePart]:
    built: list[types.FunctionResponsePart] = []
    for media in media_parts:
        display_name = _media_part_display_name(media)
        raw_bytes = media.get("bytes")
        if isinstance(raw_bytes, bytes):
            built.append(
                types.FunctionResponsePart.from_bytes(
                    data=raw_bytes,
                    mime_type=media["mime_type"],
                    display_name=display_name,
                )
            )
            continue
        uri = media.get("uri")
        if isinstance(uri, str):
            built.append(
                types.FunctionResponsePart.from_uri(
                    file_uri=uri,
                    mime_type=media["mime_type"],
                    display_name=display_name,
                )
            )
    return built


def execute_function_calls(
    function_calls: Iterable[types.FunctionCall],
    user: User,
    cache: dict[tuple[str, str], ToolResponse] | None = None,
    debug: bool = False,
    trace: list[dict[str, object]] | None = None,
    max_file_parts: int | None = None,
    max_image_previews: int | None = None,
    execution_control: DeferredExecutionControl | None = None,
    report_payloads: ReportToolPayloads | None = None,
    staged_url_images: StagedUrlImages | None = None,
) -> tuple[list[types.Part], list[ToolMediaPart]]:
    """Execute a list of function calls and return response parts.

    Handlers may return a tuple of (result, file_parts) when they need
    to attach files for the model to analyze directly. file_parts are
    dicts with either "uri" or "bytes" alongside "mime_type", and are
    nested inside each call's multimodal FunctionResponse.parts.
    """
    if cache is None:
        cache = {}
    responses = []
    file_parts: list[ToolMediaPart] = []
    file_budget_used = 0
    image_preview_budget_used = 0
    calls = cast("list[_CompletedCall]", list(function_calls))
    raw_args = [dict(fc.args) for fc in calls]
    normalized_args = normalize_hash_references(raw_args)
    if debug:
        ai_debug(
            "tool.calls.normalized",
            calls=[
                {
                    "name": fc.name,
                    "raw_args": _trace_value(raw),
                    "args": _trace_value(normalized),
                    "normalized": raw != normalized,
                }
                for fc, raw, normalized in zip(
                    calls,
                    raw_args,
                    normalized_args,
                    strict=True,
                )
            ],
        )

    for fc, raw_args_item, args in zip(calls, raw_args, normalized_args, strict=True):
        if execution_control is not None:
            execution_control.before_tool(fc.name)
        is_planner_staging = fc.name == "stage_image_from_url"
        cache_key = (fc.name, json.dumps(args, sort_keys=True))
        cached_hit = not is_planner_staging and cache_key in cache
        trace_record: dict[str, object] = {
            "name": fc.name,
            "args": _trace_value(args),
            "cached": cached_hit,
        }

        parts: list[ToolMediaPart]
        if cached_hit:
            result, cached_parts = cache[cache_key]
            parts = list(cached_parts)
            if debug:
                debug_log(f"[ai:tool] {fc.name} -> cached")
        elif is_planner_staging:
            if debug:
                debug_log(f"[ai:tool] {fc.name}({args})")
            if staged_url_images is None:
                result = {"error": "URL image staging is not enabled for this request."}
                parts = []
            else:
                result, preview_parts = staged_url_images.stage(args)
                parts = list(preview_parts)
        else:
            if debug:
                if raw_args_item != args:
                    debug_log(
                        f"[ai:tool] {fc.name}({raw_args_item}) "
                        f"-> normalized {args}"
                    )
                else:
                    debug_log(f"[ai:tool] {fc.name}({args})")
            from lagniappe.core.tools.auth.context import acting_as_user

            with acting_as_user(user):
                result, uri_parts = execute_registered_tool(fc.name, args, user)
            parts = list(uri_parts)
            cache[cache_key] = (result, uri_parts)

        if execution_control is not None:
            execution_control.after_tool(fc.name)

        allowed_parts = parts
        omitted_parts = 0
        if fc.name == "get_document_images":
            effective_limit = (
                max_image_previews if max_image_previews is not None else max_file_parts
            )
            if effective_limit is not None:
                remaining = max(effective_limit - image_preview_budget_used, 0)
                allowed_parts = parts[:remaining]
                omitted_parts = len(parts) - len(allowed_parts)
                if omitted_parts:
                    result = _mark_file_parts_omitted(
                        result,
                        tool_name=fc.name,
                        kept_count=len(allowed_parts),
                    )
            image_preview_budget_used += len(allowed_parts)
        elif max_file_parts is not None:
            remaining = max(max_file_parts - file_budget_used, 0)
            allowed_parts = parts[:remaining]
            omitted_parts = len(parts) - len(allowed_parts)
            if omitted_parts:
                result = _mark_file_parts_omitted(
                    result,
                    tool_name=fc.name,
                    kept_count=len(allowed_parts),
                )
            file_budget_used += len(allowed_parts)
        else:
            file_budget_used += len(allowed_parts)

        trace_record["result"] = _result_summary(result)
        if report_payloads is not None:
            result = report_payloads.encode(fc.name, result, edit=args.get("view") == "edit")
        elif not isinstance(result, str):
            result = json.dumps(result, default=str)
        trace_record["result_chars"] = len(result)
        trace_record["file_parts"] = len(allowed_parts)
        if omitted_parts:
            trace_record["omitted_file_parts"] = omitted_parts

        file_parts.extend(allowed_parts)

        if debug:
            debug_log(f"[ai:tool] {fc.name} -> {len(result)} chars")

        if trace is not None:
            trace.append(trace_record)

        call_id = getattr(fc, "id", None)
        response_parts = _build_function_response_parts(allowed_parts) or None
        responses.append(
            types.Part.from_function_response(
                name=fc.name,
                id=call_id if isinstance(call_id, str) and call_id else None,
                response={"result": result},
                parts=response_parts,
            )
        )

    return responses, file_parts
