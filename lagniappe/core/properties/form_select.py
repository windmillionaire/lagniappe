from collections.abc import Iterable
from enum import Enum
from typing import TYPE_CHECKING, cast

from thefuzz import process

from ..definitions import FieldType, FilterOptions, Ordering
from ..exceptions import ValidationError
from ..mixins import AIMixin, ColumnMixin, FilterMixin
from .base_schema import SchemaProperty, SchemaSource

if TYPE_CHECKING:
    from ..entities.condition import Condition
    from ..entities.entity import Entity


class CategoricalElement(ColumnMixin, AIMixin, FilterMixin, SchemaProperty[str | list[str]]):
    """Base class for fields with a fixed set of choices (select, radio).

    Maps between internal option values and display labels. Supports
    fuzzy matching on import and separator-based splitting for multi-value
    columns.

    Set:
        value (str | list): Selected option value(s). Lists are collapsed
            to a single value when ``multiple`` is False.

    Get:
        value (str | list): Selected option value(s).
        column_value (dict): {label: value} for display.
        sort_value (dict): {value: label} for categorical ordering.
        ai_value (str | list): Option label(s) for AI context.
        choices (dict): {value: label} from the schema options.
    """

    def __init__(
        self, *args: SchemaSource, entity: Entity | None = None, **kwargs: object
    ) -> None:
        super().__init__(*args, entity=entity, **kwargs)
        self._separator: str | None = None
        self._fuzzy_match: bool | None = None

    @property
    def separator(self) -> str | None:
        return self._separator

    @separator.setter
    def separator(self, value: str | None) -> None:
        self._separator = value

    @property
    def fuzzy_match(self) -> bool | None:
        return self._fuzzy_match

    @fuzzy_match.setter
    def fuzzy_match(self, value: bool | None) -> None:
        self._fuzzy_match = value

    @property
    def value(self) -> str | list[str] | None:
        return super().value

    @value.setter
    def value(self, value: str | list[str] | None) -> None:
        if isinstance(value, list) and len(value) > 0 and not self.multiple:
            value = value[0]
        elif isinstance(value, str) and self.multiple:
            value = [value]
        self._value = value

    # Column Attributes
    _ordering = Ordering.CATEGORICAL
    _editable = True

    # Form Attributes
    def validate_submission(self, value: object) -> None:
        """Validate browser-submitted option value(s) against schema choices."""
        if value in (None, "", []):
            self._value = None
            return

        if self.multiple:
            raw_values = [value] if isinstance(value, str) else value
            if not isinstance(raw_values, list):
                raise ValidationError(f"Invalid option for '{self.label}'.")
            normalized: list[str] = []
            seen: set[str] = set()
            for item in raw_values:
                if item in (None, ""):
                    continue
                if not isinstance(item, str) or item not in self.choices:
                    raise ValidationError(f"Invalid option for '{self.label}'.")
                if item not in seen:
                    seen.add(item)
                    normalized.append(item)
            self.value = normalized or None
            return

        if isinstance(value, list):
            filtered = [item for item in value if item not in (None, "")]
            if not filtered:
                self._value = None
                return
            if len(filtered) != 1:
                raise ValidationError(f"Invalid option for '{self.label}'.")
            value = filtered[0]

        if not isinstance(value, str) or value not in self.choices:
            raise ValidationError(f"Invalid option for '{self.label}'.")
        self.value = value

    @property
    def sort_value(self) -> dict[str, str] | None:
        if not self.value:
            return None
        elif isinstance(self.value, list):
            return {v: self.choices[v] for v in self.value if v in self.choices}
        elif self.value in self.choices:
            return {self.value: self.choices[self.value]}
        else:
            return None

    @property
    def column_value(self) -> dict[str, str] | None:
        if not self.value:
            return None
        elif isinstance(self.value, list):
            return {self.choices[v]: v for v in self.value if v in self.choices}
        else:
            return (
                {self.choices[self.value]: self.value}
                if self.value in self.choices
                else None
            )

    # Ingress Attributes
    def _match_value(self, value: object) -> str | None:
        if not value:
            return None

        matched = value
        if self.fuzzy_match and self.choices:
            result = process.extractOne(value, self.choices.values())
            if not result:
                self.warnings.append(
                    f"No match found for value '{value}' in column '{self.label}'"
                )
            elif result[1] < 70:
                self.warnings.append(
                    f"No match found for value '{value}' in column '{self.label}' (Closest match: '{result[0]}')"
                )
            elif result[1] < 90:
                self.warnings.append(
                    f"Weak match found for value '{value}' in column '{self.label}': '{result[0]}'"
                )
                matched = result[0]
            else:
                matched = result[0]

        match_value = next((k for k, v in self.choices.items() if v == matched), None)
        return match_value

    def _split_import_value(self, value: str) -> list[str]:
        if self.separator == "__none__":
            return [value]
        if self.separator:
            return [v for v in value.split(self.separator)]
        if not self.multiple:
            return [value]
        stripped = value.strip()
        if stripped in self.choices.values():
            return [stripped]
        for delimiter in (";", "|", ","):
            if delimiter in value:
                return [v for v in value.split(delimiter)]
        return [value]

    def validate_import(self, values: object) -> None:  # ty: ignore[lost-keyword-for-regular-parameter] -- existing CSV keyword is plural.
        if not values:
            self.value = None
            return

        matched = []

        for value in cast(Iterable[str], values):
            for v in self._split_import_value(value):
                matched.append(self._match_value(v.strip()))

        if self.multiple:
            self.value = [s for s in matched if s]
        elif matched:
            self.value = max(matched, key=matched.count)
        else:
            self.value = None

    # AI Attributes
    def validate_ai(self, value: object) -> None:
        values = value if isinstance(value, list) else [value]
        matches = [v for v in values if isinstance(v, str) and v in self.choices]
        if not matches:
            matches = [k for k, v in self.choices.items() if v in values]
        self.value = matches

    @property
    def ai_value(self) -> str | list[str] | None:
        if isinstance(self.value, list):
            return [self.choices[v] for v in self.value]
        elif self.value:
            return self.choices[self.value]

        return None

    # Filter Attributes
    _placeholder = "select options..."
    _is_categorical = True

    @property
    def choices(self) -> dict[str, str]:  # ty: ignore[incompatible-property-override] -- derived from the form schema and read-only.
        choices = getattr(self, "_choices", None)
        if choices:
            return choices

        options = cast(list[dict[str, str]], self.get("options", []))
        self._choices = {o["value"]: o["label"] for o in options}
        return self._choices

    @property
    def field_options(self) -> type[Enum]:
        return FilterOptions.LIST.value

    @property
    def field_type(self) -> FieldType:  # ty: ignore[incompatible-property-override] -- derived from the form schema and read-only.
        return FieldType.LIST if self.multiple else FieldType.STRING

    def filter_details(self, condition: Condition) -> dict[str, object]:
        """Return display details with option labels."""
        details = super().filter_details(condition)
        labels = [self.choices.get(v, v) if isinstance(v, str) else v for v in condition.value_list]
        if len(labels) > 1:
            details["text"] = "is any of"
            details["or"] = labels
        elif len(labels) == 1:
            details["text"] = "is"
            details["value"] = labels[0]
        return details


class Radio(CategoricalElement):
    """Single-select radio button field. Always stores one value."""

    _icon = "radio"


class Select(CategoricalElement):
    """Dropdown select field. Supports single or multi-select via ``multiple``."""

    _icon = "select"
