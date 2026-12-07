import json
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from ..entities.entity import Entity

from .base_property import Property


class DBProperty[Value = object, Owner: Entity = "Entity", Write = Value | None](Property[Value, Owner, Write]):
    """Property that persists its value in entity.db.

    Reads from entity.db on first access and writes back on set.
    Set ``json = True`` on a subclass to auto-serialize/deserialize.
    Override ``db_key`` to store under a different key than ``self.id``.

    Set:
        value (any): Stored in entity.db[db_key]. JSON-encoded if ``json = True``.

    Get:
        value (any): Loaded from entity.db[db_key]. JSON-decoded if ``json = True``.
    """

    _blank_values = (None, [], {})

    @property
    def value(self) -> Value | None:
        return self._read_db_value()

    def _read_db_value(self) -> Value | None:
        if self.is_set:
            return cast("Value | None", self._value)

        if self.db_key not in self.entity.db:
            return None

        value = self.entity.db.get(self.db_key)
        if isinstance(value, str) and getattr(self, "json", False):
            value = json.loads(value)

        if value in self._blank_values:
            return None

        self._value = value

        # A concrete property supplies the stored value type for its db_key.
        return cast("Value", self._value)

    @value.setter
    def value(self, value: Write) -> None:
        self._write_db_value(value)

    def _write_db_value(self, value: Value | Write | None) -> None:
        if value in self._blank_values:
            self.entity.db.pop(self.db_key, None)
            self.unset()
        elif getattr(self, "json", False):
            self._value = value
            self.entity.db[self.db_key] = json.dumps(value)
        else:
            self._value = value
            self.entity.db[self.db_key] = value

        if hasattr(self.entity, "_details"):
            self.entity._details = None
        if hasattr(self.entity, "_reference_details"):
            self.entity._reference_details = None
        if hasattr(self.entity, "_to_cache"):
            self.entity._to_cache = None

    @property
    def db_key(self) -> str:
        return self.id
