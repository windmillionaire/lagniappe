"""Discovery, plan and tool endpoints for external planning agents."""

from __future__ import annotations

from typing import TYPE_CHECKING
from functools import lru_cache
from hashlib import sha256

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

import base64
import json
import logging
import re
import time
from urllib.parse import urlsplit

from flask import g, make_response, request, url_for

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.properties.ai_report_proposal import summarize_actions
from lagniappe.core.tools import dates as core_dates
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.ai.external import definitions
from lagniappe.core.tools.ai.external.openapi import build_openapi_document
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.notifications import service as notification_service
from lagniappe.core.tools.ai.function_definitions.get_document_images import (
    DOCUMENT_IMAGE_PATH_NAME_PATTERN,
    load_document_image_preview,
)
from lagniappe.core.tools.ai.references import (
    HASH_REFERENCE_REGEX,
    hash_reference,
    normalize_hash_references,
)
from lagniappe.core.tools.ai.report_history import delete_report_record
from lagniappe.core.tools.cache.rate_limit import client_ip
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import get as database_get

from . import api, api_family
from .http import APIProblem, api_absolute_url, api_route, json_body, rate_limit


LOGGER = logging.getLogger(__name__)
PLAN_START_RATE_LIMIT = (100, 60 * 60)
URL_IMAGE_UPLOAD_RATE_LIMIT = (100, 60 * 60)
URL_IMAGE_HOST_BURST_RATE_LIMIT = (10, 60)
PLAN_TOOL_RATE_WINDOW = 31 * 24 * 60 * 60


def _url_image_target_host(data: dict) -> str | None:
    raw_url = data.get("url")
    if not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    if not url or len(url) > 2048:
        return None
    try:
        parsed = urlsplit(url)
        raw_host = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme.casefold() != "https" or not raw_host:
        return None
    try:
        host = raw_host.rstrip(".").encode("idna").decode("ascii").casefold()
    except UnicodeError:
        return None
    return host or None


def _json_safe(value):
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _file_payload(file):
    return {
        "ref": hash_reference(file),
        "name": file.name,
        "filename": file.filename,
        "mimetype": file.mimetype,
        "size": file.size,
    }






def _plan_payload(report, *, include_proposal=True):
    payload = {
        "id": report.urlsafe_key,
        "status": report.status,
        "output_kind": report.output_kind,
        "file_usage": report.file_usage or [],
        "name": report.name,
        "instructions": report.instructions,
        "files": [_file_payload(file) for file in report.input_files],
        "uploads_pending": bool(report.upload_manifest),
        "upload_batch_id": external_api.current_upload_batch_id(report),
        "contract_version": external_api.CONTRACT_VERSION,
        "contract_url": api_absolute_url(
            url_for(
                "agent_api.get_plan_contract",
                plan_id=report.urlsafe_key,
            )
        ),
        "submit_url": api_absolute_url(
            url_for(
                "agent_api.submit_plan",
                plan_id=report.urlsafe_key,
            )
        ),
        "status_url": api_absolute_url(
            url_for(
                "agent_api.get_plan",
                plan_id=report.urlsafe_key,
            )
        ),
        "preview_url": api_absolute_url(
            url_for(
                "tools.api_plan_preview",
                plan_hash=report.hash,
            )
        ),
        "review_url": api_absolute_url(
            url_for(
                "tools.report",
                key=report.urlsafe_key,
            )
        ),
    }
    if include_proposal:
        payload["proposal"] = external_api.public_plan_proposal(report, g.agent_api_user)
    if report.output_kind == "proposal":
        payload["execution"] = external_api.public_execution_receipt(
            report, g.agent_api_user
        )
        payload["action_summary"] = summarize_actions(report.proposal, maximum=external_api.MAX_PROPOSAL_ACTIONS)
    payload["correction"] = report.db.get("correction")
    payload["superseded_by"] = report.db.get("superseded_by")
    payload["original_brief"] = (report.agent_manifest or {}).get("original_brief")
    if (report.agent_manifest or {}).get("require_review") is True:
        payload["require_review"] = True
    return _json_safe(payload)


def _submission_receipt(report):
    """Return a compact receipt without echoing the normalized proposal."""
    plan = _plan_payload(report, include_proposal=False)
    manifest = (
        report.agent_manifest
        if isinstance(getattr(report, "agent_manifest", None), dict)
        else {}
    )
    return {
        "id": plan["id"],
        "status": plan["status"],
        "preview_url": plan["preview_url"],
        "review_url": plan["review_url"],
        "status_url": plan["status_url"],
        "contract_version": plan["contract_version"],
        "proposal_fingerprint": manifest.get("proposal_fingerprint"),
        **({"action_summary": plan["action_summary"]} if "action_summary" in plan else {}),
    }


def _load_plan(plan_id):
    return external_api.load_plan(plan_id, g.agent_api_user)



def _require_tools_available(report):
    if report.status == "draft":
        return
    if report.output_kind == "answer" and report.status == "complete":
        return
    if report.output_kind == "proposal" and report.status == "ready":
        return
    raise APIProblem(
        "plan_tools_unavailable",
        "Read tools are available only for draft plans, completed answers, and "
        "ready proposals. For ordinary workspace reads after "
        "execution, omit plan_id; use get_plan for the execution outcomes.",
        409,
    )


