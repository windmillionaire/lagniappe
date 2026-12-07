"""Shared detail collector used by proposal action display adapters."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from lagniappe.core.tools.ai.reporting.contracts.actions import ActionData


REFERENCE_DETAIL_LABELS = frozenset(
    {
        "Category",
        "Entity",
        "Target",
        "File",
        "Form",
        "From Page",
        "From Task",
        "Model Task",
        "Page",
        "Project",
        "Task",
        "To Page",
        "To Task",
    }
)

DETAIL_KINDS = {
    "Category": "category",
    "File": "file",
    "Form": "form",
    "Form Type": "form",
    "From Page": "page",
    "From Task": "task",
    "Model Task": "model",
    "Page": "page",
    "Project": "project",
    "Task": "task",
    "To Page": "page",
    "To Task": "task",
}


class ProposalDetailCollector:
    """Resolve and collect display details without knowing action types."""

    def __init__(
        self,
        action_labels: Mapping[str, str],
        file_labels: Mapping[object, str],
        entity_label: Callable[[object], str | None],
        *,
        file_preview_url: Callable[[object], str | None] | None = None,
    ) -> None:
        self.action_labels = action_labels
        self.file_labels = file_labels
        self.entity_label = entity_label
        self.file_preview_url = file_preview_url
        self.values = []

    def add(
        self,
        label: str,
        value: object,
        *,
        preview: str | None = None,
        alt: str | None = None,
    ) -> None:
        if value:
            self.values.append(
                {
                    "label": label,
                    "value": value,
                    "kind": DETAIL_KINDS.get(label, "default"),
                }
            )
            if preview:
                self.values[-1]["preview"] = preview
            if alt:
                self.values[-1]["alt"] = alt

    def image_preview(self, label: str, data: ActionData, *roots: str) -> None:
        if self.file_preview_url is None:
            return
        raw_ref = None
        for root in roots:
            for key in (root, f"{root}_id", f"{root}_ref"):
                value = data.get(key)
                if value:
                    raw_ref = value
                    break
            if raw_ref:
                break
        if not raw_ref:
            return
        url = self.file_preview_url(raw_ref)
        if isinstance(url, str) and url.startswith("/assets/"):
            resolved = self.resolve(self.first_value(data, *roots), "File")
            alt = str(resolved) if resolved else "Proposed page image"
            self.add(label, url, preview="image", alt=alt)

    def reference(self, label: str, data: ActionData, *roots: str) -> None:
        self.add_reference(label, self.first_value(data, *roots))

    def add_reference(self, label: str, value: object) -> None:
        resolved = self.resolve(value, label)
        if resolved:
            self.add(label, resolved)

    def resolve(self, value: object, label: str | None = None) -> object:
        if isinstance(value, dict):
            if "_proposal_display_value" in value:
                return value["_proposal_display_value"]
            if value.get("name"):
                return value["name"]
            value = (
                value.get("action")
                or value.get("file")
                or value.get("id")
                or value.get("key")
            )
        if not value:
            return None
        if isinstance(value, str) and value.startswith("$"):
            value = value[1:]
        elif isinstance(value, str) and value.startswith("action:") or isinstance(value, str) and value.startswith("file:"):
            value = value.split(":", 1)[1]
        resolved = (self.action_labels.get(value) if isinstance(value, str) else None) or self.file_labels.get(value)
        if resolved:
            return resolved
        if label in REFERENCE_DETAIL_LABELS:
            return self.entity_label(value) or value
        return None

    def submission(self, data: ActionData, form_present: bool = False) -> None:
        if "submission" not in data and not form_present:
            return
        if data.get("submission_empty_reason"):
            self.add("Submission", data["submission_empty_reason"])
            return
        submission = data.get("submission")
        created = (
            bool(submission) if isinstance(submission, dict) else submission is not None
        )
        self.add("Submission", "created" if created else "missing")

    @staticmethod
    def first_value(data: ActionData, *roots: str) -> object:
        for root in roots:
            display_keys = [f"{root}_name", f"{root}_display", f"{root}_label"]
            if root == "file":
                display_keys.insert(0, "display_name")
            for key in display_keys:
                value = data.get(key)
                if value:
                    return {"_proposal_display_value": value}
            for key in (root, f"{root}_id", f"{root}_ref", f"{root}_action"):
                value = data.get(key)
                if value:
                    return value
        return None

    @staticmethod
    def file_values(data: ActionData) -> list[object]:
        values = [data[key] for key in ("file", "file_id", "file_ref") if data.get(key)]
        file_values = data.get("files") or data.get("file_refs") or []
        if isinstance(file_values, (str, dict)):
            file_values = [file_values]
        if isinstance(file_values, list):
            values.extend(file_values)
        return values
