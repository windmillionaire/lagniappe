"""Behavior-preserving validation for stored AI report proposals."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from lagniappe.core.entities import types as models
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportProposal
    from lagniappe.core.tools.cache.details import CachedDetail


import json
import re

from config.form_schema import SchemaValidationError
from lagniappe.core import exceptions
from lagniappe.core.properties.schema import SchemaFields
from lagniappe.core.tools import dates
from lagniappe.core.tools.forms.drafts import validate_draft_schema
from lagniappe.core.tools.files.artifacts import (
    artifact_content,
    artifact_html_bytes,
    artifact_name,
    validate_artifact_edits,
)
from lagniappe.core.tools.files.constants import MAX_ARTIFACT_PROPOSAL_BYTES

from ...debug import ai_debug
from ...form_content import static_form_markdown
from ...page_document import DOC_IMAGE_PREFIX
from ...references import normalize_hash_references, render_ai_markdown
from ..contracts.actions import (
    ALLOWED_ACTIONS,
    DELETE_TARGETS,
    DOCUMENT_ACTION_TYPES,
    UPDATE_TARGETS,
)
from ..schedules import validate_task_schedule
from .references import (
    _data_action_reference,
    _data_action_references,
    _first_data_reference,
    _has_form_reference_or_label,
    _proposal_file_refs,
    _proposal_string,
    _strip_action_reference,
)


def normalize_report_markdown[T](proposal: T, *, preserve_markdown: bool = False) -> T:
    """Render new model-facing Markdown fields into legacy executable HTML."""
    if not isinstance(proposal, dict):
        return proposal
    actions = proposal.get("actions")
    if not isinstance(actions, list):
        return proposal
    for action in actions:
        if not isinstance(action, dict) or action.get("type") not in DOCUMENT_ACTION_TYPES:
            continue
        data = action.get("data")
        if not isinstance(data, dict) or "document_markdown" not in data:
            continue
        source = data.get("document_markdown")
        if not isinstance(source, str):
            raise exceptions.AIException(
                "Page document_markdown must be a string."
            )
        data["document"] = render_ai_markdown(source)
        if not preserve_markdown:
            data.pop("document_markdown", None)
    return proposal


def validate_proposal(
    proposal: object,
    allowed_actions: Iterable[str] | None = None,
    allow_pending_submissions: bool = False,
    required_file_refs: Iterable[str] | None = None,
    page_image_file_refs: Iterable[str] | None = None,
    document_image_file_refs: Iterable[str] | None = None,
    require_file_summaries: bool = False,
    validate_reference_kinds: bool = False,
    user: models.User | None = None,
    report: models.AIReport | None = None,
    preserve_document_markdown: bool = False,
    resolved_reference_details: dict[str, CachedDetail] | None = None,
    prepare_schema_changes: bool = False,
    require_response: bool = False,
    staged_image_media_types: Mapping[str, str] | None = None,
) -> ReportProposal:
    """Validate the JSON proposal returned by native or external report planning."""
    allowed = ALLOWED_ACTIONS if allowed_actions is None else frozenset(allowed_actions)
    raw_proposal = proposal
    submitted_required_file_refs = list(required_file_refs or ())
    submitted_page_image_file_refs = list(page_image_file_refs or ())
    submitted_document_image_file_refs = list(document_image_file_refs or ())
    if resolved_reference_details is None:
        resolved_reference_details = {}
    normalized = normalize_hash_references(
        {
            "proposal": proposal,
            "required_file_refs": submitted_required_file_refs,
            "page_image_file_refs": submitted_page_image_file_refs,
            "document_image_file_refs": submitted_document_image_file_refs,
        },
        resolved_details=resolved_reference_details,
    )
    proposal = normalized["proposal"]
    normal_refs = normalized["required_file_refs"]
    normal_page_image_refs = normalized["page_image_file_refs"]
    normal_document_image_refs = normalized["document_image_file_refs"]
    assert isinstance(normal_refs, list)
    assert isinstance(normal_page_image_refs, list)
    assert isinstance(normal_document_image_refs, list)
    if not isinstance(proposal, dict):
        raise exceptions.AIException("Report proposal must be a JSON object.")
    if require_response:
        summary = proposal.get("summary")
        confidence = proposal.get("confidence")
        if not isinstance(summary, str) or not summary.strip():
            raise exceptions.AIException("Report summary must be a non-empty string.")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            raise exceptions.AIException("Report confidence must be a number from 0 to 1.")
    if "nothing_to_report" in proposal and not isinstance(
        proposal["nothing_to_report"], bool
    ):
        raise exceptions.AIException("nothing_to_report must be a boolean.")
    if "answer_markdown" in proposal:
        if not isinstance(proposal["answer_markdown"], str):
            raise exceptions.AIException("answer_markdown must be a string.")
        proposal["answer_html"] = render_ai_markdown(proposal["answer_markdown"])
        if not preserve_document_markdown:
            proposal.pop("answer_markdown")
    proposal = normalize_report_markdown(
        proposal,
        preserve_markdown=preserve_document_markdown,
    )
    if isinstance(proposal.get("actions"), list):
        from lagniappe.core.tools.database import get as database_get

        for action in proposal["actions"]:
            if (
                not isinstance(action, dict)
                or action.get("type") not in {"update_note", "delete_note"}
                or not isinstance(action.get("data"), dict)
            ):
                continue
            raw_ref = action["data"].get("note")
            if isinstance(raw_ref, str) and (
                match := re.fullmatch(r"hash:([0-9a-z]{12})", raw_ref.strip())
            ):
                found = database_get.note_by_hash(match.group(1))
                if found is not None and getattr(found, "key", None) is not None:
                    encoded = database_get.urlsafe_key(found.key)
                    if encoded:
                        action["data"]["note"] = encoded
                        resolved_reference_details.setdefault(
                            match.group(1),
                            {"id": encoded, "kind": "note"},
                        )

    issues = proposal.get("issues")
    if issues is None:
        proposal["issues"] = []
    elif not isinstance(issues, list) or any(
        not isinstance(issue, str) for issue in issues
    ):
        raise exceptions.AIException(
            "Report proposal issues must be a list of strings."
        )

    actions = proposal.get("actions")
    if not isinstance(actions, list):
        raise exceptions.AIException("Report proposal must include actions.")

    seen_ids = set()
    seen_actions = {}
    page_image_targets: set[tuple[str, str]] = set()
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise exceptions.AIException("Each report action must be an object.")

        action_type = action.get("type")
        if action_type not in ALLOWED_ACTIONS:
            raise exceptions.AIException(f"Unknown report action: {action_type}")
        if action_type not in allowed:
            raise exceptions.AIException(
                f"Report action not allowed for this user: {action_type}"
            )

        action_id = action.get("id")
        if action_id:
            if not isinstance(action_id, str):
                raise exceptions.AIException("Report action ids must be strings.")
            if action_id in seen_ids:
                raise exceptions.AIException(
                    f"Duplicate report action id: {action_id}"
                )

        action_label = f"{action_id or index + 1} ({action_type})"
        _validate_action_data_shape(
            action,
            action_label,
            allow_pending_submissions=allow_pending_submissions,
            require_file_summary_terms=require_file_summaries,
            user=user,
        )
        _validate_completed_task_target_action(
            action,
            action_label,
            seen_actions,
        )
        if action_type in {"create_artifact", "set_page_image"}:
            target_action = _data_action_reference(action.get("data") or {}, "page")
            if target_action and (seen_actions.get(target_action) or {}).get("type") != "create_page":
                raise exceptions.AIException(f"Action {action_label} requires an earlier create_page action.")
        if action_type in {"set_page_image", "remove_page_image"} and action.get("skip") is not True:
            action_data = action.get("data") or {}
            target_action = _data_action_reference(action_data, "page")
            target_key = (
                ("action", target_action)
                if target_action
                else ("page", str(action_data.get("page") or "").strip())
            )
            if target_key[1]:
                if target_key in page_image_targets:
                    raise exceptions.AIException(
                        f"Action {action_label} duplicates a Page Image change for the same Page. "
                        "Use at most one set_page_image or remove_page_image action per Page."
                    )
                page_image_targets.add(target_key)
        if validate_reference_kinds:
            raw_actions = (
                raw_proposal.get("actions") if isinstance(raw_proposal, dict) else None
            )
            raw_action = (
                raw_actions[index]
                if isinstance(raw_actions, list) and index < len(raw_actions)
                else action
            )
            _validate_existing_reference_kinds(
                raw_action,
                action_label,
                resolved_reference_details,
            )
        _clean_action_dependencies(action, seen_ids, action_label)

        for dependency in _data_action_references(
            action.get("data") or {},
            action_type=action_type,
        ):
            if dependency not in seen_ids:
                raise exceptions.AIException(
                    f"Action {action_label} depends on unknown or later "
                    f"action {dependency}."
                )

        if action_id:
            seen_ids.add(action_id)
            seen_actions[action_id] = action

    if (
        normal_refs
        or normal_page_image_refs
        or normal_document_image_refs
        or require_file_summaries
    ):
        attached_file_refs = _action_file_refs(actions, "attach_file", "entity")
        if normal_refs:
            _check_file_refs(
                normal_refs,
                submitted_required_file_refs,
                attached_file_refs,
                require_present=True,
                message=(
                    "The proposal must attach every upload classified as organize to a page "
                    "or task. Missing report_file_ref values: "
                ),
            )

        if normal_page_image_refs:
            page_image_action_file_refs = _action_file_refs(
                actions, "set_page_image", "page"
            )
            _check_file_refs(
                normal_page_image_refs,
                submitted_page_image_file_refs,
                page_image_action_file_refs,
                require_present=True,
                message=(
                    "The proposal must use every upload classified as page_image in a "
                    "set_page_image action. Missing report_file_ref values: "
                ),
            )
            _check_file_refs(
                normal_page_image_refs,
                submitted_page_image_file_refs,
                attached_file_refs,
                require_present=False,
                message=(
                    "Uploads classified as page_image cannot be targeted by attach_file; "
                    "classify them as organize instead. Conflicting report_file_ref values: "
                ),
            )

        if normal_document_image_refs:
            from ..document_images import document_markdown_file_refs

            embedded_doc_image_refs = document_markdown_file_refs(proposal)
            _check_file_refs(
                normal_document_image_refs,
                submitted_document_image_file_refs,
                embedded_doc_image_refs,
                require_present=True,
                message=(
                    "The proposal must reference every upload classified as document_image "
                    "in a create_page, append_page_document, or replace_page_document "
                    "document_markdown image token. Missing report_file_ref values: "
                ),
            )
            _check_file_refs(
                normal_document_image_refs,
                submitted_document_image_file_refs,
                attached_file_refs,
                require_present=False,
                message=(
                    "Uploads classified as document_image cannot be targeted by attach_file; "
                    "classify them as organize instead. Conflicting report_file_ref values: "
                ),
            )

        if require_file_summaries:
            summary_counts = {}
            for action in actions:
                if (
                    not isinstance(action, dict)
                    or action.get("type") != "summarize_file"
                    or action.get("skip") is True
                    or not isinstance(action.get("data"), dict)
                ):
                    continue
                file_ref = action["data"].get("file")
                summary_counts[file_ref] = summary_counts.get(file_ref, 0) + 1

            required_file_ref_set = set(normal_refs)
            if any(file_ref not in required_file_ref_set for file_ref in summary_counts):
                raise exceptions.AIException(
                    "summarize_file actions must target uploads classified as organize."
                )

            missing_summary_refs = []
            duplicate_summary_refs = []
            for file_ref, submitted_file_ref in zip(
                normal_refs,
                submitted_required_file_refs,
                strict=True,
            ):
                count = summary_counts.get(file_ref, 0)
                if count == 0:
                    missing_summary_refs.append(submitted_file_ref)
                elif count > 1:
                    duplicate_summary_refs.append(submitted_file_ref)
            if missing_summary_refs:
                raise exceptions.AIException(
                    "The proposal must summarize every upload classified as organize. "
                    "Missing report_file_ref values: "
                    f"{', '.join(str(file_ref) for file_ref in missing_summary_refs)}"
                )
            if duplicate_summary_refs:
                raise exceptions.AIException(
                    "The proposal must include exactly one summary per upload "
                    "classified as organize. Duplicate report_file_ref values: "
                    f"{', '.join(str(file_ref) for file_ref in duplicate_summary_refs)}"
                )

    # The action, data, and dependency contracts have been validated above.
    checked = cast("ReportProposal", proposal)
    if prepare_schema_changes:
        from ..schema_updates import prepare_schema_updates

        try:
            prepare_schema_updates(checked, user)
        except exceptions.ValidationError as error:
            raise exceptions.AIException(f"update_form_schema: {error}") from error
        from ..artifact_updates import prepare_artifact_update_actions
        from ..document_images import prepare_document_image_actions
        from ..entity_updates import prepare_entity_updates
        from ..page_images import prepare_page_image_actions

        try:
            prepare_entity_updates(checked, user)
            prepare_page_image_actions(
                checked,
                user,
                report=report,
                staged_image_media_types=staged_image_media_types,
            )
            prepare_document_image_actions(
                checked,
                user,
                report=report,
                staged_image_media_types=staged_image_media_types,
            )
            prepare_artifact_update_actions(checked, user)
        except exceptions.ValidationError as error:
            raise exceptions.AIException(str(error)) from error

    validate_artifact_proposal_size(checked)
    return checked


def _action_file_refs(actions, action_type, target_root):
    return {
        action["data"]["file"]
        for action in actions
        if isinstance(action, dict)
        and action.get("type") == action_type
        and action.get("skip") is not True
        and isinstance(action.get("data"), dict)
        and _proposal_string(action["data"].get("file"))
        and _first_data_reference(action["data"], target_root)
    }


def _check_file_refs(
    normal_refs,
    submitted_refs,
    target_set,
    *,
    require_present,
    message,
):
    bad_refs = [
        submitted_file_ref
        for file_ref, submitted_file_ref in zip(
            normal_refs,
            submitted_refs,
            strict=True,
        )
        if (file_ref not in target_set) is require_present
    ]
    if bad_refs:
        raise exceptions.AIException(
            f"{message}{', '.join(str(file_ref) for file_ref in bad_refs)}"
        )


def validate_artifact_proposal_size(proposal: ReportProposal) -> None:
    """Leave room in the Datastore entity for the Plan and its execution ledger."""
    if not any(
        action["type"] in {"create_artifact", "update_artifact"}
        for action in proposal["actions"]
    ):
        return
    # Report processes are serialized with ASCII escapes before being saved.
    if len(json.dumps(proposal).encode("utf-8")) > MAX_ARTIFACT_PROPOSAL_BYTES:
        raise exceptions.AIException(
            f"The serialized artifact proposal exceeds {MAX_ARTIFACT_PROPOSAL_BYTES // 1024} KiB. "
            "Reduce the included data or split the work into smaller Plans."
        )


def _validate_existing_reference_kinds(action, action_label, resolved_details):
    """Reject hash references whose resolved entity kind violates the action."""
    rules = {
        "create_page": (("category", {"category"}),),
        "complete_task": (("task", {"task"}),),
        "reopen_task": (("task", {"task"}),),
        "create_task": (
            ("page", {"page"}),
            ("task", {"task"}),
            ("project", {"project"}),
            ("model", {"model"}),
            ("form", {"form"}),
            ("assigned_to", {"page"}),
        ),
        "move_task": (
            ("task", {"task", "task_history"}),
            ("to_page", {"page"}),
        ),
        "move_file": (
            ("file", {"file"}),
            ("from_page", {"page"}),
            ("from_task", {"task"}),
            ("to_page", {"page"}),
            ("to_task", {"task"}),
        ),
        "attach_file": (("entity", {"page", "task", "task_history"}),),
        "create_artifact": (("page", {"page"}),),
        "update_artifact": (("file", {"file"}),),
        "set_page_image": (("page", {"page"}), ("file", {"file"})),
        "remove_page_image": (("page", {"page"}),),
        "create_note": (("page", {"page"}),),
        "update_note": (("note", {"note"}),),
        "delete_note": (("note", {"note"}),),
        "append_page_document": (("page", {"page"}),),
        "replace_page_document": (("page", {"page"}),),
        "append_project_document": (("project", {"project"}),),
        "replace_project_document": (("project", {"project"}),),
        "summarize_file": (("file", {"file"}),),
        "suggest_page_deletion": (("page", {"page"}),),
        **{
            action_type: (("entity", {kind}),)
            for action_type, kind in UPDATE_TARGETS.items()
        },
        **{
            action_type: (("entity", {kind}),)
            for action_type, kind in DELETE_TARGETS.items()
        },
    }
    data = action.get("data") if isinstance(action, dict) else None
    if not isinstance(data, dict):
        return

    for field, expected_kinds in rules.get(action.get("type") or "", ()):
        reference = _direct_entity_data_reference(data, field)
        match = re.fullmatch(r"hash:([0-9a-z]{12})", reference or "")
        if not match:
            continue
        details = resolved_details.get(match.group(1)) or {}
        actual_kind = details.get("kind")
        if not actual_kind or actual_kind in expected_kinds:
            continue
        if actual_kind == "user" and "page" in expected_kinds:
            # User-owned Pages use the virtual search kind ``user`` while the
            # cached executable id remains the underlying Page key.
            continue
        expected = " or ".join(sorted(expected_kinds))
        name = details.get("name")
        target = f" {name!r}" if name else ""
        raise exceptions.AIException(
            f"Action {action_label} uses {actual_kind}{target} as its "
            f"{field} reference; expected {expected}."
        )

    if action.get("type") in DOCUMENT_ACTION_TYPES:
        source = data.get("document_markdown")
        if isinstance(source, str) and DOC_IMAGE_PREFIX in source:
            from ..document_images import extract_document_markdown_image_refs

            for entry in extract_document_markdown_image_refs(source):
                if entry["kind"] != "file":
                    continue
                match = re.fullmatch(r"hash:([0-9a-z]{12})", entry["target"])
                if not match:
                    continue
                details = resolved_details.get(match.group(1)) or {}
                actual_kind = details.get("kind")
                if not actual_kind or actual_kind == "file":
                    continue
                name = details.get("name")
                target = f" {name!r}" if name else ""
                raise exceptions.AIException(
                    f"Action {action_label} uses {actual_kind}{target} as its "
                    "document image reference; expected file."
                )


def _direct_entity_data_reference(data, field):
    for key in (field, f"{field}_id", f"{field}_ref"):
        value = data.get(key)
        if isinstance(value, dict):
            if value.get("action"):
                return None
            value = value.get("id") or value.get("key") or value.get("hash")
        if isinstance(value, str) and value.startswith(("$", "action:")):
            return None
        if value:
            return value
    return None


def _clean_action_dependencies(action, seen_ids, action_label):
    if "depends_on" not in action:
        return

    valid = []
    invalid = []
    dependencies = action.get("depends_on") or []
    if isinstance(dependencies, str) or not isinstance(dependencies, list):
        dependencies = [dependencies]

    for dependency in dependencies:
        if not isinstance(dependency, str):
            invalid.append(repr(dependency))
            continue
        dependency_id = _strip_action_reference(dependency)
        if dependency_id in seen_ids:
            valid.append(dependency)
        else:
            invalid.append(dependency)

    if valid:
        action["depends_on"] = valid
    else:
        action.pop("depends_on", None)

    if invalid:
        ai_debug(
            "report.validate.invalid_dependencies_removed",
            action=action_label,
            invalid_dependency_count=len(invalid),
        )


def _validate_action_data_shape(
    action,
    action_label,
    allow_pending_submissions=True,
    require_file_summary_terms=False,
    user=None,
):
    action_type = action.get("type")
    data = action.get("data") or {}
    if not isinstance(data, dict):
        raise exceptions.AIException(f"Action {action_label} data must be an object.")

    if action_type == "create_form":
        _validate_create_form_action_data(data, action_label)
    if action_type in {"append_page_document", "replace_page_document"} and (
        not _first_data_reference(data, "page")
        or (
            not _proposal_string(data.get("document"))
            and not (
                isinstance(data.get("document_markdown"), str)
                and DOC_IMAGE_PREFIX in data["document_markdown"]
            )
        )
    ):
        raise exceptions.AIException(f"Action {action_label} requires a Page reference and non-empty document_markdown.")
    if action_type in {"append_project_document", "replace_project_document"} and (
        not _first_data_reference(data, "project")
        or (
            not _proposal_string(data.get("document"))
            and not (
                isinstance(data.get("document_markdown"), str)
                and DOC_IMAGE_PREFIX in data["document_markdown"]
            )
        )
    ):
        raise exceptions.AIException(f"Action {action_label} requires a Project reference and non-empty document_markdown.")
    if action_type == "attach_file" and set(data) - {
        "entity",
        "entity_action",
        "entity_name",
        "file",
        "display_name",
    }:
        raise exceptions.AIException(f"Action {action_label} uses entity/entity_action for its attachment target.")
    if action_type == "create_artifact":
        page = _proposal_string(data.get("page"))
        page_action = _proposal_string(data.get("page_action"))
        if page == page_action:
            raise exceptions.AIException(
                f"Action {action_label} requires exactly one of data.page or data.page_action."
            )
        try:
            artifact_content(data.get("name"), data.get("artifact_html"))
        except exceptions.ValidationError as error:
            raise exceptions.AIException(f"Action {action_label}: {error}") from error
    if action_type == "update_artifact":
        if set(data) - {"file", "name", "artifact_html", "edits"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts file, name, artifact_html, and edits."
            )
        if not _proposal_string(data.get("file")) or _data_action_reference(data, "file"):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact existing data.file reference."
            )
        has_html = data.get("artifact_html") is not None
        has_edits = data.get("edits") is not None
        if has_html == has_edits:
            raise exceptions.AIException(
                f"Action {action_label} requires exactly one of data.artifact_html or data.edits."
            )
        try:
            if data.get("name") is not None:
                artifact_name(data.get("name"))
            if has_html:
                artifact_html_bytes(data.get("artifact_html"))
            else:
                validate_artifact_edits(data.get("edits"))
        except exceptions.ValidationError as error:
            raise exceptions.AIException(f"Action {action_label}: {error}") from error
    if action_type == "set_page_image":
        if set(data) - {"page", "page_action", "page_name", "file", "display_name"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts page, page_action, page_name, file, and display_name."
            )
        page = _proposal_string(data.get("page"))
        page_action = _proposal_string(data.get("page_action"))
        if page == page_action:
            raise exceptions.AIException(
                f"Action {action_label} requires exactly one of data.page or data.page_action."
            )
        if not _proposal_string(data.get("file")) or _data_action_reference(data, "file"):
            raise exceptions.AIException(
                f"Action {action_label} requires an uploaded or existing workspace data.file reference."
            )
    if action_type == "remove_page_image":
        if set(data) - {"page", "page_name"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts page and page_name."
            )
        if not _proposal_string(data.get("page")) or _data_action_reference(data, "page"):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact existing data.page reference."
            )
    if action_type == "create_note":
        if not _proposal_string(data.get("body")):
            raise exceptions.AIException(f"Action {action_label} requires non-empty data.body.")
        page = _proposal_string(data.get("page"))
        page_action = _proposal_string(data.get("page_action"))
        if page and page_action:
            raise exceptions.AIException(
                f"Action {action_label} accepts at most one of data.page or data.page_action."
            )
        raw_visibility = data.get("visibility")
        if raw_visibility is None or raw_visibility == "":
            visibility = "private"
        elif isinstance(raw_visibility, str):
            visibility = raw_visibility.strip() or "private"
        else:
            visibility = ""
        if visibility not in {"private", "everyone"}:
            raise exceptions.AIException(
                f"Action {action_label} visibility must be 'private' or 'everyone'."
            )
        if not page and not page_action and visibility == "everyone" and user is not None:
            from lagniappe.core.definitions import Action, Resource

            if not Resource.SITE.allowed(Action.EDIT, user):
                raise exceptions.AIException(
                    f"Action {action_label}: only site editors can create Home notes visible to everyone."
                )
    if action_type == "update_note":
        if not _proposal_string(data.get("note")) or _data_action_reference(data, "note"):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact existing data.note reference."
            )
        has_body = "body" in data and data.get("body") is not None
        has_visibility = "visibility" in data and data.get("visibility") is not None
        if not has_body and not has_visibility:
            raise exceptions.AIException(
                f"Action {action_label} requires at least one of data.body or data.visibility."
            )
        if has_body and not isinstance(data.get("body"), str):
            raise exceptions.AIException(
                f"Action {action_label} data.body must be a string."
            )
        if has_visibility:
            vis = str(data.get("visibility") or "").strip()
            if vis not in {"private", "everyone"}:
                raise exceptions.AIException(
                    f"Action {action_label} visibility must be 'private' or 'everyone'."
                )
    if action_type == "delete_note":
        if not _proposal_string(data.get("note")) or _data_action_reference(data, "note"):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact existing data.note reference."
            )
        if set(data) - {"note"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts data.note."
            )
    if action_type == "update_form_schema":
        _validate_update_form_schema_action_data(data, action_label)
    if action_type == "create_page" and not _proposal_string(data.get("name")):
        raise exceptions.AIException(f"Action {action_label} requires data.name.")
    if action_type in {"create_page", "create_task"}:
        _validate_form_submission_action_data(
            data,
            action_label,
            allow_pending=allow_pending_submissions,
        )
    if action_type == "create_task":
        _validate_create_task_action_data(data, action_label, user=user)
    if action_type == "complete_task":
        if not _proposal_string(data.get("task")):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact data.task reference."
            )
        if set(data) - {"task", "task_name"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts task and task_name; use separate submission patches before completion."
            )
    if action_type == "reopen_task":
        if not _proposal_string(data.get("task")):
            raise exceptions.AIException(
                f"Action {action_label} requires an exact data.task reference."
            )
        if set(data) - {"task", "task_name"}:
            raise exceptions.AIException(
                f"Action {action_label} only accepts task and task_name; pair with a subsequent update_task for edits."
            )
    if action_type == "move_task":
        if not _first_data_reference(data, "task"):
            raise exceptions.AIException(f"Action {action_label} requires data.task.")
        if not _first_data_reference(data, "to_page", "page"):
            raise exceptions.AIException(f"Action {action_label} requires data.to_page.")
    if action_type == "move_file":
        _validate_move_file_action_data(data, action_label)
    if action_type == "summarize_file":
        _validate_file_summary_action_data(
            data,
            action_label,
            require_retrieval_terms=require_file_summary_terms,
        )


def _validate_file_summary_action_data(
    data,
    action_label,
    *,
    require_retrieval_terms=False,
):
    if not _proposal_string(data.get("file")):
        raise exceptions.AIException(f"Action {action_label} requires data.file.")
    if not _proposal_string(data.get("summary")):
        raise exceptions.AIException(f"Action {action_label} requires data.summary.")

    terms = data.get("retrieval_terms")
    if terms is None and not require_retrieval_terms:
        return
    if (
        not isinstance(terms, list)
        or len(terms) != 2
        or any(not _proposal_string(term) or len(term.strip()) > 80 for term in terms)
        or len({term.strip().casefold() for term in terms}) != 2
    ):
        raise exceptions.AIException(
            f"Action {action_label} requires exactly two distinct retrieval terms."
        )


def _validate_create_form_action_data(data, action_label):
    if not _proposal_string(data.get("name")):
        raise exceptions.AIException(f"Action {action_label} requires data.name.")

    form_type = data.get("form_type") or data.get("form-type")
    if form_type not in ("page", "task"):
        raise exceptions.AIException(f"Action {action_label} requires data.form_type.")

    schema = data.get("schema")
    if not isinstance(schema, list) or not schema:
        raise exceptions.AIException(
            f"Action {action_label} requires at least one data.schema field."
        )

    used_ids = set()
    for index, field in enumerate(schema, 1):
        _validate_schema_field_definition(
            field,
            action_label,
            f"data.schema[{index}]",
            used_ids,
        )

    schema_label = f"Action {action_label} data.schema"
    try:
        canonical = validate_draft_schema(schema, form_type)
    except (SchemaValidationError, exceptions.ValidationError) as error:
        detail = " ".join((str(error), *getattr(error, "__notes__", ())))
        raise exceptions.AIException(f"{schema_label} — {detail}") from error
    for field in canonical:
        try:
            static_form_markdown(field, form_type=form_type)
        except exceptions.ValidationError as error:
            raise exceptions.AIException(f"{schema_label} field {field['id']!r} — {error}") from error


def _validate_update_form_schema_action_data(data, action_label):
    if not _first_data_reference(data, "form"):
        raise exceptions.AIException(f"Action {action_label} requires data.form.")

    operations = data.get("operations")
    if not isinstance(operations, list) or not operations:
        raise exceptions.AIException(
            f"Action {action_label} requires at least one data.operations row."
        )

    added_ids = set()
    for index, operation in enumerate(operations, 1):
        operation_label = f"data.operations[{index}]"
        if not isinstance(operation, dict):
            raise exceptions.AIException(
                f"Action {action_label} {operation_label} must be an object."
            )
        operation_type = operation.get("op") or operation.get("type")
        if operation_type == "add_field":
            _validate_schema_field_definition(
                operation.get("field"),
                action_label,
                f"{operation_label}.field",
                added_ids,
            )
            field = operation.get("field")
            if isinstance(field, dict) and field.get("type") == "html":
                raise exceptions.AIException(
                    f"Action {action_label} {operation_label} cannot add static HTML fields."
                )
            continue
        if operation_type == "add_select_option":
            if not _proposal_string(
                operation.get("schema_id") or operation.get("field_id")
            ):
                raise exceptions.AIException(
                    f"Action {action_label} {operation_label} requires schema_id."
                )
            option = operation.get("option")
            if not isinstance(option, dict):
                raise exceptions.AIException(
                    f"Action {action_label} {operation_label} requires option."
                )
            if not _proposal_string(option.get("value")) or not _proposal_string(
                option.get("label")
            ):
                raise exceptions.AIException(
                    f"Action {action_label} {operation_label} option requires "
                    "value and label."
                )
            continue
        if operation_type in {"update_field", "remove_field"}:
            if not _proposal_string(operation.get("schema_id")):
                raise exceptions.AIException(f"Action {action_label} requires an exact schema_id.")
            if operation_type == "update_field" and (not isinstance(operation.get("patch"), dict) or not operation["patch"]):
                raise exceptions.AIException(f"Action {action_label} requires a nonempty field patch.")
            continue
        if operation_type == "reorder_fields" and isinstance(operation.get("ids"), list):
            continue
        raise exceptions.AIException(
            f"Action {action_label} {operation_label} has unsupported op."
        )


def _validate_schema_field_definition(field, action_label, field_label, used_ids):
    if not isinstance(field, dict):
        raise exceptions.AIException(
            f"Action {action_label} {field_label} must be an object."
        )
    schema_id = field.get("id")
    if not _proposal_string(schema_id):
        raise exceptions.AIException(
            f"Action {action_label} {field_label} requires id."
        )
    schema_id = schema_id.strip()
    if schema_id in used_ids:
        raise exceptions.AIException(
            f"Action {action_label} {field_label} duplicates id {schema_id}."
        )
    used_ids.add(schema_id)
    if not _proposal_string(field.get("type")):
        raise exceptions.AIException(
            f"Action {action_label} {field_label} requires type."
        )
    if not _proposal_string(field.get("title")):
        raise exceptions.AIException(
            f"Action {action_label} {field_label} requires title."
        )
    if not SchemaFields.validate_type(field):
        raise exceptions.AIException(
            f"Action {action_label} {field_label} has an unsupported or incomplete type."
        )


def _validate_create_task_action_data(data, action_label, user=None):
    if not _first_data_reference(data, "page"):
        raise exceptions.AIException(
            f"Action {action_label} requires data.page or data.page_action."
        )

    if _proposal_file_refs(data):
        raise exceptions.AIException(
            f"Action {action_label} should attach task files with "
            "attach_file, not data.file or data.files."
        )

    task_references = [
        key for key in ("task", "task_id", "task_ref", "task_action") if data.get(key)
    ]
    if len(task_references) > 1:
        raise exceptions.AIException(
            f"Action {action_label} must use only one task target reference."
        )
    if task_references and not _is_completed_task_action_data(data):
        raise exceptions.AIException(
            f"Action {action_label} may target an existing task only for a "
            "completed occurrence."
        )
    raw_completed_on = data.get("completed_on") or data.get("completed-on")
    if not raw_completed_on and isinstance(data.get("completed"), str):
        raw_completed_on = data["completed"]
    if raw_completed_on:
        completed_on = dates.parse_imported_date_as_utc(raw_completed_on)
        if completed_on and completed_on > dates.user_today(user):
            raise exceptions.AIException(
                f"Action {action_label} completion date cannot be in the future."
            )
    if data.get("schedule") is not None:
        if _is_completed_task_action_data(data):
            raise exceptions.AIException(
                f"Action {action_label} cannot schedule a completed occurrence."
            )
        data["schedule"] = validate_task_schedule(data["schedule"])
    if data.get("assigned_to") is not None and data.get("assigned_to") != "":
        if _is_completed_task_action_data(data):
            raise exceptions.AIException(
                f"Action {action_label} cannot assign a completed occurrence."
            )
        if not isinstance(data.get("assigned_to"), str):
            raise exceptions.AIException(
                f"Action {action_label} assigned_to must be a user Page hash reference."
            )


def _validate_completed_task_target_action(action, action_label, seen_actions):
    if action.get("type") != "create_task":
        return
    data = action.get("data") or {}
    reference = _data_action_reference(data, "task")
    if not reference:
        return

    target_action = seen_actions.get(reference)
    target_data = target_action.get("data") if isinstance(target_action, dict) else {}
    if (
        not isinstance(target_action, dict)
        or target_action.get("type") != "create_task"
        or not _is_completed_task_action_data(target_data or {})
        or _first_data_reference(target_data or {}, "task")
    ):
        raise exceptions.AIException(
            f"Action {action_label} task_action must reference an earlier "
            "untargeted completed create_task action."
        )


def _is_completed_task_action_data(data):
    return bool(
        data.get("completed_on") or data.get("completed-on") or data.get("completed")
    )


def _validate_form_submission_action_data(data, action_label, allow_pending=True):
    if not _has_form_reference_or_label(data):
        return

    submission = data.get("submission")
    if not isinstance(submission, dict) or not submission:
        if isinstance(submission, dict) and _proposal_string(
            data.get("submission_empty_reason")
        ):
            return
        if allow_pending:
            return
        raise exceptions.AIException(
            f"Action {action_label} uses a form and requires non-empty data.submission."
        )


def _validate_move_file_action_data(data, action_label):
    file_reference = _first_data_reference(data, "file")
    if not file_reference:
        raise exceptions.AIException(f"Action {action_label} requires data.file.")

    source_page = _first_data_reference(
        data,
        "from_page",
        "source_page",
        "page_from",
    )
    source_task = _first_data_reference(
        data,
        "from_task",
        "source_task",
        "task_from",
    )
    if bool(source_page) == bool(source_task):
        raise exceptions.AIException(
            f"Action {action_label} requires exactly one source page or task."
        )

    target_page = _first_data_reference(
        data,
        "to_page",
        "target_page",
        "destination_page",
        "page",
    )
    target_task = _first_data_reference(
        data,
        "to_task",
        "target_task",
        "destination_task",
        "task",
    )
    if bool(target_page) == bool(target_task):
        raise exceptions.AIException(
            f"Action {action_label} requires exactly one target page or task."
        )