def _discovery_payload():
    return {
        "name": "Lagniappe External Agent API",
        "version": "v1",
        "contract_version": external_api.CONTRACT_VERSION,
        "base_url": api_absolute_url(url_for("agent_api.api_index")).rstrip("/"),
        "openapi_url": api_absolute_url(url_for("agent_api.openapi_document")),
        "actor_url": api_absolute_url(url_for("agent_api.me")),
        "tools_url": api_absolute_url(url_for("agent_api.tools")),
        "plans_url": api_absolute_url(url_for("agent_api.create_plan")),
        "answer_context_url": api_absolute_url(url_for("agent_api.answer_context")),
        "client_skill_url": api_absolute_url(url_for("agent_api.client_skill")),
        "connector_skill_url": api_absolute_url(url_for("agent_api.connector_skill")),
        "authentication": "Authorization: Bearer <user API key>",
        "instructions": (
            "Read openapi_url before using or guessing resource paths, then call "
            "actor_url to verify the user and capabilities. Discover contract_version "
            "dynamically from this endpoint or POST /api/v1/plans rather than hardcoding it."
        ),
    }


@api_family.get("/", strict_slashes=False)
@api_route
def api_family_index() -> ResponseReturnValue:
    """Identify the current version without duplicating its contract."""
    current = _discovery_payload()
    return {
        "name": current["name"],
        "current_version": current["version"],
        "versions": [current],
    }


@api.get("/", strict_slashes=False)
@api_route
def api_index() -> ResponseReturnValue:
    """Point an authenticated client directly to API discovery resources."""
    return _discovery_payload()


@api.get("/client-skill.md")
@api_route
def client_skill() -> ResponseReturnValue:
    """Return a copyable, discovery-first client skill without API schemas."""
    response = make_response(
        external_api.client_skill_markdown(
            api_absolute_url(url_for("agent_api.api_index")).rstrip("/")
        )
    )
    response.headers["Content-Type"] = "text/markdown; charset=utf-8"
    response.headers["Content-Disposition"] = 'inline; filename="SKILL.md"'
    return response


@api.get("/connector-skill.md")
@api_route
def connector_skill() -> ResponseReturnValue:
    """Return a copyable skill for building zero-AI deterministic external connectors."""
    response = make_response(
        external_api.connector_skill_markdown(
            api_absolute_url(url_for("agent_api.api_index")).rstrip("/")
        )
    )
    response.headers["Content-Type"] = "text/markdown; charset=utf-8"
    response.headers["Content-Disposition"] = (
        'inline; filename="CONNECTOR_SKILL.md"'
    )
    return response


@api.get("/openapi.json")
@api_route
def openapi_document() -> ResponseReturnValue:
    """Return the authenticated external-agent contract."""
    return build_openapi_document(
        app_name=CONFIG.APP_NAME, server_url=api_absolute_url("/"),
    )


def remote_mcp_metadata_digest() -> str:
    """Return the deployment-wide MCP discovery+catalog digest for this origin."""
    discovery = json.dumps(_discovery_payload(), sort_keys=True, separators=(",", ":"))
    return _metadata_digest(discovery)


@api.get("/me")
@api_route
def me() -> ResponseReturnValue:
    actor = g.agent_api_user
    if getattr(g, "remote_mcp_authenticated", False):
        g.mcp_metadata_digest = remote_mcp_metadata_digest()
    return {
        "user": {
            "name": actor.name,
            "hash": actor.hash,
            "timezone": external_api.user_timezone_name(actor),
            "personal_page": external_api.personal_page_reference(actor),
        },
        "credential": g.agent_api_credential,
        "capabilities": {
            "plans": True,
            "execute_plan": _execution_allowed(),
        },
        **({"installation": {
            "project": CONFIG.GOOGLE_CLOUD_PROJECT,
            "experiments": True,
            "source_id": CONFIG.EXPERIMENTS_SOURCE_ID or None,
        }} if CONFIG.EXPERIMENTS_ENABLED else {}),
    }


@lru_cache(maxsize=4)
def _metadata_digest(discovery: str) -> str:
    """Fingerprint only deployment-wide descriptions, independently of live grants."""
    full = _catalog_payload(ai_functions.tool_catalog(transport="rest"), "full")
    catalog = json.dumps(full, sort_keys=True, separators=(",", ":"))
    return sha256(f"{discovery}\n{catalog}".encode()).hexdigest()


@api.get("/tools")
@api_route
def tools() -> ResponseReturnValue:
    selected = []
    for value in request.args.getlist("names"):
        selected.extend(name.strip() for name in value.split(",") if name.strip())
    selected = selected or None
    view = str(request.args.get("view") or "full").strip().casefold()
    if view not in {"full", "names"}:
        raise APIProblem(
            "invalid_tool_catalog_view",
            "Tool catalog view must be full or names.",
            422,
        )
    try:
        catalog = ai_functions.tool_catalog(
            names=selected,
            names_only=view == "names",
            transport="rest",
        )
    except ValueError as error:
        raise APIProblem(
            "unknown_tool_selection",
            str(error),
            422,
            details={"available": list(ai_functions.DECLARATIONS)},
        ) from error
    return _catalog_payload(catalog, view)


def _catalog_payload(catalog, view):
    return {
        "tools": catalog,
        "view": view,
        "selected_count": len(catalog),
        "reference_format": "hash:<12-character-hash>",
        "execution_envelope": {
            "success": {"result": "<value matching the selected output_schema>"},
            "failure": {
                "error": {"code": "tool_error", "message": "<message>"},
                "request_id": "<request id>",
            },
        },
    }


@api.get("/answer-context")
@api_route
def answer_context() -> ResponseReturnValue:
    return external_api.answer_context(g.agent_api_user)


_ENTITY_HASH_SEGMENT_PATTERN = re.compile(r"^[0-9a-z]{12}$")


