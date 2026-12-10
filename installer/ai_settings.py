from __future__ import annotations

from typing import TYPE_CHECKING

from config.ai_settings import (
    apply_ai_settings as apply_ai_settings,
    normalize_ai_settings as normalize_ai_settings,
)

if TYPE_CHECKING:
    from google.cloud.datastore import Entity


def get_ai_settings() -> Entity | None:
    from installer.utils import _get_site_settings

    return _get_site_settings("ai", label="AI", fallback_label="AI model")
