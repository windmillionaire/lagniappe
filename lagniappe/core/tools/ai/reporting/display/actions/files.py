"""File-oriented proposal display adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.tools.ai.reporting.contracts.actions import ActionData, ReportAction
    from lagniappe.core.tools.ai.reporting.display.details import ProposalDetailCollector


from ..contracts import ProposalActionDisplay, ProposalActionGrouping


def move_file_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("File", data, "file")
    details.reference("From Page", data, "from_page", "source_page", "page_from")
    details.reference("From Task", data, "from_task", "source_task", "task_from")
    details.reference(
        "To Page",
        data,
        "to_page",
        "target_page",
        "destination_page",
        "page",
    )
    details.reference(
        "To Task",
        data,
        "to_task",
        "target_task",
        "destination_task",
        "task",
    )


def attachment_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Target", data, "entity")
    details.reference("File", data, "file")


def summary_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("File", data, "file")
    details.add("Summary", data.get("summary"))


def artifact_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Page", data, "page")


def update_artifact_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("File", data, "file")
    if data.get("name"):
        details.add("New Name", data.get("name"))
    review = (action or {}).get("_artifact_update")
    if isinstance(review, dict):
        if review.get("mode") == "edits":
            count = review.get("edit_count") or 0
            details.add(
                "Update",
                f"Targeted HTML edits ({count} {'edit' if count == 1 else 'edits'})",
            )
        else:
            details.add("Update", "Replace HTML in place")
        if review.get("is_public"):
            details.add(
                "Visibility",
                "Published public artifact (preserves existing public URL)",
            )
    elif data.get("edits"):
        edits = data.get("edits")
        count = len(edits) if isinstance(edits, list) else 0
        details.add(
            "Update",
            f"Targeted HTML edits ({count} {'edit' if count == 1 else 'edits'})",
        )
    else:
        details.add("Update", "Replace HTML in place")


def set_page_image_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Page", data, "page")
    details.reference("File", data, "file")
    review = (action or {}).get("_page_image")
    if isinstance(review, dict) and review.get("replaces_existing"):
        details.add("Action", "Replaces existing page image")
    details.image_preview("Preview", data, "file")


def remove_page_image_details(
    details: ProposalDetailCollector,
    data: ActionData,
    action: ReportAction | None = None,
) -> None:
    details.reference("Page", data, "page")


def file_action_displays() -> tuple[ProposalActionDisplay, ...]:
    return (
        ProposalActionDisplay(
            "move_file",
            "Move File",
            move_file_details,
            grouping=ProposalActionGrouping.FILE_MOVE,
            prefer_file_label=True,
        ),
        ProposalActionDisplay(
            "attach_file",
            "Attached File",
            attachment_details,
            grouping=ProposalActionGrouping.ATTACHMENT,
        ),
        ProposalActionDisplay("create_artifact", "Create Interactive Artifact", artifact_details),
        ProposalActionDisplay(
            "update_artifact",
            "Update Interactive Artifact",
            update_artifact_details,
            prefer_file_label=True,
        ),
        ProposalActionDisplay("set_page_image", "Set Page Image", set_page_image_details),
        ProposalActionDisplay("remove_page_image", "Remove Page Image", remove_page_image_details),
        ProposalActionDisplay(
            "summarize_file",
            "Summary",
            summary_details,
            grouping=ProposalActionGrouping.FILE_SUMMARY,
        ),
    )


FILE_ACTION_DISPLAYS = file_action_displays()
