"""Shared deferred orchestration for editor AI text and image generation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity

from uuid import uuid4

from flask import g, has_request_context, request, url_for

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, DeferredJobSpec, DeferredJobType
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs.errors import DeferredJobLockedError
from lagniappe.core.tools.deferred_jobs.locks import (
    DOCUMENT_AI_LOCK_SCOPE,
    active_deferred_job_lock,
)
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import responses

MAX_PROMPT_CHARS = 10_000
MAX_SELECTED_TEXT_CHARS = 20_000
MAX_EXISTING_CONTENT_CHARS = 100_000


def _enrich_status(status: dict[str, object]) -> dict[str, object]:
    enriched = dict(status)
    key = enriched.get("key")
    if isinstance(key, str) and key and enriched.get("can_cancel"):
        enriched["cancel_url"] = url_for("tools.cancel_generation", job_key=key)
    return enriched


def _active_lock(entity: Entity):
    if not has_request_context():
        return active_deferred_job_lock(entity, scope=DOCUMENT_AI_LOCK_SCOPE)
    cache = g.setdefault("_document_ai_locks", {})
    cache_key = entity.urlsafe_key
    if cache_key not in cache:
        preloaded_keys = g.get("request_context_keys") if request.method == "GET" else None
        if preloaded_keys is not None:
            cache[cache_key] = active_deferred_job_lock(
                entity,
                scope=DOCUMENT_AI_LOCK_SCOPE,
                preloaded_records=g.get("request_context_records"),
                preloaded_keys=preloaded_keys,
            )
        else:
            cache[cache_key] = active_deferred_job_lock(
                entity, scope=DOCUMENT_AI_LOCK_SCOPE
            )
    return cache[cache_key]


def active_operation(
    entity: Entity | None, user: models.User | None
) -> dict[str, object] | None:
    """Return the active document-AI status projection for ``entity``, if any."""
    if entity is None or user is None:
        return None
    if not entity.allowed(Action.EDIT, user=user):
        return None
    active = _active_lock(entity)
    if active is None:
        return None
    _, job = active
    statuses = DeferredJobs.statuses([job.urlsafe_key], user)
    if not statuses:
        return None
    status = statuses[0]
    if status.get("terminal"):
        return None
    return _enrich_status(dict(status))


def document_ai_fingerprint(entity: Entity | None) -> str:
    """Include active document-AI job state in page/project ETags."""
    if entity is None:
        return ""
    active = _active_lock(entity)
    if active is None:
        return ""
    _, job = active
    return f"{job.urlsafe_key}:{int(job.status_revision or 0)}"


def start_document_ai_job(
    entity: Entity,
    user: models.User,
    *,
    kind: Literal["text", "image"],
    prompt: str,
    mode: Literal["append", "replace"] = "append",
    selected_text: str | None = None,
    existing_content: str | None = None,
    field: str | None = None,
    visibility: str = "private",
    operation_id: str | None = None,
) -> ResponseReturnValue:
    """Queue a durable document AI text or image job for ``entity``."""
    trimmed_prompt = (prompt or "").strip()
    if len(trimmed_prompt) > MAX_PROMPT_CHARS:
        return responses.error("Prompt is too long. Please shorten your request.")

    parameters: dict[str, object] = {
        "kind": kind,
        "prompt": trimmed_prompt,
    }
    if kind == "text":
        parameters["mode"] = "replace" if isinstance(entity, Entities.FORM) else mode
        if selected_text and selected_text.strip():
            parameters["selected_text"] = selected_text.strip()[:MAX_SELECTED_TEXT_CHARS]
    else:
        parameters["visibility"] = "public" if visibility == "public" else "private"

    if field:
        parameters["field"] = field
    if existing_content is not None:
        parameters["existing_content"] = existing_content[:MAX_EXISTING_CONTENT_CHARS]

    source_widget = f"document-ai:{kind}:{field}" if field else f"document-ai:{kind}"
    destination = (
        "document:CollaborativeDocument"
        if isinstance(entity, (Entities.PAGE, Entities.PROJECT))
        else f"form:{entity.urlsafe_key}"
    )
    notification_body = (
        "Generating document image..." if kind == "image" else "Generating document text..."
    )

    try:
        if has_request_context():
            g.get("_document_ai_locks", {}).pop(entity.urlsafe_key, None)
        job, notification = DeferredJobs.start(
            DeferredJobSpec(
                job_type=DeferredJobType.DOCUMENT_AI,
                actor=user,
                idempotency_key=(operation_id or "").strip() or uuid4().hex,
                inputs={"target": entity},
                parameters=parameters,
                notification_body=notification_body,
                notification_target=entity,
                client={
                    "source_widget": source_widget,
                    "destination": destination,
                    "key": entity.urlsafe_key,
                },
            )
        )
    except DeferredJobLockedError as error:
        existing_statuses = DeferredJobs.statuses([error.job.urlsafe_key], user)
        existing_status = (
            _enrich_status(dict(existing_statuses[0])) if existing_statuses else None
        )
        return responses.json_response(
            {
                "deferred": True,
                "locked": True,
                "already_running": True,
                "scope": DOCUMENT_AI_LOCK_SCOPE,
                "operation": error.job.urlsafe_key,
                "revision": int(error.job.status_revision or 0),
                "status": existing_status,
                "message": "AI generation is already running for this document.",
            },
            status=409,
        )
    except exceptions.ValidationError as error:
        return responses.error(str(error))
    except Exception as error:
        exceptions.capture(
            error,
            context={
                "operation": f"queue_document_ai_{kind}",
                "target_key": entity.urlsafe_key,
                "target_kind": entity.entity_kind,
            },
        )
        return responses.error("AI generation could not be started. Please try again.")

    statuses = DeferredJobs.statuses([job.urlsafe_key], user)
    status_payload = _enrich_status(dict(statuses[0])) if statuses else None
    result: dict[str, object] = {
        "deferred": True,
        "locked": True,
        "scope": DOCUMENT_AI_LOCK_SCOPE,
        "kind": kind,
        "operation": job.urlsafe_key,
        "revision": int(job.status_revision or 0),
        "status": status_payload,
        "result_url": url_for(
            "assets.document_ai_result", key=entity.urlsafe_key, job_key=job.urlsafe_key
        ),
        "notification": (
            responses.notification_item(notification)
            if notification is not None
            else None
        ),
    }
    return responses.json_response(result)
