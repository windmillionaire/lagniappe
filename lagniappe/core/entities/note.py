from __future__ import annotations

from contextlib import suppress
import hashlib
import json
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from . import property_types
    from google.cloud.datastore import Key
    from lagniappe.core.definitions.asset import AssetUpload
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import EntityProperties
    from lagniappe.core.mixins.field_host import FieldUser
    from typing import Self


from .entity import Entity
from ..definitions import Action, Fetch, MutationOperation
from ..exceptions import MutationConflict, ValidationError
from ..mixins import AssetMixin
from ..properties import activity
from ..tools.auth.context import current_context_user
from ..tools.database import utility as database_utility
from werkzeug.local import LocalProxy

MAX_OFFLINE_NOTE_ID_LENGTH = 200


class NoteCreation(TypedDict, total=False):
    parent: Entity
    user: models.User
    body: str | None
    photo: AssetUpload | None
    scope: str
    visibility: str


class Note(AssetMixin, Entity):
    if TYPE_CHECKING:
        body: str | None

        parent: Entity | None
        user: models.User | None
        scope: str
        visibility: str

        @property
        def properties(self) -> property_types.NoteProperties: ...

    entity_kind = "note"

    @property
    def exclude_from_index(self) -> frozenset[str]:
        exclude = {
            "assets",
            "body",
        }
        return frozenset(exclude)

    def _get_properties(self) -> EntityProperties:
        properties = super()._get_properties()
        properties.update(
            {
                "parent": activity.AttachedParent,
                "user": activity.AttachedUser,
                "body": activity.Body,
                "photo": activity.Photo,
                "visibility": activity.Visibility,
                "scope": activity.Scope,
            }
        )
        return properties

    @property
    def required(self) -> list[str]:
        parent = self.parent
        if parent is None:
            raise AttributeError(f"{type(self).__name__} requires an attached parent")
        return [parent.hash]

    def allowed(self, action: Action, user: FieldUser = None) -> bool:
        user = current_context_user(user._get_current_object() if isinstance(user, LocalProxy) else user)
        if not user or not user.is_authenticated:
            return False
        if getattr(user, "is_demo_guest", False) and action.value > Action.VIEW.value:
            return False

        if getattr(user, "is_admin", False) or getattr(user, "is_owner", False):
            return True

        author_key = self.properties.user.key
        if author_key and author_key == user.key:
            return Action.DELETE.implies(action)

        if action is not Action.VIEW or self.visibility != "everyone":
            return False

        if self.scope == "home":
            return True

        return bool(
            self.scope == "page"
            and self.parent
            and self.parent.allowed(Action.VIEW, user=user)
        )

    def ai_readable_by(self, user: FieldUser = None) -> bool:
        """Fail closed on other users' private notes even for admin/owner AI runs."""
        user = current_context_user(user._get_current_object() if isinstance(user, LocalProxy) else user)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if not self.allowed(Action.VIEW, user=user):
            return False
        author_key = self.properties.user.key
        if self.visibility != "everyone" and author_key != user.key:
            return False
        if self.scope == "page":
            return bool(self.parent and self.parent.allowed(Action.VIEW, user=user))
        return True

    def can_mutate_by(self, user: FieldUser = None, *, action: Action = Action.EDIT) -> bool:
        """Mirror web-route mutation rules, including parent Page access for non-admins."""
        user = current_context_user(user._get_current_object() if isinstance(user, LocalProxy) else user)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if not self.allowed(action, user=user):
            return False
        if self.scope == "page" and not (
            getattr(user, "is_admin", False) or getattr(user, "is_owner", False)
        ):
            return bool(self.parent and self.parent.allowed(Action.VIEW, user=user))
        return True

    def to_ai(self, user: FieldUser = None, *, include_document: bool = True) -> dict[str, object]:
        resolved_user = current_context_user(
            user._get_current_object() if isinstance(user, LocalProxy) else user
        )
        values = super().to_ai(resolved_user, include_document=include_document)
        from ..tools.ai.references import hash_reference

        values["body"] = self.body or ""
        values["scope"] = self.scope or "home"
        values["visibility"] = self.visibility or "private"
        author = self.user
        if author is not None:
            author_page = getattr(author, "page", None)
            author_ref = hash_reference(author_page) if author_page is not None else None
            values["author"] = {
                **({"hash": author_ref} if author_ref else {}),
                "name": author.name or "",
            }
        if self.scope == "page" and self.parent is not None:
            parent_ref = hash_reference(self.parent)
            values["page"] = {
                **({"hash": parent_ref} if parent_ref else {}),
                "name": getattr(self.parent, "name", "") or "",
            }
        if self.get_asset("photo"):
            values["has_photo"] = True
        values["permissions"] = {
            "can_view": self.ai_readable_by(resolved_user),
            "can_edit": self.can_mutate_by(resolved_user, action=Action.EDIT),
            "can_delete": self.can_mutate_by(resolved_user, action=Action.DELETE),
        }
        return {k: v for k, v in values.items() if v is not None}

    @classmethod
    def create(cls, data: NoteCreation, *, key: Key | None = None) -> Self:
        parent = data.get("parent") or data.get("user")
        user = data.get("user")

        if not parent or not user:
            raise ValueError("notes require a parent and author")

        new_note = cls(key) if key is not None else cls(parent=parent)
        if not new_note._testing and not new_note._temporary and new_note.key is not None:
            new_note._db = database_utility.create_entity(new_note.key)
            new_note._db["type"] = cls.entity_kind
        else:
            new_note.kind = cls.entity_kind
        new_note.parent = parent

        new_note.user = user

        new_note.body = data.get("body")
        new_note.visibility = data.get("visibility") or "private"
        new_note.scope = data.get("scope") or "home"

        photo = data.get("photo")
        if photo and getattr(photo, "filename", None):
            if key is None:
                new_note.photo = photo
            else:
                # Replays share a note key. Each attempt must own the photo it
                # may delete if another attempt commits the note first.
                new_note.save_asset(photo, "photo", "image", isolated=True)

        return new_note

    @classmethod
    def offline_key(
        cls,
        parent: Entity,
        user: models.User,
        scope: str,
        offline_id: str,
    ) -> Key:
        """Build a deterministic Datastore key scoped to one queued note replay."""
        cleaned = offline_id.strip()
        if not cleaned or len(cleaned) > MAX_OFFLINE_NOTE_ID_LENGTH:
            raise ValidationError("Invalid offline request identity.")
        digest = hashlib.sha256(
            json.dumps(
                [scope, parent.urlsafe_key, user.urlsafe_key, cleaned],
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        return database_utility.create_named_key(
            cls.entity_kind, f"offline-{digest}", parent=parent
        )

    @classmethod
    def save_idempotent(
        cls,
        data: NoteCreation,
        *,
        offline_id: str | None = None,
    ) -> Self:
        """Create and persist a Note, deduplicating replayed offline creates."""
        from ..entities import Entities
        from ..mutations import execute_mutation, plan_mutation

        parent = data.get("parent") or data.get("user")
        user = data.get("user")
        if not parent or not user:
            raise ValueError("notes require a parent and author")

        cleaned_id = offline_id.strip() if isinstance(offline_id, str) else ""
        if not cleaned_id:
            note = cls.create(data)
            Entities.save(note)
            return note

        scope = data.get("scope") or "home"
        note_key = cls.offline_key(parent, user, scope, cleaned_id)
        existing = Entities.fetch_one(note_key, request=Fetch.direct())
        if (
            isinstance(existing, cls)
            and existing.properties.user.key == user.key
            and existing.scope == scope
        ):
            return existing

        note = cls.create(data, key=note_key)
        plan = plan_mutation(MutationOperation.SAVE, note)
        try:
            execute_mutation(plan, guards=[(note_key, None)])
        except MutationConflict:
            if note.properties.photo.value:
                with suppress(Exception):
                    note.delete_asset("photo")
            existing = Entities.fetch_one(note_key, request=Fetch.direct())
            if (
                isinstance(existing, cls)
                and existing.properties.user.key == user.key
                and existing.scope == scope
            ):
                return existing
            raise
        return note
