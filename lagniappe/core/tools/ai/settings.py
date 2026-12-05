"""Runtime resolution for application AI settings."""

from collections.abc import Mapping
import logging
from typing import Literal, TypedDict

from config import constants
from lagniappe import CONFIG

from ..database import site as site_database


LOGGER = logging.getLogger(__name__)
type ModelSetting = Literal["AI_MODEL", "AI_UTILITY_MODEL", "AI_IMAGE_MODEL", "AI_LOCATION"]


class RuntimeAISettings(TypedDict):
    AI_MODEL: str
    AI_UTILITY_MODEL: str
    AI_IMAGE_MODEL: str
    AI_LOCATION: str
    AI_AUTO_EXECUTE: bool


RUNTIME_AI_SETTING_KEYS: tuple[ModelSetting, ...] = (
    "AI_MODEL",
    "AI_UTILITY_MODEL",
    "AI_IMAGE_MODEL",
    "AI_LOCATION",
)


def auto_execute_setting(record: Mapping[str, object] | None, config: object) -> bool:
    if record is not None and "AI_AUTO_EXECUTE" in record:
        return bool(record["AI_AUTO_EXECUTE"])
    return bool(getattr(config, "AI_AUTO_EXECUTE", False))


def runtime_ai_settings(config: object = CONFIG) -> RuntimeAISettings:
    """Return live site AI settings over deployment-configured fallbacks."""
    settings: RuntimeAISettings = {
        "AI_MODEL": getattr(config, "AI_MODEL", constants.DEFAULT_AI_MODEL),
        "AI_UTILITY_MODEL": getattr(
            config,
            "AI_UTILITY_MODEL",
            constants.DEFAULT_UTILITY_AI_MODEL,
        ),
        "AI_IMAGE_MODEL": getattr(
            config,
            "AI_IMAGE_MODEL",
            constants.DEFAULT_AI_IMAGE_MODEL,
        ),
        "AI_LOCATION": getattr(
            config,
            "AI_LOCATION",
            constants.DEFAULT_AI_LOCATION,
        ),
        "AI_AUTO_EXECUTE": auto_execute_setting(None, config),
    }
    try:
        persisted = site_database.ai()
    except Exception:
        LOGGER.debug(
            "Unable to read live AI settings; using deployment configuration.",
            exc_info=True,
        )
        return settings

    if persisted:
        if val := persisted.get("AI_MODEL"):
            settings["AI_MODEL"] = str(val)
        if val := persisted.get("AI_UTILITY_MODEL"):
            settings["AI_UTILITY_MODEL"] = str(val)
        if val := persisted.get("AI_IMAGE_MODEL"):
            settings["AI_IMAGE_MODEL"] = str(val)
        if val := persisted.get("AI_LOCATION"):
            settings["AI_LOCATION"] = str(val)
        settings["AI_AUTO_EXECUTE"] = auto_execute_setting(persisted, config)
    return settings
