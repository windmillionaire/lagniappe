"""AI-powered Markdown content generation from user requests."""

from typing import TYPE_CHECKING, Literal, TypedDict, cast

if TYPE_CHECKING:
    from ...entities.entity import Entity
    from ...entities.form import Form
    from ...entities.user import User

from ... import exceptions
from .core import ai_model
from .guidelines import (
    CONTEXT_USAGE_GUIDELINES,
    SELECTED_TEXT_HANDLING,
)
from .prompt import Prompt


class DocumentGenerationContext(TypedDict, total=False):
    user: User
    page_info: dict[str, object]
    project_info: dict[str, object]
    form_info: dict[str, object]
    selected_text: str
    existing_document: object


GENERIC_MESSAGE = "Generation failed. Please try again. "

APPEND_MODE_INSTRUCTIONS = """
### Output Mode: Append
- Generate ONLY the new Markdown content to append to the end of the document.
- Do not repeat or rewrite the existing document content unless explicitly asked.
"""

REPLACE_MODE_INSTRUCTIONS = """
### Output Mode: Edit Document In Place
- Return the complete updated document in Markdown.
- Apply the user's requested edits while preserving existing sections, details, and structure that were not asked to be changed.
- If the document is currently empty, write the complete requested content.
"""

REPLACE_SELECTION_INSTRUCTIONS = """
### Output Mode: Edit Selected Passage In Place
- The user highlighted a specific passage (`selected_text`) inside the existing document.
- Return the complete updated document in Markdown with the requested change applied to that highlighted passage while keeping the rest of the document intact.
"""


def generate_ai_text(prompt: Prompt) -> str:
    """Generate Markdown text content from a Prompt."""
    try:
        result = ai_model.generate_content(prompt)
        if not isinstance(result, str):
            raise exceptions.AIException("Expected Markdown text from the document prompt.")
        return result
    except exceptions.AIException as e:
        exceptions.capture(e)
        raise exceptions.AIException(f"{GENERIC_MESSAGE} {str(e)}") from e
    except Exception as e:
        exceptions.capture(e)
        raise exceptions.AIException(f"{GENERIC_MESSAGE} {str(e)}") from e


def document_generation_context(
    entity: Entity,
    user: User,
    field: str | None = None,
    *,
    existing_content: str | None = None,
) -> DocumentGenerationContext:
    """Build text-generation context for collaborative and form documents."""
    context_data: DocumentGenerationContext = {"user": user}
    kind = getattr(entity, "entity_kind", None)

    if kind == "form":
        if not field:
            raise exceptions.ValidationError("field is required")
        form = cast("Form", entity)
        fields_summary = [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "type": item.get("type"),
            }
            for item in (getattr(form, "schema", None) or [])
            if isinstance(item, dict) and item.get("type") != "html"
        ]
        form_info: dict[str, object] = {}
        if getattr(form, "name", None):
            form_info["name"] = form.name
        if getattr(form, "description", None):
            form_info["description"] = form.description
        if getattr(form, "form_type", None):
            form_info["form_type"] = form.form_type
        if fields_summary:
            form_info["fields"] = fields_summary
        if form_info:
            context_data["form_info"] = form_info
        if existing_content is not None:
            context_data["existing_document"] = existing_content
        else:
            try:
                context_data["existing_document"] = getattr(
                    form.fields[field], "ai_value", None
                )
            except KeyError as e:
                raise exceptions.ValidationError("field is not available") from e
    elif kind == "page":
        context_data["page_info"] = entity.to_ai(user=user)
        if existing_content:
            context_data["existing_document"] = existing_content
    elif kind == "project":
        context_data["project_info"] = entity.to_ai(user=user)
        if existing_content:
            context_data["existing_document"] = existing_content
    else:
        raise exceptions.ValidationError(
            "text generation is not available for this document"
        )

    return context_data


def text_generation_prompt(
    user_prompt: str,
    context_data: DocumentGenerationContext,
    *,
    mode: Literal["append", "replace"] = "append",
) -> Prompt:
    """Build the AI prompt for text generation from page context.

    Args:
        user_prompt: User instruction describing what to generate or edit.
        context_data: Dict with page_info, project_info, form_info,
            existing_document, selected_text, and user.
        mode: Either ``"append"`` (new section only) or ``"replace"``
            (complete updated document).
    """
    intro = "You are a content generation AI. Generate clear, well-formatted Markdown based on the user's request."

    user = context_data.get("user")
    prompt = Prompt(intro, user=user, type="document text")
    prompt.set_thinking_level("MEDIUM")
    prompt.enable_search()
    prompt.add_instructions(CONTEXT_USAGE_GUIDELINES)

    prompt.add_context("user_request", user_prompt)

    tools = ["search_entities", "get_help"]

    if context_data.get("page_info"):
        prompt.add_context("page_info", context_data.get("page_info"))
        tools.extend(
            [
                "get_page_file_list",
                "get_page_tasks",
                "get_file",
                "get_document_images",
            ]
        )
    elif context_data.get("project_info"):
        prompt.add_context("project_info", context_data.get("project_info"))
        tools.extend(
            [
                "get_entities",
                "get_filter_schema",
                "query_workspace_filter",
                "list_saved_filters",
                "run_saved_filter",
                "list_workspace_resources",
                "get_file",
                "get_document_images",
            ]
        )
    elif context_data.get("form_info"):
        prompt.add_context("form_info", context_data.get("form_info"))

    if context_data.get("existing_document"):
        prompt.add_context("existing_document", context_data.get("existing_document"))

    if user:
        prompt.enable_tools(*tools)
        if "get_document_images" in tools:
            prompt.set_max_tool_image_previews_per_turn(6)

    if context_data.get("selected_text"):
        prompt.add_context("selected_text", context_data.get("selected_text"))
        if mode == "replace":
            prompt.add_instructions(REPLACE_SELECTION_INSTRUCTIONS)
        else:
            prompt.add_instructions(SELECTED_TEXT_HANDLING)
    elif mode == "replace":
        prompt.add_instructions(REPLACE_MODE_INSTRUCTIONS)
    else:
        prompt.add_instructions(APPEND_MODE_INSTRUCTIONS)

    prompt.set_output_format("MARKDOWN")

    return prompt
