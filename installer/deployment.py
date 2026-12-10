from __future__ import annotations

from typing import TYPE_CHECKING

from config.deployment import (
    apply_deployment_settings as apply_deployment_settings,
    normalize_deployment_settings as normalize_deployment_settings,
)

if TYPE_CHECKING:
    from google.cloud.datastore import Entity


def get_deployment_settings() -> Entity | None:
    from installer.utils import _get_site_settings

    return _get_site_settings("deployment", label="deployment", fallback_label="app.yaml")
