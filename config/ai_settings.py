"""Validation and application helpers for AI model settings."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .ai_models import ModelOptions



AI_SETTING_KEYS = ("AI_MODEL", "AI_UTILITY_MODEL", "AI_IMAGE_MODEL", "AI_LOCATION")
AI_PERSISTED_SETTING_KEYS = (*AI_SETTING_KEYS, "AI_AUTO_EXECUTE")


def _parse_auto_execute(value: object, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off", ""}:
            return False
    AISettingsError = _ai_settings_error_class()
    raise AISettingsError("Automatic plan execution setting must be a boolean.")


class ConfigAISettingsError(ValueError):
    """Raised when AI settings cannot be applied safely."""


def _ai_settings_error_class():
    try:
        from lagniappe.core.exceptions import AISettingsError

        return AISettingsError
    except Exception:
        return ConfigAISettingsError


def _default_settings(current_settings=None):
    from config import constants

    current_settings = current_settings or {}
    return {
        "AI_MODEL": current_settings.get("AI_MODEL", constants.DEFAULT_AI_MODEL),
        "AI_UTILITY_MODEL": current_settings.get(
            "AI_UTILITY_MODEL",
            constants.DEFAULT_UTILITY_AI_MODEL,
        ),
        "AI_IMAGE_MODEL": current_settings.get(
            "AI_IMAGE_MODEL",
            constants.DEFAULT_AI_IMAGE_MODEL,
        ),
        "AI_LOCATION": current_settings.get("AI_LOCATION", constants.DEFAULT_AI_LOCATION),
    }


def _validate_model(value, kind, model_options, current_value, label):
    from config.ai_models import known_model_ids

    AISettingsError = _ai_settings_error_class()
    valid_ids = known_model_ids(model_options, kind=kind)
    if value not in valid_ids and value != current_value:
        raise AISettingsError(f"{label} must be one of the available {kind} models.")


def normalize_ai_settings(
    ai_settings: Mapping[str, object] | None = None,
    current_settings: Mapping[str, object] | None = None,
    model_options: ModelOptions | None = None,
) -> dict[str, object]:
    """Return canonical AI settings after validating model names and location."""
    from config import constants
    from config.ai_models import discover_model_options

    AISettingsError = _ai_settings_error_class()
    defaults = _default_settings(current_settings)
    incoming = dict(ai_settings or {})
    values: dict[str, object] = {
        key: str(incoming.get(key, defaults[key]) or defaults[key]).strip()
        for key in AI_SETTING_KEYS
    }
    default_auto_execute = bool((current_settings or {}).get("AI_AUTO_EXECUTE", False))
    if "AI_AUTO_EXECUTE" in incoming:
        values["AI_AUTO_EXECUTE"] = _parse_auto_execute(
            incoming.get("AI_AUTO_EXECUTE"),
            default=default_auto_execute,
        )
    elif default_auto_execute:
        values["AI_AUTO_EXECUTE"] = True

    if values["AI_LOCATION"] != constants.DEFAULT_AI_LOCATION:
        raise AISettingsError("AI endpoint must be global.")

    if model_options is None:
        model_options = discover_model_options(current_settings=defaults, use_cache=False)

    _validate_model(
        values["AI_MODEL"],
        "text",
        model_options,
        defaults["AI_MODEL"],
        "Primary model",
    )
    _validate_model(
        values["AI_UTILITY_MODEL"],
        "text",
        model_options,
        defaults["AI_UTILITY_MODEL"],
        "Utility model",
    )
    _validate_model(
        values["AI_IMAGE_MODEL"],
        "image",
        model_options,
        defaults["AI_IMAGE_MODEL"],
        "Image model",
    )

    return values


def apply_ai_settings(
    app_settings: MutableMapping[str, object] | None = None,
    updated_settings: Mapping[str, object] | None = None,
) -> MutableMapping[str, object]:
    """Apply canonical AI settings to SETTINGS.APP or the provided mapping."""
    try:
        from config import SETTINGS
    except ImportError:
        SETTINGS = None

    if updated_settings is None and app_settings is None:
        if SETTINGS is None:
            raise RuntimeError("SETTINGS is required when app settings are not provided.")
        target = SETTINGS.APP
        settings = target
    elif updated_settings is None:
        target = SETTINGS.APP if SETTINGS is not None else app_settings
        settings = app_settings
    else:
        if app_settings is not None:
            target = app_settings
        elif SETTINGS is not None:
            target = SETTINGS.APP
        else:
            raise RuntimeError("SETTINGS is required when app settings are not provided.")
        settings = updated_settings

    if target is None:
        raise RuntimeError("SETTINGS is required when app settings are not provided.")
    current_settings = settings if settings is not target else target
    normalized = normalize_ai_settings(settings, current_settings=current_settings)
    target.update(normalized)
    return target


def normalize_auto_execute_setting(
    incoming: Mapping[str, object] | None,
    *,
    current_settings: Mapping[str, object] | None = None,
) -> bool:
    """Validate and return the live AI_AUTO_EXECUTE flag without touching model discovery."""
    default_auto_execute = bool((current_settings or {}).get("AI_AUTO_EXECUTE", False))
    if not incoming or "AI_AUTO_EXECUTE" not in incoming:
        return default_auto_execute
    return _parse_auto_execute(
        incoming.get("AI_AUTO_EXECUTE"),
        default=default_auto_execute,
    )


def normalize_ai_features(settings: Mapping[str, object]) -> dict[str, bool]:
    """Preserve existing installations while keeping built-in and external switches independent."""
    enabled = settings.get("AI_ENABLED", True)
    default_external = bool(settings.get("MCP_RESOURCE")) if enabled is False else True
    external = settings.get("EXTERNAL_AI_ENABLED", default_external)
    if not isinstance(enabled, bool) or not isinstance(external, bool):
        raise ConfigAISettingsError("AI feature switches must be booleans.")
    return {"AI_ENABLED": enabled, "EXTERNAL_AI_ENABLED": external}


def external_api_enabled(config: object) -> bool:
    """Return True when external API keys, /api/v1, and Remote MCP are enabled."""
    return bool(getattr(config, "EXTERNAL_AI_ENABLED", False))


def plan_execution_surface_enabled(config: object) -> bool:
    """Return True when either built-in AI or External API/MCP plans are enabled."""
    return bool(
        getattr(config, "AI_ENABLED", False)
        or getattr(config, "EXTERNAL_AI_ENABLED", False)
    )
