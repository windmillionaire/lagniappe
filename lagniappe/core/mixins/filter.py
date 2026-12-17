from enum import Enum
from typing import TYPE_CHECKING

from ..definitions.filters import FieldType
from .field_host import FieldHost

if TYPE_CHECKING:
    from ..entities.condition import Condition

class FilterMixin(FieldHost):
    """Adds filter indexing. Collected by Entity.to_filter_index().

    The filter cache stores {filter_key: filter_value} per entity.
    FilterExpression queries the cache using JSONPath on filter_key.
    filter_key and filter_value must be consistent between the index,
    query conditions, and frontend form inputs.

    Provides:
        filter_key (str): Cache index key (default: self.id).
        filter_value: Value stored and compared (default: self.value).
        filter_label (str): Display label (default: self.label).
        filter_kind (str): Kind for UI theming (default: self._kind; or
            assigned/inherited kind when ``_inherit_filter_kind`` is True).
        field_type (FieldType): Data type for query building.
        field_options: Available comparators for this field type.
        is_entity_valued (bool): Whether values are entity hashes.

    Override:
        _field_type (FieldType): Required. Data type for the filter cache.
        _field_options (FilterOptions): Comparator options for the UI.
        _filter_key (str): Custom cache key (default: self.id).
        _inherit_filter_kind (bool): True to inherit container ``filter_kind``.
        _is_entity_valued (bool): True if filter values are entity hashes.
        _default (str): Default comparator name.
    """

    _inherit_filter_kind: bool = False
    _filter_kind: str | None = None
    _kind: str | None
    _field_type: FieldType
    _field_options: type[Enum] | None

    @property
    def filter_key(self) -> str:
        return getattr(self, "_filter_key", self.id)

    @filter_key.setter
    def filter_key(self, value: str) -> None:
        self._filter_key = value

    @property
    def filter_value(self) -> object:
        return self.value

    @property
    def filter_label(self) -> str | None:
        return self.label

    @property
    def filter_kind(self) -> str | None:
        if self._inherit_filter_kind:
            return self._filter_kind or self.kind
        return self._kind

    @filter_kind.setter
    def filter_kind(self, value: str | None) -> None:
        if self._inherit_filter_kind:
            self._filter_kind = value

    @property
    def default(self) -> str | None:
        return getattr(self, "_default", None)

    @property
    def field_type(self) -> FieldType:
        if not hasattr(self, "_field_type"):
            raise NotImplementedError(f"{self.__class__.__name__} requires _field_type")
        return self._field_type

    @field_type.setter
    def field_type(self, value: FieldType) -> None:
        self._field_type = value

    @property
    def field_options(self) -> type[Enum] | None:
        return getattr(self, "_field_options", None)

    def set_field_options(self, value: type[Enum] | None) -> None:
        self._field_options = value

    @property
    def index(self) -> str | None:
        return getattr(self, "_index", None)

    @property
    def placeholder(self) -> str | None:
        return getattr(self, "_placeholder", None)

    @property
    def choices(self) -> dict[str, str] | None:
        return getattr(self, "_choices", None)

    @choices.setter
    def choices(self, value: dict[str, str] | None) -> None:
        self._choices = value

    def filter_details(self, condition: Condition) -> dict[str, object]:
        """Build display details dict for a filter condition.

        Subclasses override to add type-specific keys (or, entity, etc.).
        Returns {field, type, text, status, value}.
        """
        comparator = condition.comparator.name
        options = self.field_options
        value = condition.value

        details = {
            "field": self,
            "type": self.field_type.value,
            "text": options[comparator].value
            if options is not None and hasattr(options, comparator)
            else None,
            "status": comparator,
            "value": value,
        }

        if self.entity.kind == "form":
            # details["form"] = self.entity.name
            details["kind"] = "form"
        elif self.entity.kind == "category":
            details["kind"] = "page"
        elif self.entity.kind == "project":
            details["kind"] = "task"

        return details
