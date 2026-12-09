"""Validation and application helpers for public-page discovery settings."""

from collections.abc import Mapping, MutableMapping
import json
import re
from typing import TypedDict
from urllib.parse import urlsplit


class PublicHomeLink(TypedDict):
    label: str
    url: str


class PublicPageSettings(TypedDict):
    PUBLIC_DIRECTORY_ENABLED: bool
    PUBLIC_PAGE_INDEXING: bool
    PUBLIC_FEED_ENABLED: bool
    PUBLIC_HOME_INTRO: str
    PUBLIC_HOME_LINKS: list[PublicHomeLink]


PUBLIC_PAGE_SETTING_KEYS = (
    "PUBLIC_DIRECTORY_ENABLED",
    "PUBLIC_PAGE_INDEXING",
    "PUBLIC_FEED_ENABLED",
    "PUBLIC_HOME_INTRO",
    "PUBLIC_HOME_LINKS",
)
PUBLIC_HOME_INTRO_LIMIT = 500
PUBLIC_HOME_LINKS_LIMIT = 4
PUBLIC_HOME_LINK_LABEL_LIMIT = 40
PUBLIC_HOME_LINK_URL_LIMIT = 300


class ConfigPublicPageSettingsError(ValueError):
    """Raised when public-page settings cannot be applied safely."""


def _boolean(value: object, *, label: str = "Public-page indexing") -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in {0, 1}:
        return bool(value)
    normalized = str(value or "").strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    raise ConfigPublicPageSettingsError(
        f"{label} must be enabled or disabled."
    )


def _normalize_home_intro(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ConfigPublicPageSettingsError(
            "Public homepage intro must be plain text."
        )
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > PUBLIC_HOME_INTRO_LIMIT:
        raise ConfigPublicPageSettingsError(
            f"Public homepage intro must be {PUBLIC_HOME_INTRO_LIMIT} characters or fewer."
        )
    return text


def _validate_home_link_url(raw_url: str) -> str:
    candidate = raw_url.strip()
    if not candidate or len(candidate) > PUBLIC_HOME_LINK_URL_LIMIT:
        raise ConfigPublicPageSettingsError(
            f"Each link URL must be between 1 and {PUBLIC_HOME_LINK_URL_LIMIT} characters."
        )
    if any(ord(ch) < 32 or ch.isspace() for ch in candidate):
        raise ConfigPublicPageSettingsError(
            "Link URLs cannot contain spaces or control characters."
        )
    if candidate.startswith("/"):
        if candidate.startswith(("//", "/\\")):
            raise ConfigPublicPageSettingsError(
                "Relative link URLs must start with a single '/'."
            )
        return candidate
    parts = urlsplit(candidate)
    if parts.scheme == "https" and parts.netloc:
        return candidate
    if parts.scheme == "mailto" and parts.path.strip():
        return candidate
    raise ConfigPublicPageSettingsError(
        "Link URLs must use https://, mailto:, or a relative /path."
    )


def _normalize_home_links(value: object) -> list[PublicHomeLink]:
    if value is None or value == "":
        return []
    parsed: object = value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise ConfigPublicPageSettingsError(
                "Public homepage links must be a valid list."
            ) from error
    if not isinstance(parsed, (list, tuple)):
        raise ConfigPublicPageSettingsError(
            "Public homepage links must be a list."
        )

    links: list[PublicHomeLink] = []
    for item in parsed:
        if not isinstance(item, Mapping):
            raise ConfigPublicPageSettingsError(
                "Each public homepage link must have a label and URL."
            )
        label = str(item.get("label") or "").strip()
        url = str(item.get("url") or "").strip()
        if not label and not url:
            continue
        if not label or not url:
            raise ConfigPublicPageSettingsError(
                "Each public homepage link needs both a label and a URL."
            )
        if len(label) > PUBLIC_HOME_LINK_LABEL_LIMIT:
            raise ConfigPublicPageSettingsError(
                f"Each link label must be {PUBLIC_HOME_LINK_LABEL_LIMIT} characters or fewer."
            )
        links.append(
            {
                "label": label,
                "url": _validate_home_link_url(url),
            }
        )
    if len(links) > PUBLIC_HOME_LINKS_LIMIT:
        raise ConfigPublicPageSettingsError(
            f"You can add up to {PUBLIC_HOME_LINKS_LIMIT} public homepage links."
        )
    return links


def normalize_public_page_settings(
    settings: Mapping[str, object] | None = None,
    current_settings: Mapping[str, object] | None = None,
) -> PublicPageSettings:
    """Return the canonical public-page discovery and homepage settings."""
    from config import constants

    incoming = dict(settings or {})
    current = dict(current_settings or {})
    default_indexing = current.get(
        "PUBLIC_PAGE_INDEXING",
        getattr(constants, "DEFAULT_PUBLIC_PAGE_INDEXING", False),
    )
    indexing = _boolean(
        incoming.get("PUBLIC_PAGE_INDEXING", default_indexing),
        label="Public-page indexing",
    )
    if "PUBLIC_DIRECTORY_ENABLED" in incoming:
        directory_raw: object = incoming["PUBLIC_DIRECTORY_ENABLED"]
    elif "PUBLIC_DIRECTORY_ENABLED" in current:
        directory_raw = current["PUBLIC_DIRECTORY_ENABLED"]
    else:
        directory_raw = indexing
    directory = _boolean(directory_raw, label="Public homepage")

    feed_enabled = _boolean(
        incoming.get(
            "PUBLIC_FEED_ENABLED",
            current.get(
                "PUBLIC_FEED_ENABLED",
                getattr(constants, "DEFAULT_PUBLIC_FEED_ENABLED", False),
            ),
        ),
        label="Public Atom feed",
    )
    home_intro = _normalize_home_intro(
        incoming.get(
            "PUBLIC_HOME_INTRO",
            current.get(
                "PUBLIC_HOME_INTRO",
                getattr(constants, "DEFAULT_PUBLIC_HOME_INTRO", ""),
            ),
        )
    )
    home_links = _normalize_home_links(
        incoming.get(
            "PUBLIC_HOME_LINKS",
            current.get(
                "PUBLIC_HOME_LINKS",
                getattr(constants, "DEFAULT_PUBLIC_HOME_LINKS", ()),
            ),
        )
    )
    return {
        "PUBLIC_DIRECTORY_ENABLED": directory,
        "PUBLIC_PAGE_INDEXING": indexing,
        "PUBLIC_FEED_ENABLED": feed_enabled,
        "PUBLIC_HOME_INTRO": home_intro,
        "PUBLIC_HOME_LINKS": home_links,
    }


def apply_public_page_settings(
    app_settings: MutableMapping[str, object] | None = None,
    updated_settings: Mapping[str, object] | None = None,
) -> MutableMapping[str, object]:
    """Apply canonical public-page settings to SETTINGS.APP or a mapping."""
    try:
        from config import SETTINGS
    except ImportError:
        SETTINGS = None

    if app_settings is None:
        if SETTINGS is None:
            raise RuntimeError("SETTINGS is required when app settings are not provided.")
        target = SETTINGS.APP
        settings = target if updated_settings is None else updated_settings
    elif updated_settings is None:
        target = SETTINGS.APP if SETTINGS is not None else app_settings
        settings = app_settings
    else:
        target = app_settings
        settings = updated_settings

    target.update(normalize_public_page_settings(settings, current_settings=settings))
    return target