@api.get("/document-images/<entity_id>/<image_name>")
@api_route
def get_document_image_preview(
    entity_id: str, image_name: str
) -> ResponseReturnValue:
    """Return a bounded JPEG/PNG/WebP visual preview of a live Page/Project image."""
    cleaned_entity = entity_id.strip()
    if _ENTITY_HASH_SEGMENT_PATTERN.fullmatch(cleaned_entity):
        reference = f"hash:{cleaned_entity}"
    elif HASH_REFERENCE_REGEX.fullmatch(cleaned_entity):
        reference = cleaned_entity
    else:
        raise APIProblem("not_found", "Image preview not found.", 404)

    if not DOCUMENT_IMAGE_PATH_NAME_PATTERN.fullmatch(image_name):
        raise APIProblem("not_found", "Image preview not found.", 404)

    resolved_key = normalize_hash_references(reference)
    if not isinstance(resolved_key, str) or resolved_key.startswith("hash:"):
        raise APIProblem("not_found", "Image preview not found.", 404)

    entity = Entities.fetch_one(resolved_key, request=Fetch.direct())
    if (
        not entity
        or not isinstance(entity, (Entities.PAGE, Entities.PROJECT))
        or not entity.allowed(Action.VIEW, g.agent_api_user)
    ):
        raise APIProblem("not_found", "Image preview not found.", 404)

    preview = load_document_image_preview(entity, image_name, g.agent_api_user)
    if preview is None:
        raise APIProblem("not_found", "Image preview not found.", 404)
    preview_bytes, preview_mime = preview
    response = make_response(preview_bytes, 200)
    response.headers["Content-Type"] = preview_mime
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


PLAN_LIST_DEFAULT_LIMIT = 20
PLAN_LIST_MAX_LIMIT = 50
PLAN_LIST_SCAN_BATCH_SIZE = 50
PLAN_LIST_MAX_SCAN = 250
PLAN_LIST_STATUSES = frozenset(
    {"draft", "ready", "revising", "running", "complete", "failed", "undoing", "undo_failed"}
)


