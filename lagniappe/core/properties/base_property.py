from typing import TYPE_CHECKING, Protocol, cast
from weakref import WeakSet

from ..exceptions import PropertyError
from ..tools.auth.context import current_context_user


if TYPE_CHECKING:
    from ..entities.entity import Entity
    from ..entities.site import Site
    from ..mixins.field_host import FieldUser


class _FieldFactory[Field](Protocol):
    def __call__(self, *, entity: Entity | Site) -> Field: ...


def build_field[Field](field_type: type[Field], owner: Entity | Site) -> Field:
    """Instantiate a registered field with the owner for which it was selected."""
    return cast("_FieldFactory[Field]", field_type)(entity=owner)


UNSET = object()
_CHECKED_GETTERS: WeakSet[object] = WeakSet()


def _wrap_checked_getter(name: str, fget):
    if fget is None:
        def missing_getter(self: object) -> object:
            error = AttributeError(f"property {name!r} of {type(self).__name__!r} object has no getter")
            raise PropertyError(
                f"Error in {name!r} on property {getattr(self, '_id', None)!r}: {error}",
                entity=getattr(self, "_entity", None),
            ) from error

        _CHECKED_GETTERS.add(missing_getter)
        return missing_getter

    def checked_getter(self: object) -> object:
        try:
            return fget(self)
        except AttributeError as e:
            raise PropertyError(
                f"Error in {name!r} on property {getattr(self, '_id', None)!r}: {e}",
                entity=getattr(self, "_entity", None),
            ) from e

    checked_getter.__name__ = getattr(fget, "__name__", name)
    checked_getter.__qualname__ = getattr(fget, "__qualname__", name)
    _CHECKED_GETTERS.add(checked_getter)
    return checked_getter


def _wrap_checked_properties(cls: type) -> None:
    """Wrap property getters so descriptor AttributeError becomes PropertyError."""
    seen: set[str] = set()
    for base in cls.__mro__:
        if base is object:
            continue
        for name, attr in base.__dict__.items():
            if name in seen:
                continue
            seen.add(name)
            if type(attr) is property and (
                attr.fget is None or attr.fget not in _CHECKED_GETTERS
            ):
                setattr(
                    cls,
                    name,
                    property(
                        _wrap_checked_getter(name, attr.fget),
                        attr.fset,
                        attr.fdel,
                        attr.__doc__,
                    ),
                )


class Property[Value = object, Owner: Entity | Site = "Entity", Write = Value | None]:
    """Base property class. Most entity properties inherit from this.

    Subclasses must set _id (unique within the entity). Optionally set
    _kind (UI theming), _label (display name), and _icon (UI icon).

    Descriptor getters on subclasses and mixins are wrapped via
    ``__init_subclass__`` so descriptor-originated ``AttributeError`` is
    re-raised as ``PropertyError`` rather than silently swallowed by
    ``getattr()`` or ``__getattr__`` higher in the call chain.
    """

    _id: str | None = None
    _kind: str | None = None
    _label: str | None = None
    _icon: str | None = None
    _user: FieldUser = None
    _value: object
    _is_entity_valued = False

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        _wrap_checked_properties(cls)

    def __init__(self, *args: object, entity: Owner | None = None, **kwargs: object) -> None:
        if not self._id:
            raise NotImplementedError(f"{type(self).__name__} requires _id")
        if not entity:
            raise ValueError(f"{type(self).__name__} requires entity")
        self._entity = entity
        self._user = current_context_user(cast("FieldUser", kwargs.get("user")))

    @property
    def entity(self) -> Owner:
        return self._entity

    @entity.setter
    def entity(self, value: Owner) -> None:
        self._entity = value

    @property
    def user(self) -> FieldUser:
        return self._user

    @user.setter
    def user(self, value: FieldUser) -> None:
        self._user = value

    @property
    def id(self) -> str:
        # __init__ requires a nonempty id before exposing the property.
        return cast(str, self._id)

    @id.setter
    def id(self, value: str) -> None:
        self._id = value

    @property
    def kind(self) -> str:
        if not self._kind:
            self._kind = cast("str | None", self._entity.entity_kind)

        if not self._kind:
            raise NotImplementedError(f"{self.__class__.__name__} requires kind")
        return self._kind

    @kind.setter
    def kind(self, value: str) -> None:
        self._kind = value

    @property
    def icon(self) -> str:
        if not self._icon:
            raise NotImplementedError(f"{self.__class__.__name__} requires icon")
        return self._icon

    @icon.setter
    def icon(self, value: str) -> None:
        self._icon = value

    @property
    def label(self) -> str | None:
        return self._label

    @label.setter
    def label(self, value: str | None) -> None:
        self._label = value

    @property
    def is_set(self) -> bool:
        return getattr(self, "_value", UNSET) is not UNSET

    def unset(self) -> None:
        self._value = UNSET

    @property
    def value(self) -> Value | None:
        # The cache can also contain UNSET; is_set excludes only that sentinel.
        return cast("Value | None", self._value) if self.is_set else None

    @value.setter
    def value(self, value: Write) -> None:
        self._value = value

    @property
    def editable(self) -> bool:
        return getattr(self, "_editable", False)

    @editable.setter
    def editable(self, value: bool) -> None:
        self._editable = value

    @property
    def db_value(self) -> object:
        return self.value if self.is_set else None

    @db_value.setter
    def db_value(self, value: object) -> None:
        self._value = value

    @property
    def form_value(self) -> object:
        return self.db_value

    @property
    def is_entity_valued(self) -> bool:
        return self._is_entity_valued

    @property
    def schema(self) -> dict[str, object] | None:
        return None


# Trivial base getters that read guaranteed class/init slots cannot raise
# AttributeError; leave them unwrapped for C-level property dispatch while
# wrapping all other Property getters (and any subclass overrides).
for _safe_prop in (
    "entity",
    "user",
    "id",
    "label",
    "is_set",
    "editable",
    "is_entity_valued",
    "schema",
):
    _prop_obj = Property.__dict__[_safe_prop]
    if isinstance(_prop_obj, property) and _prop_obj.fget is not None:
        _prop_obj.fget._lp_checked_property = True  # type: ignore[attr-defined]

_wrap_checked_properties(Property)
