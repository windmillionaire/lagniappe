import json
from datetime import datetime, UTC
from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Literal, Protocol, cast, overload, runtime_checkable


from google.cloud import datastore

from .. import mixins
from ..definitions import Action, MutationIntent, MutationOutcome, Restriction
from ..definitions.fingerprints import base_fingerprint
from ..entities import Entities
from ..exceptions import PropertyError
from ..properties import common_entity
from ..properties.base_property import build_field
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from ..tools.auth.context import current_context_user
from ..tools.auth.restrictions import restriction_fields


if TYPE_CHECKING:
    from ..properties.form_submission import FormSubmission
    from ..properties.user_related import UserPage

    from .page import Page
    from ..mixins.field_host import FieldUser


class _ReadableProperty(Protocol):
    """Common portion of fields with different owner and value types."""

    @property
    def id(self) -> str: ...

    @property
    def value(self) -> object: ...


class _ProcessSection(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def section(self) -> dict[str, object]: ...


type RegisteredProperty = _ReadableProperty | _ProcessSection


@runtime_checkable
class _KeyedRecord(Protocol):
    @property
    def key(self) -> datastore.Key | None: ...


class EntityProperties:
    """Lazy-instantiating property container for an entity.

    Maps property names to Property classes via an internal registry.
    Instances are created on first access and cached. Supports dict-like
    access, attribute access, and ``implementing(*mixins)`` to iterate properties
    with specific mixins.

    If a property fails to instantiate, the error is wrapped in
    PropertyError (entity context) and the original exception is chained.
    """

    def __init__(self, entity: Entity, registry: Mapping[str, type[RegisteredProperty]]) -> None:
        self._entity = entity
        self._registry = dict(registry)
        self._instances: dict[str, RegisteredProperty] = {}

    def _get(self, name: str) -> RegisteredProperty | None:
        if name in self._instances:
            return self._instances[name]

        if name in self._registry:
            base_class = self._registry[name]
            try:
                property_instance = build_field(base_class, self._entity)
            except PropertyError:
                raise
            except Exception as e:
                label = getattr(
                    self._entity, "entity_kind", type(self._entity).__name__
                )
                raise PropertyError(
                    f"Property {name!r} failed to instantiate on {label}: {e}",
                    entity=self._entity,
                ) from e
            self._instances[name] = property_instance
            return property_instance

        return None

    def __getattr__(self, name: str) -> RegisteredProperty:
        prop = self._get(name)
        if prop is not None:
            return prop
        raise AttributeError(f"Property {name} not found")

    def __getitem__(self, name: str) -> RegisteredProperty:
        prop = self._get(name)
        if prop is not None:
            return prop
        raise KeyError(f"Property {name} not found")

    def __contains__(self, name: str) -> bool:
        return name in self._registry

    @overload
    def get(self, name: Literal["submission"]) -> FormSubmission | None: ...

    @overload
    def get(self, name: str) -> RegisteredProperty | None: ...

    @overload
    def get[Default](self, name: str, default: Default) -> RegisteredProperty | Default: ...

    def get(self, name: str, default: object = None) -> object:
        prop = self._get(name)
        return prop if prop is not None else default

    def update(self, mapping: Mapping[str, type[RegisteredProperty]]) -> None:
        self._registry.update(mapping)

    def implementing[Capability](self, *mixins: type[Capability]) -> Iterator[Capability]:
        for name, cls in self._registry.items():
            if issubclass(cls, mixins):
                yield cast("Capability", self[name])


class Entity:
    """Base class for all persistent entities.

    Subclasses set ``entity_kind`` and override ``_get_properties()`` to
    register their Property classes. Properties are accessed via attribute
    or dict syntax on ``self.properties``, and ``__getattr__``/``__setattr__``
    delegate to property values for convenience (e.g. ``entity.name``).

    Provides DB persistence (``save``/``delete``), cache output (``to_cache``),
    AI context (``to_ai``), filter indexing (``to_filter_index``), detail
    serialization (``details``), and permission checking (``allowed``).
    """

    if TYPE_CHECKING:
        # Values exposed by the common entity property registry.
        @property
        def name(self) -> str | None: ...

        @name.setter
        def name[Part](self, value: str | list[Part] | None) -> None: ...

        @property
        def hash(self) -> str: ...

        kind: str
        @property
        def modified(self) -> datetime | None: ...

        @modified.setter
        def modified(self, value: datetime | None) -> None: ...

        created: datetime | None
        active: bool
        requires: list[str]
        _form_attempt_assets: list[dict[str, object]] | None

    entity_kind: str
    _properties: EntityProperties | None = None
    _related_keys: set[datastore.Key] | None = None
    _relations: list[mixins.RelatedEntityMixin | mixins.RelatedEntityListMixin] | None = None
    _mutation_intents: list[MutationIntent] | None = None
    _processes: dict[str, dict[str, object]] | None = None
    _to_cache: dict[str, object] | None = None
    _details: dict[str, object] | None = None
    _reference_details: dict[str, object] | None = None
    _readonly: bool | None = None
    _key: datastore.Key | None = None
    _db: datastore.Entity | dict[str, object] | None = None
    _state = None
    retired_fields = frozenset()

    def __init__(
        self, *args: database_get.Identifier, temporary: bool | None = None,
        testing: bool | None = None, parent: database_get.Identifier = None, **kwargs: object,
    ) -> None:
        if not getattr(type(self), "entity_kind", None):
            raise NotImplementedError(f"{type(self).__name__} requires entity_kind")
        identifier = args[0] if args and args[0] is not None else None
        self._db = identifier if isinstance(identifier, datastore.Entity) else {}

        if identifier is not None:
            self._key = database_get.datastore_key(identifier)
        elif not temporary and not testing:
            self._key = database_utility.create_key(self.entity_kind, parent)

        self._temporary = temporary
        self._testing = testing

    def invalidate_projections(self) -> None:
        self._details = None
        self._reference_details = None
        self._to_cache = None

    @property
    def exclude_from_index(self) -> frozenset[str]:
        return frozenset()

    def _get_properties(self) -> EntityProperties:
        properties = {
            "name": common_entity.Name,
            "created": common_entity.Created,
            "modified": common_entity.Modified,
            "kind": common_entity.Kind,
            "requires": common_entity.Requires,
            "hash": common_entity.Hash,
            "active": common_entity.Active,
        }
        return EntityProperties(self, properties)

    @property
    def sync_ids(self) -> dict[str, dict[str, str | None]]:
        return {}

    @property
    def temporary(self) -> bool | None:
        return self._temporary

    @property
    def fingerprint(self) -> str:
        modified = self.modified or datetime.now(UTC)
        return base_fingerprint(modified)

    @property
    def properties(self) -> EntityProperties:
        if self._properties is not None:
            return self._properties

        properties = self._get_properties()
        super().__setattr__("_properties", properties)
        return properties

    def __getattr__(self, name: str) -> object:
        if name.startswith("_"):
            raise AttributeError(f"Property {name} not found")
        prop = self.properties.get(name)
        if prop is None:
            raise AttributeError(f"Property {name} not found")
        # Process sections intentionally raise their own PropertyError for an unknown value.
        return getattr(prop, "value")  # noqa: B009

    def __setattr__(self, name: str, value: object) -> None:
        if name.startswith("_"):
            super().__setattr__(name, value)
            return
        prop = self.properties.get(name)
        if prop is None:
            super().__setattr__(name, value)
            return
        # Registered fields have heterogeneous writers, including read-only descriptors.
        setattr(prop, "value", value)  # noqa: B010

    @property
    def readonly(self) -> bool:
        if self._readonly is None:
            self._readonly = not self.allowed(Action.EDIT)
        return self._readonly

    def column(self, field_id: str) -> RegisteredProperty | None:
        """Get a property or submission field by ID for table column display."""
        if field_id in self.properties:
            return self.properties[field_id]

        if isinstance(self, mixins.SubmitterMixin):
            submission = self.properties.get("submission")
            if submission is None:
                raise AttributeError("Property submission not found")
            return submission.column(field_id)

        raise PropertyError(
            f"Column {field_id!r} not found on {self.entity_kind}",
            entity=self,
        )

    @property
    def relations(self) -> list[mixins.RelatedEntityMixin | mixins.RelatedEntityListMixin]:
        if self._relations is not None:
            return self._relations

        self._relations = list(
            self.properties.implementing(
                mixins.RelatedEntityMixin, mixins.RelatedEntityListMixin
            )
        )
        return self._relations

    @property
    def related_keys(self) -> set[datastore.Key]:
        if self._related_keys is not None:
            return self._related_keys

        self._related_keys = {k for r in self.relations for k in r.keys if k}
        return self._related_keys

    @property
    def related_entities(self) -> dict[datastore.Key, Entity]:
        loaded = {}
        for relation in self.relations:
            loaded.update(relation.attached_entities)
        return loaded

    def attach(self, key_map: Mapping[datastore.Key, Entity], *, resolved_keys: Iterable[datastore.Key] | None = None) -> None:
        if resolved_keys is None:
            for relation in self.relations:
                relation.attach(key_map)
            return

        resolved_set = (
            resolved_keys
            if isinstance(resolved_keys, (set, frozenset))
            else set(resolved_keys)
        )
        for relation in self.relations:
            keys = [key for key in relation.keys if key]
            if not keys or all(key in key_map or key in resolved_set for key in keys):
                relation.attach(key_map)

    @property
    def details(self) -> dict[str, object]:
        if self._details is not None:
            return self._details

        details: dict[str, object] = {}
        for p in self.properties.implementing(mixins.DetailsMixin):
            value = p.details_value
            if value and p.details_key:
                details[p.details_key] = value
        details["id"] = (
            cast("Page", self.page).urlsafe_key
            if getattr(self, "entity_kind", None) == "user"
            else self.urlsafe_key
        )

        self._details = details
        return self._details

    @property
    def reference_details(self) -> dict[str, object]:
        """Return a non-recursive display projection for an entity reference."""
        if self._reference_details is not None:
            return dict(self._reference_details)

        details: dict[str, object] = {}
        relation_types = (mixins.RelatedEntityMixin, mixins.RelatedEntityListMixin)
        for name, cls in self.properties._registry.items():
            if (
                name == "requires"
                or not issubclass(cls, mixins.DetailsMixin)
                or issubclass(cls, relation_types)
            ):
                continue
            prop = cast("mixins.DetailsMixin", self.properties[name])
            if prop.id == "requires":
                continue
            value = prop.details_value
            if value and prop.details_key:
                details[prop.details_key] = value

        if getattr(self, "entity_kind", None) == "user":
            # The user registry installs UserPage under this name.
            page = cast("UserPage | None", self.properties.get("page"))
            details["id"] = database_get.urlsafe_key(page.key) if page else None
        else:
            details["id"] = self.urlsafe_key
        self._reference_details = details
        return dict(details)

    @property
    def to_cache(self) -> dict[str, object]:
        if self.reserved or not self.hash:
            self._to_cache = {}
            return self._to_cache
        elif self._to_cache is not None:
            return self._to_cache

        cache: dict[str, object] = {
            p.cache_key: value
            for p in self.properties.implementing(mixins.CacheMixin)
            if isinstance(value := p.cache_value, str)
        }
        cache.update(restriction_fields(getattr(self, "restricted_to", {})))

        details = self.details
        cache["id"] = details["id"]
        cache["details_key"] = self.hash
        parent = details.get("parent")
        if isinstance(parent, dict) and parent.get("hash"):
            cache["parent_key"] = parent["hash"]

        if submission := self.properties.get("submission"):
            cache.update(submission.search_value)

        self._to_cache = cache
        return cache

    def to_ai(self, user: FieldUser = None, *, include_document: bool = True) -> dict[str, object]:
        user = current_context_user(user)
        if not user or not getattr(user, "is_authenticated", False):
            raise PermissionError("user must be authenticated")

        values: dict[str, object] = {}
        for p in self.properties.implementing(mixins.AIMixin):
            if not include_document and p.id == "document":
                continue
            p.user = user
            # Every AI field in the entity registry supplies a string key.
            values[cast(str, p.ai_key)] = p.ai_value

        if submission_field := self.properties.get("submission"):
            submission_field.user = user
            submission = submission_field.ai_value
            if submission:
                values.update(submission)

        values["permissions"] = {
            "can_view": self.allowed(Action.VIEW, user=user),
            "can_edit": self.allowed(Action.EDIT, user=user),
            "can_create": self.allowed(Action.CREATE, user=user),
        }
        if hasattr(self, "url"):
            values["url"] = self._ai_url()

        return {k: v for k, v in values.items() if v is not None}

    def _ai_url(self):
        """Return the browser URL; hash references are separate tool arguments."""
        return self.url

    def to_filter_index(self, user: FieldUser = None) -> dict[str, object]:
        values: dict[str, object] = {"id": self.urlsafe_key}

        for p in self.properties.implementing(mixins.FilterMixin):
            values[p.filter_key] = p.filter_value

        if submission := self.properties.get("submission"):
            values.update(
                {
                    key: value
                    for key, value in submission.filter_value.items()
                    if value is not None
                }
            )

        return {k: v for k, v in values.items() if v is not None}

    @property
    def reserved(self) -> bool:
        return cast(bool, self.db.get("reserved", False))

    def restricted_access(self, user: FieldUser) -> bool:
        if not user or not user.is_authenticated:
            return True
        elif getattr(user, "is_admin", False) or (
            not isinstance(user, Entity) and getattr(user, "is_owner", False)
        ):
            return False

        restrictions = getattr(self, "restricted_to", {})
        if restrictions:
            belongs_to = user.properties.restrictions.belongs_to
            if belongs_to is Restriction.BELONGS_TO_ALL:
                return False
            if belongs_to is Restriction.BELONGS_TO_NONE:
                return True
            return any(
                "admin" in groups or not set(groups).intersection(belongs_to)
                for groups in restrictions.values()
            )

        return False

    def allowed(self, action: Action, user: FieldUser = None) -> bool:
        user = current_context_user(user)

        if self.restricted_access(user):
            return False

        return bool(user and user.has_permission(self, action))

    @property
    def key(self) -> datastore.Key | None:
        if self._db and not self._key:
            if not isinstance(self._db, _KeyedRecord):
                raise AttributeError(f"{type(self._db).__name__!r} object has no attribute 'key'")
            self._key = self._db.key

        return self._key

    @property
    def urlsafe_key(self) -> str:
        if not self.key:
            raise RuntimeError("no key assigned")

        cached = getattr(self, "_urlsafe_key", None)
        if cached:
            return cached

        self._urlsafe_key = database_get.urlsafe_key(self.key)
        return self._urlsafe_key

    @property
    def db(self) -> datastore.Entity | dict[str, object]:
        if self._db is not None and (self._db or self._temporary or self._testing):
            return self._db

        if not self.key:
            raise RuntimeError("no key assigned")

        self._db = database_get.entity(self.key)

        if not self._db:
            self._db = database_utility.create_entity(self.key)

        return self._db

    def add_mutation_intents(self, *intents: MutationIntent) -> None:
        if self._mutation_intents is None:
            self._mutation_intents = []

        existing = {
            (
                intent.intent,
                getattr(intent.entity, "key", None),
                intent.property_mask,
                intent.property_updates,
                intent.cache_key,
                intent.cache_kind,
                intent.path,
                intent.visibility,
                intent.reason,
            )
            for intent in self._mutation_intents
        }
        for intent in intents:
            if not isinstance(intent, MutationIntent):
                raise TypeError("Entity mutation intents must be MutationIntent values")
            if (
                intent.entity is not None
                and getattr(intent.entity, "key", None) is None
            ):
                raise ValueError("Mutation intent entities must have a key")
            signature = (
                intent.intent,
                getattr(intent.entity, "key", None),
                intent.property_mask,
                intent.property_updates,
                intent.cache_key,
                intent.cache_kind,
                intent.path,
                intent.visibility,
                intent.reason,
            )
            if signature not in existing:
                self._mutation_intents.append(intent)
                existing.add(signature)

    @property
    def mutation_intents(self) -> list[MutationIntent]:
        if self._mutation_intents is None:
            self._mutation_intents = []
        return self._mutation_intents

    def get_process(self, process_id: str) -> dict[str, object]:
        if process_id in self.processes:
            return self.processes[process_id]
        elif process_id in self.db:
            raw = self.db.get(process_id, "{}")
            if not isinstance(raw, (str, bytes, bytearray)):
                raise TypeError(f"Stored process {process_id!r} must contain JSON")
            self.processes[process_id] = json.loads(raw)
            return self.processes[process_id]
        else:
            return self.processes.setdefault(process_id, {})

    @property
    def processes(self) -> dict[str, dict[str, object]]:
        if self._processes is None:
            self._processes = {}
        return self._processes

    def save(self, *args: Entity) -> MutationOutcome | None:
        if self._testing:
            return

        return Entities.save(self, *args)
