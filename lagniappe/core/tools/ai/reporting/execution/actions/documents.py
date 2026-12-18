"""Reviewed Page document edits with durable recovery versions and receipts."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from lagniappe.core.entities import types as models
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportAction
    from lagniappe.core.tools.ai.reporting.execution.batch import (
        ExecutionBatch,
        WorkingEntities,
    )
    from lagniappe.core.tools.ai.reporting.execution.ledger import ActionRecord
    from typing import Literal


from datetime import datetime, UTC
from html import escape

from lagniappe.core import exceptions
from lagniappe.core.definitions import MutationIntent
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai.page_document import (
    DOC_IMAGE_PREFIX,
    owned_document_image_sources,
    owned_document_images,
)
from lagniappe.core.tools.ai.references import render_ai_markdown
from lagniappe.core.tools.cache.documents import document_write_lock
from lagniappe.core.tools.document_crdt import (
    append_fragment,
    replace_fragment,
    load_document,
    report_receipts,
)
from lagniappe.core.tools.document_updates import (
    checkpointed_document,
    fresh_document,
)

from ...document_images import extract_document_markdown_image_refs
from ...page_images import verified_image_upload
from .common import _data, _first_data_reference
from .references import _resolve_entity, _load_result_entity
from .results import _entity_result


def document_source_quote(report: models.AIReport, timestamp: str) -> str:
    origin = getattr(report, "origin", "web")
    source = {
        "web": "Application",
        "email": "Email",
        "api": "External API / skill",
        "automation": "Automation",
    }.get(origin, "Application")
    if origin == "automation":
        automation_name = str(
            (getattr(report, "automation_manifest", None) or {}).get("automation_name")
            or ""
        ).strip()
        if automation_name:
            source = f"Automation: {automation_name}"
    elif (
        origin == "api"
        and (getattr(report, "agent_manifest", None) or {}).get("source")
        == "remote_mcp"
    ):
        source = "Remote MCP"
    return f"<blockquote><p>{escape(timestamp)} · {escape(source)}</p></blockquote>"


def _document_target(action: ReportAction, created: WorkingEntities):
    action_type = action.get("type")
    if action_type in {"append_project_document", "replace_project_document"}:
        return _resolve_entity(
            _first_data_reference(_data(action), "project"),
            created,
            expected=Entities.PROJECT,
        )
    return _resolve_entity(
        _first_data_reference(_data(action), "page"),
        created,
        expected=Entities.PAGE,
    )


def prepare_document_append(
    action: ReportAction,
    report: models.AIReport,
    user: models.User,
    created: WorkingEntities,
    record: ActionRecord,
) -> None:
    owner = _document_target(action, created)
    record["before"] = {"entity": _entity_result(owner)}
    record["document_at"] = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def render_action_document_html(
    page: models.Page | models.Project,
    action_data: Mapping[str, object],
    *,
    report: models.AIReport,
    user: models.User,
    created: WorkingEntities,
    batch: ExecutionBatch | None,
    replacing: bool = False,
) -> str:
    """Render document_markdown, copying File-backed inline images into isolated page assets."""
    document_markdown = action_data.get("document_markdown")
    if not isinstance(document_markdown, str):
        return str(action_data.get("document") or "")

    image_sources = owned_document_image_sources(owned_document_images(page))
    file_entries = [
        entry
        for entry in extract_document_markdown_image_refs(document_markdown)
        if entry["kind"] == "file"
    ]
    if file_entries:
        if not user or getattr(user, "is_public", False):
            raise exceptions.ValidationError(
                "Inserting inline document images requires a signed-in non-public user."
            )
        from .files import _resolve_page_image_source_file

        staged_by_file_id: dict[str, str] = {}
        for entry in file_entries:
            source_file = _resolve_page_image_source_file(
                entry["target"], report, user, created
            )
            file_id = getattr(source_file, "urlsafe_key", None) or str(id(source_file))
            asset_url = staged_by_file_id.get(file_id)
            if asset_url is None:
                upload = verified_image_upload(
                    source_file, label_kind="Document image"
                )
                new_asset = page.properties.document.add_image_asset(
                    upload, visibility="private", isolated=True
                )
                asset_url = getattr(new_asset, "url", None)
                if not isinstance(asset_url, str) or not asset_url:
                    raise exceptions.ValidationError(
                        "The document image could not be saved to storage."
                    )
                if batch is not None:
                    batch.add_staged_asset(new_asset)
                staged_by_file_id[file_id] = asset_url
            image_sources.append((entry["src"], asset_url))
            source_urlsafe = getattr(source_file, "urlsafe_key", None)
            if isinstance(source_urlsafe, str) and source_urlsafe:
                normalized_token = f"{DOC_IMAGE_PREFIX}{source_urlsafe}"
                if normalized_token != entry["src"]:
                    image_sources.append((normalized_token, asset_url))

    document = page.properties.document
    original_html = (
        (getattr(document, "source_html", None) or document.html or "")
        if replacing
        else None
    )
    return str(
        render_ai_markdown(
            document_markdown,
            image_sources=image_sources,
            original_html=original_html,
            caption_from_title=True,
        )
    )


def _append_page_document(action, report, user, created, context):
    record = context["action_record"]
    owner = _document_target(action, created)
    from lagniappe.core.definitions import Action
    if not owner.allowed(Action.EDIT, user=user):
        raise exceptions.ValidationError("Document is unavailable or no longer editable.")
    with document_write_lock(owner.properties.document.sync_id):
        document = owner.properties.document
        receipt = report_receipts(load_document(document.ydoc)).get(
            record["idempotency_key"]
        )
        if receipt:
            # This operation already committed. Later user edits are authoritative;
            # retry must not restore or duplicate the originally appended content.
            assert "signature" in receipt
            return owner, [], {"document_after": receipt["signature"]}
        batch = context["batch"]
        first_append = owner.key not in batch.documents
        if first_append:
            checkpointed_document(owner)
            batch.add_document(owner)
        replacing = action["type"] in {"replace_page_document", "replace_project_document"}
        action_data = _data(action)
        body_html = render_action_document_html(
            owner,
            action_data,
            report=report,
            user=user,
            created=created,
            batch=batch,
            replacing=replacing,
        )
        addition = document_source_quote(report, record["document_at"]) + body_html
        history = None
        if replacing or (first_append and owner.get_asset("document")):
            history = (
                Entities.DOCUMENT_HISTORY.create(owner)
                if owner.get_asset("document") else
                Entities.DOCUMENT_HISTORY.create(owner, name="Before document replacement", html="", allow_empty=True)
            )
            if history is None or history.get_asset("document") is None:
                raise exceptions.ValidationError("Could not preserve the document version; edit stopped.")
            history.name = "Before document replacement" if replacing else "Before report append"
            owner.add_mutation_intents(
                MutationIntent.standard(history, reason="report-document-version")
            )
        html = addition if replacing else (document.html or "") + addition
        if replacing:
            assert history is not None
            snapshot, receipt = replace_fragment(
                document.ydoc, html, record["idempotency_key"],
                previous_version=history.urlsafe_key, name="Before document replacement",
            )
        else:
            snapshot, receipt = append_fragment(
                document.ydoc, addition, record["idempotency_key"], html_after=html
            )
        document.save(html=html, ydoc=snapshot)
        assert "signature" in receipt
        return owner, [], {"document_after": receipt["signature"]}


def inspect_document_append(
    record: ActionRecord, user: models.User
) -> Literal["applied", "drifted", "not-applied"]:
    owner = _load_result_entity((record.get("before") or {}).get("entity"))
    if owner is None:
        return "not-applied" if not record.get("prepared") else "drifted"
    try:
        owner = fresh_document(owner, user)
        if not isinstance(owner, (Entities.PAGE, Entities.PROJECT)):
            return "drifted"
    except exceptions.ValidationError:
        return "drifted"
    receipt = report_receipts(load_document(owner.properties.document.ydoc)).get(
        record["idempotency_key"]
    )
    if not receipt:
        return "not-applied"
    if receipt["state"] != "applied":
        return "drifted"
    record["entity"] = _entity_result(owner)
    # The applied receipt is historical proof, not a guard on current content.
    # Reconcile a lost Report checkpoint without treating later user edits as drift.
    assert "signature" in receipt
    record.setdefault("document_after", receipt["signature"])
    return "applied"
