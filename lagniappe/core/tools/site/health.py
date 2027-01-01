"""Admin Public Inventory, Workspace Health diagnostics, and SMTP status."""

from __future__ import annotations

from typing import Any

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.tools import groups as group_tools
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database.filter import Filter, Query
from lagniappe.core.tools.email import smtp as smtp_tools


def public_inventory() -> list[dict[str, Any]]:
    """Return every currently published Page and File (listed and unlisted)."""
    page_rows = database_get.discoverable_page_rows()
    file_rows = database_get.discoverable_file_rows()

    pages = [
        entity
        for entity in Entities.fetch(
            *page_rows,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if isinstance(entity, Entities.PAGE) and entity.active and entity.is_public
    ]
    files = [
        entity
        for entity in Entities.fetch(
            *file_rows,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if isinstance(entity, Entities.FILE) and entity.active and entity.is_public
    ]

    items: list[dict[str, Any]] = []
    for page in pages:
        settings = page.public_settings or {}
        slug = settings.get("slug")
        stored_id = page.db.get("public_id")
        public_url = (
            f"/public/{slug}"
            if slug
            else (f"/pages/public/{stored_id}" if stored_id else None)
        )
        items.append(
            {
                "key": page.urlsafe_key,
                "kind": "page",
                "name": str(settings.get("title") or page.name or "Untitled page"),
                "slug": str(slug) if slug else None,
                "public_url": public_url,
                "workspace_url": f"/pages/{page.urlsafe_key}?tab=document",
                "listed": bool(settings.get("show_in_directory")),
                "blocked_by_restriction": bool(page.properties.restricted_to.value),
            }
        )
    for file in files:
        settings = file.public_settings or {}
        slug = settings.get("slug")
        stored_id = file.db.get("public_id")
        public_url = (
            f"/public/{slug}"
            if slug
            else (f"/files/public/{stored_id}" if stored_id else None)
        )
        items.append(
            {
                "key": file.urlsafe_key,
                "kind": "file",
                "name": str(settings.get("title") or file.name or "Untitled file"),
                "slug": str(slug) if slug else None,
                "public_url": public_url,
                "workspace_url": f"/files/{file.urlsafe_key}",
                "listed": bool(settings.get("show_in_directory")),
                "blocked_by_restriction": bool(file.properties.restricted_to.value),
            }
        )

    items.sort(key=lambda item: (0 if item["kind"] == "page" else 1, item["name"].casefold()))
    return items


def email_configuration_status() -> dict[str, Any]:
    """Return a redacted status view of outbound SMTP and inbound AI Email."""
    raw = getattr(CONFIG, "AUTH_EMAIL_CONFIG", None)
    configured = False
    host = ""
    sender = ""
    service = ""
    try:
        normalized = smtp_tools._smtp_config(raw)
        configured = True
        host = str(normalized.get("host") or "")
        sender = str(normalized.get("senderEmail") or "")
        service = str(normalized.get("service") or "SMTP")
    except smtp_tools.AuthEmailError:
        if isinstance(raw, dict):
            host = str(raw.get("host") or "").strip()
            sender = str(raw.get("senderEmail") or "").strip()
            service = str(raw.get("service") or "").strip()

    ai_email_cfg = getattr(CONFIG, "AI_EMAIL_PUBLIC", None) or {}
    ai_email_enabled = bool(
        getattr(CONFIG, "AI_ENABLED", False)
        and isinstance(ai_email_cfg, dict)
        and ai_email_cfg.get("enabled")
    )
    ai_email_address = (
        str((ai_email_cfg.get("addresses") or {}).get("ai") or "").strip()
        if ai_email_enabled and isinstance(ai_email_cfg, dict)
        else ""
    )

    return {
        "smtp_configured": configured,
        "smtp_service": service or "SMTP",
        "smtp_host": host,
        "smtp_sender": sender,
        "ai_email_enabled": ai_email_enabled,
        "ai_email_address": ai_email_address,
    }


def _load_valid_groups() -> tuple[set[str], set[Any]]:
    group_rows = database_get.groups()
    groups = [
        entity
        for entity in Entities.fetch(*group_rows, request=Fetch.direct())
        if isinstance(entity, Entities.USER_GROUP)
    ]
    valid_hashes = {group.hash for group in groups if group.hash}
    valid_keys = {group.key for group in groups if group.key is not None}
    return valid_hashes, valid_keys


def _orphaned_group_references(
    valid_hashes: set[str], valid_keys: set[Any]
) -> list[dict[str, Any]]:
    """Find Pages, Forms, and Users referencing missing UserGroup keys/hashes."""
    issues: list[dict[str, Any]] = []

    for kind, entity_type in ((KINDS.instances, "page"), (KINDS.models, "form")):
        rows = (
            Query(kind)
            .filter(Filter().eq("type", entity_type))
            .fetch_all()
        )
        for row in rows:
            if row.key is None:
                continue
            stored_restricted = list(row.get("restricted_to") or ())
            stored_groups = list(row.get("groups") or ())
            dead_hashes = [
                h for h in stored_restricted if h != "admin" and h not in valid_hashes
            ]
            dead_keys = [k for k in stored_groups if k not in valid_keys]
            if dead_hashes or dead_keys:
                key_str = database_get.urlsafe_key(row.key)
                url = f"/pages/{key_str}" if entity_type == "page" else f"/forms/{key_str}"
                issues.append(
                    {
                        "kind": entity_type,
                        "key": key_str,
                        "name": str(row.get("name") or f"Untitled {entity_type}"),
                        "url": url,
                        "dead_count": len(dead_hashes) + len(dead_keys),
                    }
                )

    user_rows = database_get.users(limit=None).results
    for row in user_rows:
        if row.key is None or row.get("public"):
            continue
        stored_groups = list(row.get("groups") or ())
        dead_keys = [k for k in stored_groups if k not in valid_keys]
        if dead_keys:
            page_key = row.get("page")
            url = (
                f"/pages/{database_get.urlsafe_key(page_key)}"
                if page_key is not None
                else "/users/index"
            )
            issues.append(
                {
                    "kind": "user",
                    "key": database_get.urlsafe_key(row.key),
                    "name": str(row.get("name") or row.get("email") or "User"),
                    "url": url,
                    "dead_count": len(dead_keys),
                }
            )

    return issues


def run_workspace_health_check() -> dict[str, Any]:
    """Run an on-demand Admin diagnostic scan of workspace cohesion health."""
    valid_hashes, valid_keys = _load_valid_groups()
    orphaned_groups = _orphaned_group_references(valid_hashes, valid_keys)

    # 1. Invited managed users who have never signed in (ineligible for notification email)
    user_rows = database_get.users(limit=None).results
    never_logged_in: list[dict[str, str]] = []
    for row in user_rows:
        if row.key is None or row.get("public"):
            continue
        if row.get("last_login") is None:
            page_key = row.get("page")
            url = (
                f"/pages/{database_get.urlsafe_key(page_key)}"
                if page_key is not None
                else "/users/index"
            )
            never_logged_in.append(
                {
                    "name": str(row.get("name") or row.get("email") or "User"),
                    "email": str(row.get("email") or ""),
                    "url": url,
                }
            )
    never_logged_in.sort(key=lambda u: u["name"].casefold())

    # 2. Unused forms (not attached to any Category, ModelTask, Page, or Task)
    model_rows = Query(KINDS.models).fetch_all()
    form_rows = [row for row in model_rows if row.get("type") == "form" and row.key is not None]
    attached_form_keys = {
        row.get("form")
        for row in model_rows
        if row.get("type") in {"category", "model"} and row.get("form") is not None
    }
    unused_forms: list[dict[str, str]] = []
    for row in form_rows:
        if row.key in attached_form_keys:
            continue
        in_use = Query(KINDS.instances).filter(Filter().eq("form", row.key)).limit(1).fetch().results
        if not in_use:
            unused_forms.append(
                {
                    "name": str(row.get("name") or "Untitled form"),
                    "url": f"/forms/{database_get.urlsafe_key(row.key)}",
                }
            )
    unused_forms.sort(key=lambda f: f["name"].casefold())

    # 3. Auto-paused Automations (disabled with consecutive_failures > 0)
    paused_automations: list[dict[str, Any]] = []
    automation_rows = Query(KINDS.automations).fetch_all()
    for row in automation_rows:
        if row.key is None:
            continue
        failures = int(row.get("consecutive_failures") or 0)
        enabled = bool(row.get("enabled", True))
        if not enabled and failures > 0:
            paused_automations.append(
                {
                    "name": str(row.get("name") or "Automation"),
                    "failures": failures,
                    "url": f"/automations/{database_get.urlsafe_key(row.key)}",
                }
            )
    paused_automations.sort(key=lambda a: a["name"].casefold())

    return {
        "orphaned_group_refs": orphaned_groups,
        "never_logged_in_users": never_logged_in,
        "unused_forms": unused_forms,
        "paused_automations": paused_automations,
        "email_status": email_configuration_status(),
    }


def repair_orphaned_group_references() -> dict[str, int]:
    """Repair dead group keys/hashes on Pages, Forms, Users, and other Groups."""
    valid_hashes, valid_keys = _load_valid_groups()
    repaired_entities = 0
    repaired_users = 0
    dead_hashes_found: set[str] = set()
    to_save: list[Any] = []

    for kind, entity_type in ((KINDS.instances, "page"), (KINDS.models, "form")):
        rows = Query(kind).filter(Filter().eq("type", entity_type)).fetch_all()
        candidate_rows = []
        for row in rows:
            if row.key is None:
                continue
            stored_restricted = list(row.get("restricted_to") or ())
            stored_groups = list(row.get("groups") or ())
            row_dead_hashes = [
                h for h in stored_restricted if h != "admin" and h not in valid_hashes
            ]
            row_dead_keys = [k for k in stored_groups if k not in valid_keys]
            if row_dead_hashes or row_dead_keys:
                dead_hashes_found.update(row_dead_hashes)
                candidate_rows.append(row)
        if candidate_rows:
            # Snapshot raw restricted_to before Fetch.direct() triggers
            # Groups.attach() -> RestrictedTo.materialize(), which pops deleted hashes.
            raw_restricted_by_key = {
                row.key: list(row.get("restricted_to") or ())
                for row in candidate_rows
                if row.key is not None
            }
            loaded = Entities.fetch(*candidate_rows, request=Fetch.direct())
            for entity in loaded:
                if not isinstance(entity, (Entities.PAGE, Entities.FORM)):
                    continue
                raw_stored = raw_restricted_by_key.get(entity.key, [])
                remaining_groups = [
                    member
                    for member in list(entity.properties.groups.value)
                    if member.key in valid_keys
                ]
                group_tools.repair_restricted_entity_groups(
                    entity,
                    raw_restricted_to=raw_stored,
                    remaining_groups=remaining_groups,
                )
                to_save.append(entity)
                repaired_entities += 1

    user_rows = database_get.users(limit=None).results
    candidate_user_rows = [
        row
        for row in user_rows
        if row.key is not None
        and not row.get("public")
        and any(k not in valid_keys for k in (row.get("groups") or ()))
    ]
    if candidate_user_rows:
        for entity in Entities.fetch(*candidate_user_rows, request=Fetch.direct()):
            if not isinstance(entity, Entities.USER):
                continue
            entity.groups = [
                member
                for member in list(entity.properties.groups.value)
                if member.key in valid_keys
            ]
            entity.properties.permissions.create()
            to_save.append(entity)
            repaired_users += 1

    scrubbed_groups, scrubbed_users = group_tools.scrub_group_hash_from_other_groups(
        dead_hashes_found
    )
    existing_keys = {e.key for e in to_save if getattr(e, "key", None) is not None}
    for entity in (*scrubbed_groups, *scrubbed_users):
        if entity.key not in existing_keys:
            to_save.append(entity)
            existing_keys.add(entity.key)

    if to_save:
        Entities.save(*to_save)

    return {
        "repaired_entities": repaired_entities,
        "repaired_users": repaired_users + len(scrubbed_users),
        "repaired_groups": len(scrubbed_groups),
    }
