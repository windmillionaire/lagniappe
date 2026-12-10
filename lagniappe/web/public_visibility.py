from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from flask import Response, abort

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools.database import public_slugs
from lagniappe.core.tools.database import site as site_database
from lagniappe.web import responses

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from flask.typing import ResponseReturnValue
    from google.cloud.datastore import Key
    from lagniappe.core.entities import types as models


def public_pages_context_keys() -> tuple[Key, ...]:
    return (site_database.key("public_pages"),)


def build_public_settings_payload(
    form: Mapping[str, str],
    *,
    existing_settings: Mapping[str, Any],
    making_public: bool,
    preview: str | None,
    directory_category: str | None,
) -> dict[str, Any]:
    published_at = existing_settings.get("published_at")
    if making_public and not published_at:
        published_at = (
            datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        )
    old_slug = existing_settings.get("slug")
    raw_slug = form.get("public-slug") if "public-slug" in form else old_slug
    return {
        "allow_indexing": form.get("allow-indexing") == "true",
        "show_in_directory": form.get("show-in-directory") == "true",
        "title": form.get("public-title"),
        "description": form.get("public-description"),
        "preview_image_asset": preview,
        "directory_category": directory_category,
        "directory_order": form.get("directory-order"),
        "published_at": published_at,
        "slug": raw_slug,
    }


@dataclass
class VisibilityApplyResult[CleanupRef = Any]:
    error: ResponseReturnValue | None = None
    old_slug: str | None = None
    new_slug: str | None = None
    staged_ref: CleanupRef | None = None
    replaced_ref: CleanupRef | None = None


def save_visibility_with_slug_retry[
    EntityT: models.Page | models.File,
    CleanupRef,
](
    entity: EntityT,
    *,
    entity_kind: Literal["page", "file"],
    apply_fn: Callable[[EntityT], VisibilityApplyResult[CleanupRef]],
    reload_fn: Callable[[EntityT], EntityT | None],
    conflict_message: str,
    on_staged_cleanup: Callable[[CleanupRef | None], None] | None = None,
    on_replaced_cleanup: Callable[[CleanupRef | None], None] | None = None,
) -> tuple[EntityT, None] | tuple[None, ResponseReturnValue]:
    result = apply_fn(entity)
    if result.error is not None:
        return None, result.error

    def _cleanup_staged(staged_ref: CleanupRef | None) -> None:
        if on_staged_cleanup is not None:
            on_staged_cleanup(staged_ref)

    claimed_slug: str | None = None
    if result.new_slug and result.new_slug != result.old_slug and entity.key is not None:
        try:
            public_slugs.claim_slug(
                result.new_slug,
                entity_key=entity.key,
                entity_kind=entity_kind,
                public_id=str(entity.db.get("public_id") or "") or None,
            )
            claimed_slug = result.new_slug
        except ValidationError as error:
            _cleanup_staged(result.staged_ref)
            return None, responses.error(error)

    def _release_claimed(target: EntityT) -> None:
        if claimed_slug and target.key is not None:
            public_slugs.release_slug(claimed_slug, entity_key=target.key)

    def _rollback_attempt(target: EntityT, staged_ref: CleanupRef | None) -> None:
        _cleanup_staged(staged_ref)
        _release_claimed(target)

    try:
        Entities.save(entity)
    except exceptions.MutationConflict:
        _cleanup_staged(result.staged_ref)
        fresh = reload_fn(entity)
        if fresh is None:
            _release_claimed(entity)
            abort(404)
        if not fresh.allowed(Action.PUBLISH):
            _release_claimed(entity)
            abort(403)
        entity = fresh
        result = apply_fn(entity)
        if result.error is not None:
            _rollback_attempt(entity, result.staged_ref)
            return None, result.error
        if (
            result.new_slug
            and result.new_slug != claimed_slug
            and result.new_slug != result.old_slug
            and entity.key is not None
        ):
            try:
                public_slugs.claim_slug(
                    result.new_slug,
                    entity_key=entity.key,
                    entity_kind=entity_kind,
                    public_id=str(entity.db.get("public_id") or "") or None,
                )
                if claimed_slug:
                    public_slugs.release_slug(claimed_slug, entity_key=entity.key)
                claimed_slug = result.new_slug
            except ValidationError as error:
                _rollback_attempt(entity, result.staged_ref)
                return None, responses.error(error)
        try:
            Entities.save(entity)
        except exceptions.MutationConflict:
            _rollback_attempt(entity, result.staged_ref)
            return None, Response(
                conflict_message,
                status=409,
                mimetype="text/plain",
            )
        except Exception:
            _rollback_attempt(entity, result.staged_ref)
            raise
    except Exception:
        _rollback_attempt(entity, result.staged_ref)
        raise

    if result.old_slug and result.old_slug != result.new_slug and entity.key is not None:
        public_slugs.release_slug(result.old_slug, entity_key=entity.key)
    if on_replaced_cleanup is not None:
        on_replaced_cleanup(result.replaced_ref)

    return entity, None
