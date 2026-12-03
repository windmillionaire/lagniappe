from __future__ import annotations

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
from ..definitions import Action
from ..mixins import AssetMixin
from ..properties import activity
from ..tools.auth.context import current_context_user
from werkzeug.local import LocalProxy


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

    @classmethod
    def create(cls, data: NoteCreation, *, key: Key | None = None) -> Self:
        parent = data.get("parent") or data.get("user")
        user = data.get("user")

        if not parent or not user:
            raise ValueError("notes require a parent and author")

        new_note = cls(key) if key is not None else cls(parent=parent)
        new_note.kind = cls.entity_kind
        new_note.parent = parent

        new_note.user = user

        new_note.body = data.get("body")
        new_note.visibility = data.get("visibility") or "private"
        new_note.scope = data.get("scope") or "home"

        photo = data.get("photo")
        if photo and getattr(photo, "filename", None):
            new_note.photo = photo

        return new_note
