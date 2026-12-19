"""Per-user notification email delivery modes and category toggles."""

from collections.abc import Mapping
from enum import Enum


class NotificationEmailMode(Enum):
    """Stored names for notification email preferences."""

    NONE = "none"
    IMMEDIATE = "immediate"
    DAILY = "daily"

    @classmethod
    def name_for(cls, value: object) -> str:
        """Normalize an enum or exact stored/form name."""
        if isinstance(value, cls):
            return value.name
        if isinstance(value, str):
            name = value.strip().upper()
            if name in cls.__members__:
                return name
        raise ValueError(
            "Notification email preference must be NONE, IMMEDIATE, or DAILY."
        )


class NotificationEmailCategory(Enum):
    """Per-category opt-out keys for notification email delivery."""

    COLLABORATION = "collaboration"
    TASKS = "tasks"
    AI = "ai"


ALL_NOTIFICATION_EMAIL_CATEGORIES: tuple[str, ...] = tuple(
    category.value for category in NotificationEmailCategory
)

_TRUTHY_CATEGORY_VALUES = {True, "true", "True", "1", "on", "yes"}


def default_notification_email_categories() -> dict[str, bool]:
    """Return the default all-enabled notification email category map."""
    return {key: True for key in ALL_NOTIFICATION_EMAIL_CATEGORIES}


def normalize_notification_email_categories(value: object) -> dict[str, bool]:
    """Normalize a stored or submitted category preference mapping."""
    result = default_notification_email_categories()
    if not isinstance(value, Mapping):
        return result
    for key in ALL_NOTIFICATION_EMAIL_CATEGORIES:
        if key in value:
            raw = value[key]
            result[key] = raw in _TRUTHY_CATEGORY_VALUES
    return result