def _encode_plan_list_cursor(db_cursor: str | None, offset: int) -> str:
    raw = json.dumps(
        {"c": db_cursor, "o": offset},
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_plan_list_cursor(token: str) -> tuple[str | None, int]:
    cleaned = str(token or "").strip()
    if not cleaned or len(cleaned) > 2048 or not re.fullmatch(r"[A-Za-z0-9_-]+", cleaned):
        raise APIProblem("invalid_query", "cursor is invalid.", 422)
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        parsed = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        raise APIProblem("invalid_query", "cursor is invalid.", 422) from error
    if not isinstance(parsed, dict) or set(parsed) != {"c", "o"}:
        raise APIProblem("invalid_query", "cursor is invalid.", 422)
    db_cursor = parsed["c"]
    offset = parsed["o"]
    if db_cursor is not None and (not isinstance(db_cursor, str) or not db_cursor):
        raise APIProblem("invalid_query", "cursor is invalid.", 422)
    if type(offset) is not int or not (0 <= offset < PLAN_LIST_MAX_SCAN):
        raise APIProblem("invalid_query", "cursor is invalid.", 422)
    return db_cursor, offset


@api.get("/plans")
@api_route
def list_plans() -> ResponseReturnValue:
    actor = g.agent_api_user
    raw_status = request.args.get("status")
    status_filter: str | None = None
    if raw_status is not None and str(raw_status).strip() != "":
        candidate = str(raw_status).strip().casefold()
        if candidate not in PLAN_LIST_STATUSES:
            raise APIProblem(
                "invalid_query",
                "status must be one of: " + ", ".join(sorted(PLAN_LIST_STATUSES)) + ".",
                422,
            )
        status_filter = candidate

    raw_limit = request.args.get("limit")
    if raw_limit is None or str(raw_limit).strip() == "":
        limit = PLAN_LIST_DEFAULT_LIMIT
    else:
        try:
            limit = int(str(raw_limit).strip())
        except ValueError as error:
            raise APIProblem(
                "invalid_query",
                f"limit must be an integer between 1 and {PLAN_LIST_MAX_LIMIT}.",
                422,
            ) from error
        if not (1 <= limit <= PLAN_LIST_MAX_LIMIT):
            raise APIProblem(
                "invalid_query",
                f"limit must be an integer between 1 and {PLAN_LIST_MAX_LIMIT}.",
                422,
            )

    raw_cursor = request.args.get("cursor")
    batch_cursor: str | None = None
    skip = 0
    if raw_cursor is not None and str(raw_cursor).strip() != "":
        batch_cursor, skip = _decode_plan_list_cursor(raw_cursor)

    plans: list[dict[str, object]] = []
    scanned = 0
    has_more = False
    next_cursor: str | None = None

    while scanned < PLAN_LIST_MAX_SCAN:
        batch = database_get.ai_reports(
            actor,
            start_cursor=batch_cursor,
            limit=PLAN_LIST_SCAN_BATCH_SIZE,
        )
        if not batch.results:
            break
        loaded = [
            entity
            for entity in Entities.fetch(*batch.results, actor, request=Fetch.direct())
            if isinstance(entity, Entities.REPORT)
        ]
        by_key = {entity.key: entity for entity in loaded}
        stopped_early = False
        for index, row in enumerate(batch.results):
            if index < skip:
                continue
            scanned += 1
            report = by_key.get(row.key)
            if (
                report is None
                or report.origin != "api"
                or not report.available
                or (status_filter is not None and report.status != status_filter)
            ):
                if scanned >= PLAN_LIST_MAX_SCAN:
                    if index + 1 < len(batch.results):
                        has_more = True
                        next_cursor = _encode_plan_list_cursor(batch_cursor, index + 1)
                    elif batch.next_cursor:
                        has_more = True
                        next_cursor = _encode_plan_list_cursor(batch.next_cursor, 0)
                    stopped_early = True
                    break
                continue
            if len(plans) == limit:
                has_more = True
                next_cursor = _encode_plan_list_cursor(batch_cursor, index)
                stopped_early = True
                break
            plans.append(_plan_payload(report, include_proposal=False))
            if scanned >= PLAN_LIST_MAX_SCAN and len(plans) < limit:
                if index + 1 < len(batch.results):
                    has_more = True
                    next_cursor = _encode_plan_list_cursor(batch_cursor, index + 1)
                elif batch.next_cursor:
                    has_more = True
                    next_cursor = _encode_plan_list_cursor(batch.next_cursor, 0)
                stopped_early = True
                break
        if stopped_early:
            break
        skip = 0
        if not batch.next_cursor or len(batch.results) < PLAN_LIST_SCAN_BATCH_SIZE:
            break
        batch_cursor = batch.next_cursor
        if scanned >= PLAN_LIST_MAX_SCAN:
            has_more = True
            next_cursor = _encode_plan_list_cursor(batch_cursor, 0)
            break

    return {
        "plans": plans,
        "returned_count": len(plans),
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


def _named_credential_attribution() -> tuple[str | None, str | None]:
    if getattr(g, "remote_mcp_authenticated", False):
        return None, None
    cred = getattr(g, "agent_api_key", None)
    if not isinstance(cred, dict) or cred.get("legacy") is not False:
        return None, None
    cred_id = cred.get("id")
    cred_name = cred.get("name")
    return (
        cred_id if isinstance(cred_id, str) and cred_id else None,
        cred_name if isinstance(cred_name, str) and cred_name else None,
    )


def _connector_label(report=None, credential=None) -> str:
    manifest = getattr(report, "agent_manifest", None) if report is not None else None
    if isinstance(manifest, dict):
        name = manifest.get("credential_name")
        if isinstance(name, str) and name.strip():
            return f"Connector '{name.strip()}'"
    if isinstance(credential, dict) and credential.get("legacy") is False:
        name = credential.get("name")
        if isinstance(name, str) and name.strip():
            return f"Connector '{name.strip()}'"
    return "External plan"


def _notify_connector_review_pause(actor, report, pause_reason: str) -> None:
    prefix = _connector_label(report, getattr(g, "agent_api_key", None))
    reason = " ".join(str(pause_reason or "").split())[:160]
    body = f"{prefix} needs review: {reason}" if reason else f"{prefix} needs review."
    try:
        notification_service.create_ordinary_notification(
            actor,
            identifier=f"connector-review-{report.urlsafe_key}",
            body=body,
            target=report,
        )
    except Exception as error:
        from lagniappe.core import exceptions

        exceptions.capture(
            error,
            context={
                "operation": "connector-review-pause-notify",
                "report_key": getattr(report, "urlsafe_key", None),
            },
        )


def _notify_connector_validation_failure(actor, error_summary: str) -> None:
    cred_id, cred_name = _named_credential_attribution()
    key_scope = cred_id or getattr(actor, "urlsafe_key", "actor")
    label = cred_name or "API key"
    try:
        today = core_dates.user_today(actor).date().isoformat()
    except Exception:
        from datetime import UTC, datetime

        today = datetime.now(UTC).date().isoformat()
    detail = " ".join(str(error_summary or "").split())[:140]
    body = (
        f"Connector '{label}' failed validation: {detail}"
        if detail
        else f"Connector '{label}' failed validation."
    )
    try:
        notification_service.create_ordinary_notification(
            actor,
            identifier=f"connector-validation-{key_scope}-{today}",
            body=body,
            target=None,
        )
    except Exception as error:
        from lagniappe.core import exceptions

        exceptions.capture(
            error,
            context={
                "operation": "connector-validation-notify",
                "credential_id": cred_id,
            },
        )


def _first_validation_message(error: Exception) -> str:
    details = getattr(error, "details", None)
    if isinstance(details, dict):
        errors = details.get("errors")
        if isinstance(errors, list) and errors:
            first = errors[0]
            if isinstance(first, dict) and first.get("message"):
                return str(first["message"])
    return str(error)


def _submit_with_connector_alerts(report, data: dict[str, object], *, draft_only: bool = False):
    from lagniappe.core import exceptions
    from lagniappe.core.tools.ai.external_operations import ExternalPlanError

    is_quiet = data.get("notify") == "on_failure"
    cred_id, _ = _named_credential_attribution()
    try:
        if cred_id is not None:
            return external_api.submit_plan_request(
                report,
                g.agent_api_user,
                data,
                request_id=g.agent_api_request_id,
                draft_only=draft_only,
                credential=getattr(g, "agent_api_key", None),
            )
        return external_api.submit_plan_request(
            report,
            g.agent_api_user,
            data,
            request_id=g.agent_api_request_id,
            draft_only=draft_only,
        )
    except ExternalPlanError as error:
        if is_quiet and error.reason == "validation_failed":
            _notify_connector_validation_failure(
                g.agent_api_user, _first_validation_message(error)
            )
        raise
    except (exceptions.AIException, exceptions.ValidationError) as error:
        if is_quiet:
            _notify_connector_validation_failure(g.agent_api_user, str(error))
        raise


def _validate_shortcut_notify(data: dict[str, object], error_code: str) -> None:
    if "notify" not in data:
        return
    notify = data["notify"]
    if not isinstance(notify, str) or notify not in definitions.NOTIFY_MODES:
        raise APIProblem(
            error_code,
            "notify must be 'always' or 'on_failure'.",
            422,
        )
    if notify == "on_failure" and data.get("execute") is not True:
        raise APIProblem(
            error_code,
            "notify='on_failure' requires execute to be true.",
            422,
        )


@api.post("/plans")
@api_route
def create_plan() -> ResponseReturnValue:
    actor = g.agent_api_user
    rate_limit(
        "agent-api-plan-start",
        f"{actor.urlsafe_key}:{client_ip(request)}",
        *PLAN_START_RATE_LIMIT,
    )
    data = json_body()
    envelope = definitions.create_plan_request_schema()
    unsupported_fields = sorted(set(data) - set(envelope["properties"]))
    if unsupported_fields:
        raise APIProblem(
            "unsupported_field",
            "Plan request contains unsupported fields.",
            422,
            details={
                "path": "$",
                "fields": unsupported_fields,
                "allowed_fields": list(envelope["properties"]),
            },
        )
    instructions = data.get("instructions", "")
    if not isinstance(instructions, str):
        raise APIProblem(
            "invalid_instructions", "instructions must be a string.", 422,
            details={"path": "$.instructions", "expected": "string"},
        )
    name = data.get("name")
    if "name" in data and (not isinstance(name, str) or len(name) > definitions.MAX_PLAN_NAME_CHARACTERS):
        raise APIProblem(
            "invalid_name",
            f'"name" must be a string of at most {definitions.MAX_PLAN_NAME_CHARACTERS} characters.',
            422,
            details={
                "path": "$.name",
                "expected": f"string with at most {definitions.MAX_PLAN_NAME_CHARACTERS} characters",
            },
        )
    require_review = data.get("require_review", False)
    if "require_review" in data and not isinstance(require_review, bool):
        raise APIProblem(
            "invalid_require_review",
            "require_review must be a boolean.",
            422,
            details={"path": "$.require_review", "expected": "boolean"},
        )
    cred_id, cred_name = _named_credential_attribution()
    if cred_id is not None or cred_name is not None:
        report = external_api.create_plan(
            actor,
            instructions=instructions,
            name=name,
            remote_mcp=bool(getattr(g, "remote_mcp_authenticated", False)),
            revises_plan_id=data.get("revises_plan_id"),
            require_review=require_review,
            credential_id=cred_id,
            credential_name=cred_name,
        )
    else:
        report = external_api.create_plan(
            actor,
            instructions=instructions,
            name=name,
            remote_mcp=bool(getattr(g, "remote_mcp_authenticated", False)),
            revises_plan_id=data.get("revises_plan_id"),
            require_review=require_review,
        )
    return _plan_payload(report), 201


@api.get("/plans/<plan_id>")
@api_route
def get_plan(plan_id: str) -> ResponseReturnValue:
    raw_include = request.args.get("include_proposal")
    if raw_include is None:
        include_proposal = True
    else:
        normalized = str(raw_include).strip().casefold()
        if normalized in {"true", "1"}:
            include_proposal = True
        elif normalized in {"false", "0"}:
            include_proposal = False
        else:
            raise APIProblem(
                "invalid_query",
                "include_proposal must be true or false.",
                422,
            )
    return _plan_payload(_load_plan(plan_id), include_proposal=include_proposal)


@api.delete("/plans/<plan_id>")
@api_route
def delete_plan(plan_id: str) -> ResponseReturnValue:
    report = _load_plan(plan_id)
    outcome = delete_report_record(report)
    if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
        Entities.touch(g.agent_api_user)
        return {"deleted": True, "id": report.urlsafe_key}, 200
    if outcome == agent_api_store.PLAN_OPERATION_MISSING:
        raise APIProblem("plan_not_found", "Plan not found.", 404)
    if outcome == agent_api_store.PLAN_OPERATION_BUSY:
        raise APIProblem(
            "plan_operation_in_progress",
            "This plan is currently being updated or executed and cannot be deleted right now.",
            409,
        )
    raise APIProblem(
        "plan_state_conflict",
        "This plan changed while being deleted. Check its current state and try again.",
        409,
    )


def _execution_allowed():
    from lagniappe.core.tools.ai.auto_execute import can_execute_external_plan

    return can_execute_external_plan(
        g.agent_api_user,
        remote_mcp=bool(getattr(g, "remote_mcp_authenticated", False)),
        credential=getattr(g, "agent_api_key", None),
    )


def _experiments_execution_allowed():
    return _execution_allowed()


@api.post("/plans/<plan_id>/execute")
@api_route
def execute_plan(plan_id: str) -> ResponseReturnValue:
    if not _execution_allowed():
        raise APIProblem(
            "execution_forbidden",
            "Automatic plan execution is not enabled for this connection.",
            403,
        )
    data = json_body()
    if (
        set(data) != {"proposal_fingerprint", "operation_id"}
        or not isinstance(data.get("proposal_fingerprint"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", data["proposal_fingerprint"])
        or not isinstance(data.get("operation_id"), str)
        or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", data["operation_id"])
    ):
        raise APIProblem(
            "invalid_execution",
            "Supply the submitted proposal_fingerprint and a stable operation_id (1–128 letters, digits, dots, underscores or hyphens).",
            422,
        )
    report = _load_plan(plan_id)
    from lagniappe.core.tools.ai.reporting.execution.request import request_execution

    remote_mcp = bool(getattr(g, "remote_mcp_authenticated", False))
    job, _notification = request_execution(
        report,
        g.agent_api_user,
        operation_id=data["operation_id"],
        expected_fingerprint=data["proposal_fingerprint"],
        remote_mcp=remote_mcp,
        external_execution=True,
        credential=getattr(g, "agent_api_key", None),
    )
    if job is None:
        raise APIProblem("execution_unavailable", "Execution was not started.", 409)
    return {
        "plan": _plan_payload(_load_plan(plan_id), include_proposal=False),
        "operation": {"id": job.idempotency_key, "status": job.status},
    }, 202


@api.get("/plans/<plan_id>/contract")
@api_route
def get_plan_contract(plan_id: str) -> ResponseReturnValue:
    report = _load_plan(plan_id)
    actions = [
        name.strip()
        for value in request.args.getlist("actions")
        for name in value.split(",")
        if name.strip()
    ] if "actions" in request.args else None
    submit_url = api_absolute_url(
        url_for(
            "agent_api.submit_plan",
            plan_id=report.urlsafe_key,
        )
    )
    execution_allowed = _experiments_execution_allowed()
    if "view" in request.args and actions is not None:
        contract = external_api.plan_contract(
            report, g.agent_api_user, submit_url=submit_url,
            actions=actions, view=request.args["view"], execution_allowed=execution_allowed,
        )
    elif "view" in request.args:
        contract = external_api.plan_contract(
            report, g.agent_api_user, submit_url=submit_url,
            view=request.args["view"], execution_allowed=execution_allowed,
        )
    elif actions is not None:
        contract = external_api.plan_contract(
            report, g.agent_api_user, submit_url=submit_url,
            actions=actions, execution_allowed=execution_allowed,
        )
    else:
        contract = external_api.plan_contract(
            report, g.agent_api_user, submit_url=submit_url,
            execution_allowed=execution_allowed,
        )
    payload_sizes = contract.get("payload_sizes")
    LOGGER.info(
        "agent_api_contract request_id=%s user_hash=%s plan=%s "
        "contract_bytes=%d proposal_schema_bytes=%d",
        g.agent_api_request_id,
        g.agent_api_user.hash,
        report.hash,
        len(json.dumps(contract, ensure_ascii=False, default=str).encode("utf-8")),
        payload_sizes.get("proposal_schema_bytes", 0) if isinstance(payload_sizes, dict) else 0,
    )
    return contract



@api.post("/plans/<plan_id>/uploads")
@api_route
def create_uploads(plan_id: str) -> ResponseReturnValue:
    report = _load_plan(plan_id)
    external_api.require_uploads_available(report)
    data = json_body()
    return external_api.create_upload_sessions(
        report, g.agent_api_user, data, request_id=g.agent_api_request_id,
    ), 201


@api.post("/plans/<plan_id>/uploads/finalize")
@api_route
def finalize_uploads(plan_id: str) -> ResponseReturnValue:
    report = _load_plan(plan_id)
    external_api.require_draft(report)
    data = json_body()
    finalized = external_api.finalize_upload_batch(
        report, g.agent_api_user, data, request_id=g.agent_api_request_id,
    )
    return _plan_payload(finalized)


@api.post("/plans/<plan_id>/uploads/from-url")
@api_route
def upload_image_from_url(plan_id: str) -> ResponseReturnValue:
    """Download, verify, and stage a public HTTPS raster image into a draft Plan."""
    actor = g.agent_api_user
    rate_limit(
        "agent-api-url-image",
        f"{actor.urlsafe_key}:{client_ip(request)}",
        *URL_IMAGE_UPLOAD_RATE_LIMIT,
        message=(
            "Hourly URL image fetch limit reached. Wait and retry, "
            "or upload the image bytes directly."
        ),
    )
    report = _load_plan(plan_id)
    external_api.require_uploads_available(report)
    data = json_body()
    target_host = _url_image_target_host(data)
    if target_host is not None:
        rate_limit(
            "agent-api-url-image-host",
            target_host,
            *URL_IMAGE_HOST_BURST_RATE_LIMIT,
            message=(
                "Too many image fetches from this host in a short period. "
                "Wait briefly and retry, or upload the image bytes directly."
            ),
        )
    refreshed, staged_file = external_api.stage_image_from_url(
        report, actor, data, request_id=g.agent_api_request_id,
    )
    return {
        "file": _json_safe(_file_payload(staged_file)),
        "plan": _plan_payload(refreshed),
    }, 201


@api.post("/plans/<plan_id>/page-image")
@api_route
def submit_page_image(plan_id: str) -> ResponseReturnValue:
    """Submit a standalone set_page_image or remove_page_image Plan."""
    report = _load_plan(plan_id)
    external_api.require_draft(report)
    data = json_body()
    envelope = definitions.page_image_request_schema()
    unsupported = sorted(set(data) - set(envelope["properties"]))
    if unsupported:
        raise APIProblem(
            "invalid_page_image",
            f"Unsupported fields: {', '.join(unsupported)}.",
            422,
        )
    operation = data.get("operation")
    page = data.get("page")
    if (
        operation not in {"add", "remove"}
        or not isinstance(page, str)
        or not HASH_REFERENCE_REGEX.fullmatch(page)
    ):
        raise APIProblem(
            "invalid_page_image",
            "Supply operation ('add' or 'remove') and an exact Page hash.",
            422,
        )
    file_ref = data.get("file")
    if operation == "add":
        if not isinstance(file_ref, str) or not HASH_REFERENCE_REGEX.fullmatch(file_ref):
            raise APIProblem(
                "invalid_page_image",
                "operation='add' requires an exact File hash in file.",
                422,
            )
        action = {
            "id": "page_image",
            "type": "set_page_image",
            "data": {"page": page, "file": file_ref},
        }
        summary = "Set the Page Image for the selected Page."
        default_instructions = "Set Page Image"
    else:
        if "file" in data:
            raise APIProblem(
                "invalid_page_image",
                "operation='remove' does not accept file.",
                422,
            )
        action = {
            "id": "page_image",
            "type": "remove_page_image",
            "data": {"page": page},
        }
        summary = "Remove the Page Image from the selected Page."
        default_instructions = "Remove Page Image"

    file_usage = [
        {
            "file": ref,
            "usage": "page_image" if operation == "add" and ref == file_ref else "evidence",
        }
        for ref in external_api.report_file_references(report)
    ]
    submission: dict[str, object] = {
        "contract_version": external_api.CONTRACT_VERSION,
        "file_usage": file_usage,
        "proposal": {
            "summary": summary,
            "confidence": 1,
            "actions": [action],
        },
    }
    _validate_shortcut_notify(data, "invalid_page_image")
    if not str(report.instructions or "").strip():
        submission["instructions"] = default_instructions
    for field in ("require_review", "execute", "operation_id", "notify"):
        if field in data:
            submission[field] = data[field]

    submitted = _submit_with_connector_alerts(report, submission, draft_only=True)
    receipt = _submission_receipt(submitted)
    return _maybe_execute_submitted_plan(plan_id, submitted, data, receipt)


@api.post("/plans/<plan_id>/artifacts")
@api_route
def create_artifact(plan_id: str) -> ResponseReturnValue:
    """Submit one interactive HTML File for attachment by the normal Plan runner."""
    report = _load_plan(plan_id)
    external_api.require_draft(report)
    data = json_body()
    envelope = definitions.artifact_request_schema()
    properties = envelope["properties"]
    assert isinstance(properties, dict)
    unsupported = sorted(set(data) - set(properties))
    page = data.get("page")
    if (
        unsupported
        or not {"page", "name", "html"}.issubset(data)
        or not isinstance(page, str)
        or not HASH_REFERENCE_REGEX.fullmatch(page)
    ):
        raise APIProblem("invalid_artifact", "Supply an exact Page hash, name, and self-contained HTML.", 422)
    submission: dict[str, object] = {
        "contract_version": external_api.CONTRACT_VERSION,
        "file_usage": [],
        "proposal": {
            "summary": "Attach an interactive HTML artifact to the selected Page.",
            "confidence": 1,
            "actions": [{
                "id": "artifact",
                "type": "create_artifact",
                "data": {"page": page, "name": data["name"], "artifact_html": data["html"]},
            }],
        },
    }
    _validate_shortcut_notify(data, "invalid_artifact")
    for field in ("require_review", "execute", "operation_id", "notify"):
        if field in data:
            submission[field] = data[field]
    submitted = _submit_with_connector_alerts(report, submission, draft_only=True)
    receipt = _submission_receipt(submitted)
    return _maybe_execute_submitted_plan(plan_id, submitted, data, receipt)


@api.patch("/plans/<plan_id>/artifacts")
@api_route
def update_artifact(plan_id: str) -> ResponseReturnValue:
    """Submit an in-place update for an existing interactive HTML artifact."""
    report = _load_plan(plan_id)
    external_api.require_draft(report)
    data = json_body()
    envelope = definitions.update_artifact_request_schema()
    properties = envelope["properties"]
    assert isinstance(properties, dict)
    unsupported = sorted(set(data) - set(properties))
    if unsupported:
        raise APIProblem(
            "invalid_artifact",
            f"Unsupported fields: {', '.join(unsupported)}.",
            422,
        )
    file_ref = data.get("file")
    if not isinstance(file_ref, str) or not HASH_REFERENCE_REGEX.fullmatch(file_ref):
        raise APIProblem(
            "invalid_artifact",
            "Supply an exact interactive HTML artifact File hash in file.",
            422,
        )
    has_html = "html" in data
    has_edits = "edits" in data
    if has_html == has_edits:
        raise APIProblem(
            "invalid_artifact",
            "Supply either html or edits, not both.",
            422,
        )
    action_data: dict[str, object] = {"file": file_ref}
    if "name" in data:
        action_data["name"] = data["name"]
    if has_html:
        if not isinstance(data["html"], str) or not data["html"].strip():
            raise APIProblem(
                "invalid_artifact",
                "html must be a non-empty HTML document.",
                422,
            )
        action_data["artifact_html"] = data["html"]
    else:
        if not isinstance(data["edits"], list) or not data["edits"]:
            raise APIProblem(
                "invalid_artifact",
                "edits must be a non-empty array of {old_text, new_text} objects.",
                422,
            )
        action_data["edits"] = data["edits"]

    file_usage = [
        {"file": ref, "usage": "evidence"}
        for ref in external_api.report_file_references(report)
    ]
    submission: dict[str, object] = {
        "contract_version": external_api.CONTRACT_VERSION,
        "file_usage": file_usage,
        "proposal": {
            "summary": "Update an existing interactive HTML artifact in place.",
            "confidence": 1,
            "actions": [
                {
                    "id": "artifact",
                    "type": "update_artifact",
                    "data": action_data,
                }
            ],
        },
    }
    _validate_shortcut_notify(data, "invalid_artifact")
    if not str(report.instructions or "").strip():
        submission["instructions"] = "Update interactive HTML artifact"
    for field in ("require_review", "execute", "operation_id", "notify"):
        if field in data:
            submission[field] = data[field]

    submitted = _submit_with_connector_alerts(report, submission, draft_only=True)
    receipt = _submission_receipt(submitted)
    return _maybe_execute_submitted_plan(plan_id, submitted, data, receipt)


@api.post("/tools/<tool_name>", defaults={"plan_id": None})
@api.post("/plans/<plan_id>/tools/<tool_name>")
@api_route
def execute_tool(plan_id: str, tool_name: str) -> ResponseReturnValue:
    report = _load_plan(plan_id) if plan_id is not None else None
    if report is not None:
        _require_tools_available(report)
    if tool_name not in ai_functions.TOOL_DEFINITIONS:
        raise APIProblem("tool_not_found", "Tool not found.", 404)
    rate_state = (
        rate_limit(
            "agent-api-plan-tools",
            report.urlsafe_key,
            external_api.MAX_PLAN_TOOL_CALLS,
            PLAN_TOOL_RATE_WINDOW,
        )
        if report is not None
        else {"count": 0}
    )
    data = json_body()
    unsupported = sorted(set(data) - {"arguments"})
    if unsupported:
        raise APIProblem(
            "invalid_arguments",
            "Put tool inputs inside the top-level arguments object; unsupported "
            f"top-level fields: {', '.join(unsupported)}.",
            422,
        )
    arguments = data.get("arguments", {})
    if not isinstance(arguments, dict):
        raise APIProblem(
            "invalid_arguments",
            "arguments must be a JSON object.",
            422,
        )

    started = time.monotonic()
    outcome = "success"
    result_bytes = 0
    try:
        result, _file_parts = ai_functions.execute_registered_tool(
            tool_name,
            arguments,
            g.agent_api_user,
            external=True,
        )
        safe_result = _json_safe(result)
        result_bytes = len(
            json.dumps(safe_result, ensure_ascii=False, default=str).encode("utf-8")
        )
        if isinstance(result, dict) and result.get("error"):
            outcome = "tool_error"
            details = {
                "tool": tool_name,
                **{
                    key: _json_safe(value)
                    for key, value in result.items()
                    if key != "error"
                },
            }
            raise APIProblem(
                "tool_error",
                str(result["error"]),
                422,
                details=details,
            )
        return {"result": safe_result}
    except APIProblem:
        if outcome != "tool_error":
            outcome = "api_error"
        raise
    except Exception:
        outcome = "exception"
        raise
    finally:
        LOGGER.info(
            "agent_api_tool request_id=%s user_hash=%s plan=%s tool=%s "
            "outcome=%s call_number=%d result_bytes=%d elapsed_ms=%d",
            g.agent_api_request_id,
            g.agent_api_user.hash,
            report.hash if report is not None else "none",
            tool_name,
            outcome,
            rate_state["count"],
            result_bytes,
            round((time.monotonic() - started) * 1000),
        )


def _maybe_execute_submitted_plan(plan_id: str, submitted, data: dict[str, object], receipt: dict[str, object]) -> dict[str, object]:
    is_quiet = data.get("notify") == "on_failure"
    if data.get("execute") is True and submitted.output_kind == "proposal":
        from lagniappe.core import exceptions
        from lagniappe.core.tools.ai.auto_execute import (
            experiments_execution_allowed,
            plan_requires_review,
        )
        from lagniappe.core.tools.ai.reporting.execution.request import (
            request_execution,
        )

        if not _execution_allowed():
            reason = "Automatic plan execution is not enabled for this connection."
            receipt["execution"] = {
                "started": False,
                "reason": reason,
            }
            if is_quiet:
                _notify_connector_review_pause(g.agent_api_user, submitted, reason)
        else:
            remote_mcp = bool(getattr(g, "remote_mcp_authenticated", False))
            is_experiments = experiments_execution_allowed(
                g.agent_api_user, remote_mcp=remote_mcp
            )
            pause_reason = plan_requires_review(
                submitted, enforce_safety_pause=not is_experiments
            )
            if pause_reason:
                receipt["execution"] = {"started": False, "reason": pause_reason}
                if is_quiet:
                    _notify_connector_review_pause(
                        g.agent_api_user, submitted, pause_reason
                    )
            else:
                try:
                    job, _notification = request_execution(
                        submitted,
                        g.agent_api_user,
                        operation_id=str(data["operation_id"]),
                        expected_fingerprint=str(receipt["proposal_fingerprint"] or ""),
                        remote_mcp=remote_mcp,
                        external_execution=True,
                        credential=getattr(g, "agent_api_key", None),
                    )
                except exceptions.ValidationError as error:
                    if is_quiet:
                        _notify_connector_review_pause(
                            g.agent_api_user, submitted, str(error)
                        )
                    raise
                if job is None:
                    raise APIProblem("execution_unavailable", "Execution was not started.", 409)
                refreshed = _load_plan(plan_id)
                receipt["status"] = refreshed.status
                receipt["operation"] = {
                    "id": job.idempotency_key,
                    "status": job.status,
                }
                receipt["execution"] = {"started": True}
    return receipt


@api.post("/plans/<plan_id>/submit")
@api_route
def submit_plan(plan_id: str) -> ResponseReturnValue:
    report = _load_plan(plan_id)
    external_api.require_submission_available(report)
    data = json_body()
    submitted = _submit_with_connector_alerts(report, data)
    receipt = _submission_receipt(submitted)
    return _maybe_execute_submitted_plan(plan_id, submitted, data, receipt)
