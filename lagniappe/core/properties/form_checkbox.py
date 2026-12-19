from ..definitions import FieldType, FilterOptions, Ordering
from ..exceptions import ValidationError
from ..mixins import AIMixin, ColumnMixin, FilterMixin
from .base_schema import SchemaProperty


class Checkbox(ColumnMixin, AIMixin, FilterMixin, SchemaProperty[bool]):
    """Boolean checkbox field.

    On import, accepts truthy strings ("true", "1", "yes", "y") and
    falsy strings ("false", "0", "no", "n").

    Set:
        value (bool | None): Checked state.

    Get:
        value (bool): True if checked, False otherwise.
        filter_value (bool): True/False (never None).
        ai_value (bool): Same as filter_value; unset answers remain absent.
        db_value (bool): Same as filter_value.
    """

    # Property Attributes
    _label = "Checkbox"
    _icon = "checkbox"

    @property
    def value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(super().value)

    @value.setter
    def value(self, value: object) -> None:
        if value is None:
            self.unset()
        else:
            self._value = bool(value)

    def validate_submission(self, value: object) -> None:
        self.value = bool(value)

    def validate_ai(self, value: object) -> None:
        self.value = bool(value)

    # Filter Attributes
    _field_type = FieldType.BOOLEAN
    _field_options = FilterOptions.CHECKBOX.value
    _default = "IS_TRUE"

    # Column Attributes
    _ordering = Ordering.BOOLEAN
    _editable = True

    @property
    def sort_value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(self.value)

    @property
    def column_value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(self.value)

    # Ingress Attributes
    def validate_import(self, value: object) -> None:
        try:
            if isinstance(value, (list, tuple)):
                raw = value[0] if value else None
            else:
                raw = value
            if isinstance(raw, bool):
                self.value = raw
            elif raw not in (None, ""):
                text = str(raw).lower().strip()
                if text in {"false", "0", "no", "n", "off"}:
                    self.value = False
                elif text:
                    self.value = True
                else:
                    self.value = False
            else:
                self.value = False
        except ValidationError as e:
            self.errors.append(e)
        except (ValueError, TypeError):
            self.errors.append(
                f"Invalid boolean value '{value}' in column '({self.label})'"
            )

    # AI Attributes
    @property
    def ai_value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(self.value)

    @property
    def filter_value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(self.value)

    @property
    def db_value(self) -> bool | None:
        if not self.is_set:
            return None
        return bool(self.value)

    @db_value.setter
    def db_value(self, value: object) -> None:
        if isinstance(value, bool):
            self.value = value
        else:
            self.unset()
