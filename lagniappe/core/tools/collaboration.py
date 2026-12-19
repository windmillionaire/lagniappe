"""Shared eligibility checks for managed-user collaboration features."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection
    from ..entities.entity import Entity
    from ..entities.user import User
    from ..entities import Identifier
    from .cache.details import SearchRecord

from ..definitions import Action, Fetch, Restriction
from ..entities import Entities
from . import cache


def managed_user(user: object) -> bool:
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and not getattr(user, "is_public", False)
        and not getattr(user, "is_demo_guest", False)
    )


def can_initiate_messages(user: User | None) -> bool:
    """Return whether a managed user has any possible new-message recipient."""
    return bool(
        user is not None and managed_user(user)
        and user.properties.restrictions.can_initiate_messages
    )


def resolve_user(identifier: Identifier) -> User | None:
    """Resolve either a canonical User key or its personal Page selector key."""
    entity = Entities.fetch_one(identifier, request=Fetch.direct())
    if isinstance(entity, Entities.USER):
        return entity
    if isinstance(entity, Entities.PAGE) and entity.user:
        return entity.user
    return None


def _ordinary_restriction_allows(recipient, restrictions):
    if Restriction.is_unrestricted(restrictions):
        return True
    if Restriction.is_denied(restrictions):
        return False
    required = set(recipient.requires or ()) - {"users"}
    return bool(required & set(restrictions or ()))


def recipient_allowed(
    actor: User | None, recipient: User | None, *, channel: str
) -> bool:
    """Validate a recipient at the final mutation boundary."""
    if actor is None or recipient is None or not managed_user(actor) or not managed_user(recipient):
        return False
    actor_key = getattr(actor, "key", None)
    recipient_key = getattr(recipient, "key", None)
    if actor_key is None or recipient_key is None:
        return False
    if actor_key == recipient_key and channel in {"message", "mention"}:
        return False

    if channel in {"message", "mention"}:
        owner_toggle = "allow_messages_and_mentions"
        restrictions = actor.properties.restrictions.user_message_restrictions
    elif channel == "assign":
        if actor_key == recipient_key:
            return True
        owner_toggle = "allow_task_assignments"
        restrictions = actor.properties.restrictions.user_assign_restrictions
    else:
        raise ValueError("Unknown collaboration channel.")

    if recipient.is_owner:
        # Mutation boundaries already hold the canonical recipient. The Redis
        # projection may shape suggestions, but it must never grant access.
        return bool(getattr(recipient, owner_toggle, False))
    if getattr(recipient, "is_admin", False) and getattr(recipient, owner_toggle, False):
        return True
    return _ordinary_restriction_allows(recipient, restrictions)


def mention_recipient_allowed(
    actor: User | None, recipient: User | None, document: Entity | None
) -> bool:
    return bool(
        recipient_allowed(actor, recipient, channel="mention")
        and document
        and document.allowed(Action.VIEW, user=recipient)
    )


def collaboration_user_results(
    results: list[SearchRecord],
    query: str,
    permission: str,
    actor: User,
    *,
    document_identifier: Identifier = None,
    selected_hashes: Collection[str] = (),
) -> list[SearchRecord]:
    """Apply collaboration recipient invariants to user-search results."""
    if permission not in {"message", "mention", "assign"}:
        return results
    owner = cache.get_owner_projection()
    owner_page = owner.get("page_key") if owner else None
    current_page_entity = getattr(actor, "page", None)
    current_page = (
        current_page_entity.urlsafe_key if current_page_entity else None
    )
    filtered = [
        result
        for result in results
        if result.get("id") not in {owner_page, current_page}
        and result.get("details", {}).get("id") not in {owner_page, current_page}
    ]
    selectable = {
        entity.urlsafe_key: entity
        for entity in Entities.fetch(
            *[result.get("id") for result in filtered if result.get("id")],
            request=Fetch.direct(),
        )
        if isinstance(entity, Entities.PAGE) and entity.user
    }
    filtered = [result for result in filtered if result.get("id") in selectable]
    for result in filtered:
        page = selectable.get(result.get("id") or "")
        if page and page.user:
            result.setdefault("details", {})["recipient_key"] = page.user.urlsafe_key
    toggle = (
        "allow_task_assignments"
        if permission == "assign"
        else "allow_messages_and_mentions"
    )
    normalized_query = cache.normalize_owner_name(query)
    seen_page_keys = {
        str(result.get("id") or "")
        for result in filtered
        if result.get("id")
    }
    privileged_projections = [
        *([owner] if owner else []),
        *cache.get_admin_projections(),
    ]
    for projection in privileged_projections:
        if (
            projection.get(toggle)
            and (
                projection.get("hash") in selected_hashes
                or (
                    normalized_query
                    and normalized_query in projection.get("normalized_name", "")
                )
            )
            and projection.get("key") != actor.urlsafe_key
            and projection.get("page_key") not in seen_page_keys
            and (admin_result := cache.owner_search_result(projection))
        ):
            filtered.append(admin_result)
            seen_page_keys.add(projection["page_key"])
    return filtered
