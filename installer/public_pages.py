"""Read public-page settings saved by the deployed application."""

from __future__ import annotations

from typing import TYPE_CHECKING

from config.public_pages import (
    apply_public_page_settings as apply_public_page_settings,
    normalize_public_page_settings as normalize_public_page_settings,
)

if TYPE_CHECKING:
    from google.cloud.datastore import Entity


def get_public_page_settings() -> Entity | None:
    from installer.utils import _get_site_settings

    return _get_site_settings(
        "public_pages",
        label="public-page",
        fallback_label="public-page",
    )
