"""Entity-oriented proposal display adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.tools.ai.reporting.contracts.actions import ActionData, ReportAction
    from lagniappe.core.tools.ai.reporting.display.details import ProposalDetailCollector


from ...contracts.actions import DELETE_TARGETS
from ..contracts import (
    InheritedProposalDetail,
    ProposalActionDisplay,
    ProposalActionGrouping,
)


def category_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Form", data, "form")


def page_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Category", data, "category", "model")
    details.reference("Form", data, "form")
    details.submission(data, form_present=bool(details.first_value(data, "form")))
    if data.get("document_markdown") or data.get("document"):
        details.add(
            "Document", data.get("document_markdown") or data.get("document"),
            preview="document",
        )
        details.document_image_previews(data)


def project_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    if data.get("document_markdown") or data.get("document"):
        details.add(
            "Document", data.get("document_markdown") or data.get("document"),
            preview="document",
        )
        details.document_image_previews(data)


def document_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    action_type = (action or {}).get("type")
    if action_type in {"append_project_document", "replace_project_document"}:
        details.reference("Project", data, "project")
    else:
        details.reference("Page", data, "page")
    replacing = action_type in {"replace_page_document", "replace_project_document"}
    details.add(
        "Replacement" if replacing else "Append", data.get("document_markdown") or data.get("document"),
        preview="document",
    )
    details.document_image_previews(data)
    details.add("Recovery" if replacing else "Attribution", "The previous document will be pinned; this replaces its content as a collaborative edit." if replacing else "Server-recorded time and source; existing text is preserved.")


def update_note_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Note", data, "note")
    if "visibility" in data and data.get("visibility") is not None:
        visibility = str(data.get("visibility") or "private")
        details.add("Visibility", "Everyone" if visibility == "everyone" else "Private")
    if "body" in data and data.get("body") is not None:
        details.add("Body", str(data.get("body") or ""))


def delete_note_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Note", data, "note")
    details.add("Effect", "Permanently deletes this note.")


def note_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    if data.get("page") or data.get("page_action"):
        details.reference("Page", data, "page")
    else:
        details.add("Location", "Home")
    visibility = str(data.get("visibility") or "private")
    details.add("Visibility", "Everyone" if visibility == "everyone" else "Private")
    body = str(data.get("body") or "").strip()
    details.add("Note", body or data.get("body"))
    if action is not None and not action.get("display_label"):
        first_line = body.splitlines()[0].strip() if body else ""
        if first_line:
            action["display_label"] = (
                f"{first_line[:57]}..." if len(first_line) > 60 else first_line
            )
        else:
            action["display_label"] = (
                "Page note" if (data.get("page") or data.get("page_action")) else "Home note"
            )


def delete_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Entity", data, "entity")
    details.add("Effect", "Permanently deletes this record and its dependent data.")


ENTITY_ACTION_DISPLAYS = (
    ProposalActionDisplay("append_page_document", "Append Page Document", document_details),
    ProposalActionDisplay("replace_page_document", "Replace Page Document", document_details),
    ProposalActionDisplay("append_project_document", "Append Project Document", document_details),
    ProposalActionDisplay("replace_project_document", "Replace Project Document", document_details),
    ProposalActionDisplay("create_category", "Category", category_details),
    ProposalActionDisplay("create_project", "Project", project_details),
    ProposalActionDisplay("create_note", "Note", note_details),
    ProposalActionDisplay("update_note", "Update Note", update_note_details),
    ProposalActionDisplay("delete_note", "Delete Note", delete_note_details),
    ProposalActionDisplay(
        "create_page",
        "Page",
        page_details,
        grouping=ProposalActionGrouping.PAGE,
        inherited_details=(
            InheritedProposalDetail(("category", "model"), "Form", ("form",)),
        ),
    ),
    *(
        ProposalActionDisplay(name, name.replace("_", " ").title(), delete_details)
        for name in DELETE_TARGETS
    ),
    ProposalActionDisplay("suggest_page_deletion", "Suggest Page Deletion", hidden=True),
)
