"""Shown-once bearer credentials for the external agent API."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.entities.user import User

from datetime import datetime, timedelta, UTC
import base64
import hashlib
import hmac
import re
import secrets

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import agent_api as credential_store


TOKEN_PREFIX = "lgn_"
TOKEN_LIFETIME = timedelta(days=30)
TOKEN_PATTERN = re.compile(
    r"^lgn_([A-Za-z0-9_-]{24})\.([A-Za-z0-9_-]{40,50})$"
)
CREDENTIAL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{24}$")

MAX_ACTIVE_KEYS = 10
MAX_KEY_NAME_LENGTH = 64
EXECUTION_POLICY_REVIEW_ONLY = "review_only"
EXECUTION_POLICY_SAFE_AUTO_EXECUTE = "safe_auto_execute"
EXECUTION_POLICIES = frozenset(
    {EXECUTION_POLICY_REVIEW_ONLY, EXECUTION_POLICY_SAFE_AUTO_EXECUTE}
)
EXPIRY_PRESETS: dict[str, timedelta | None] = {
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
    "1y": timedelta(days=365),
    "never": None,
}
DEFAULT_EXPIRY_PRESET = "30d"
LAST_USED_UPDATE_INTERVAL = timedelta(hours=24)
PUBLIC_CREDENTIAL_FIELDS = frozenset(
    {"active", "display_prefix", "issued_at", "expires_at", "generation"}
)


class AgentAPICredentialError(ValueError):
    """Raised when a bearer credential is absent, invalid, revoked, or expired."""


def _utc(value: datetime | None = None) -> datetime:
    value = value or datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _urlsafe(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def credential_id(user: User) -> str:
    """Return a stable opaque lookup id without exposing the user's entity key."""
    digest = hmac.new(
        str(CONFIG.SECRET_KEY).encode("utf-8"),
        str(user.urlsafe_key).encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return _urlsafe(digest[:18])


def _random_credential_id() -> str:
    return _urlsafe(secrets.token_bytes(18))


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _normalize_key_name(raw_name: object) -> str:
    if not isinstance(raw_name, str):
        raise AgentAPICredentialError("Key name must be a non-empty string.")
    cleaned = " ".join(raw_name.split())
    if not cleaned:
        raise AgentAPICredentialError("Key name is required.")
    if len(cleaned) > MAX_KEY_NAME_LENGTH:
        raise AgentAPICredentialError(
            f"Key name must be at most {MAX_KEY_NAME_LENGTH} characters."
        )
    return cleaned


def _normalize_expiry_preset(raw_preset: object) -> str:
    if raw_preset is None or raw_preset == "":
        return DEFAULT_EXPIRY_PRESET
    if not isinstance(raw_preset, str):
        raise AgentAPICredentialError("Unsupported key expiry option.")
    preset = raw_preset.strip().casefold()
    if preset not in EXPIRY_PRESETS:
        raise AgentAPICredentialError(
            "Key expiry must be one of: 30d, 90d, 1y, never."
        )
    return preset


def _normalize_execution_policy(raw_policy: object) -> str:
    if raw_policy is None or raw_policy == "":
        return EXECUTION_POLICY_REVIEW_ONLY
    if not isinstance(raw_policy, str):
        raise AgentAPICredentialError("Unsupported key execution policy.")
    policy = raw_policy.strip().casefold()
    if policy not in EXECUTION_POLICIES:
        raise AgentAPICredentialError(
            "Execution policy must be review_only or safe_auto_execute."
        )
    return policy


def _is_named_row(row: Mapping[str, object] | None) -> bool:
    return bool(row and row.get("legacy") is False)


def _row_is_active(row: Mapping[str, object] | None, *, now: datetime) -> bool:
    if not row or row.get("active") is not True or not row.get("token_digest"):
        return False
    expires_at = row.get("expires_at")
    if _is_named_row(row) and expires_at is None:
        return True
    return isinstance(expires_at, datetime) and _utc(expires_at) > now


def _format_timestamp(value: object) -> str | None:
    return _utc(value).isoformat() if isinstance(value, datetime) else None


def _public_metadata(
    row: Mapping[str, object] | None, *, now: datetime | None = None
) -> dict[str, object]:
    now = _utc(now)
    expires_at = row.get("expires_at") if row else None
    expires_dt = _utc(expires_at) if isinstance(expires_at, datetime) else None
    active = _row_is_active(row, now=now)
    raw_generation = row.get("generation") if row else None
    generation = (
        int(raw_generation)
        if isinstance(raw_generation, (int, str))
        and not isinstance(raw_generation, bool)
        else 0
    )
    return {
        "active": active,
        "display_prefix": row.get("display_prefix") if row else None,
        "issued_at": _format_timestamp(row.get("issued_at")) if row else None,
        "expires_at": expires_dt.isoformat() if expires_dt else None,
        "generation": generation,
    }


def _credential_details(
    row: Mapping[str, object], *, now: datetime | None = None
) -> dict[str, object]:
    now = _utc(now)
    public = _public_metadata(row, now=now)
    legacy = not _is_named_row(row)
    raw_name = row.get("name")
    name = (
        str(raw_name).strip()
        if isinstance(raw_name, str) and raw_name.strip()
        else ("Legacy API key" if legacy else "API key")
    )
    raw_policy = row.get("execution_policy")
    policy = (
        str(raw_policy)
        if not legacy and isinstance(raw_policy, str) and raw_policy in EXECUTION_POLICIES
        else (None if legacy else EXECUTION_POLICY_REVIEW_ONLY)
    )
    raw_preset = row.get("expiry_preset")
    expiry_preset = (
        str(raw_preset)
        if isinstance(raw_preset, str) and raw_preset in EXPIRY_PRESETS
        else ("never" if (not legacy and public["expires_at"] is None) else DEFAULT_EXPIRY_PRESET)
    )
    return {
        **public,
        "id": str(row.get("credential_id") or ""),
        "name": name,
        "execution_policy": policy,
        "expiry_preset": expiry_preset,
        "last_used_at": _format_timestamp(row.get("last_used_at")),
        "legacy": legacy,
    }


def public_credential_metadata(
    credential: Mapping[str, object] | None,
) -> dict[str, object]:
    """Project credential context down to the wire-safe Actor.credential fields."""
    if not isinstance(credential, Mapping):
        return {
            "active": False,
            "display_prefix": None,
            "issued_at": None,
            "expires_at": None,
            "generation": 0,
        }
    return {
        key: credential[key]
        for key in (
            "active",
            "display_prefix",
            "issued_at",
            "expires_at",
            "generation",
        )
        if key in credential
    }


def _require_enabled_saved_user(user: User) -> None:
    if not CONFIG.AI_ENABLED or not CONFIG.EXTERNAL_AI_ENABLED:
        raise AgentAPICredentialError("External AI access is disabled.")
    if user.key is None:
        raise AgentAPICredentialError("External AI access requires a saved user.")


def issue_credential(
    user: User, *, now: datetime | None = None
) -> tuple[str, dict[str, object]]:
    """Rotate the user's legacy single credential and return the secret once."""
    _require_enabled_saved_user(user)
    assert user.key is not None
    now = _utc(now)
    identifier = credential_id(user)
    secret = secrets.token_urlsafe(32)
    token = f"{TOKEN_PREFIX}{identifier}.{secret}"
    row = credential_store.rotate_credential(
        identifier,
        user.key,
        token_digest=_token_digest(token),
        display_prefix=f"{TOKEN_PREFIX}{identifier[:8]}…",
        issued_at=now,
        expires_at=now + TOKEN_LIFETIME,
    )
    return token, _public_metadata(row, now=now)


def revoke_credential(
    user: User, *, now: datetime | None = None
) -> dict[str, object]:
    if user.key is None:
        raise AgentAPICredentialError("External AI access requires a saved user.")
    row = credential_store.revoke_credential(
        credential_id(user),
        user.key,
        revoked_at=_utc(now),
    )
    return _public_metadata(row, now=now)


def credential_status(
    user: User, *, now: datetime | None = None
) -> dict[str, object]:
    row = credential_store.get_credential(credential_id(user))
    if row is not None and row.get("user") != user.key:
        row = None
    return _public_metadata(row, now=now)


def list_credentials(
    user: User, *, now: datetime | None = None
) -> list[dict[str, object]]:
    """Return all active, unexpired credentials owned by ``user`` (newest first)."""
    if user.key is None:
        return []
    now = _utc(now)
    rows = credential_store.list_credentials(user.key)
    seen: set[str] = set()
    active_rows: list[Mapping[str, object]] = []
    for row in rows:
        if row.get("user") != user.key or not _row_is_active(row, now=now):
            continue
        ident = str(row.get("credential_id") or "")
        if not ident or ident in seen:
            continue
        seen.add(ident)
        active_rows.append(row)

    # Also include the legacy single-key record if a test/migration store only
    # exposes it via direct lookup.
    legacy_id = credential_id(user)
    if legacy_id not in seen:
        legacy_row = credential_store.get_credential(legacy_id)
        if (
            legacy_row is not None
            and legacy_row.get("user") == user.key
            and _row_is_active(legacy_row, now=now)
        ):
            active_rows.append(legacy_row)

    details = [_credential_details(row, now=now) for row in active_rows]
    details.sort(key=lambda item: str(item.get("issued_at") or ""), reverse=True)
    return details


def create_credential(
    user: User,
    *,
    name: object,
    expiry_preset: object = DEFAULT_EXPIRY_PRESET,
    execution_policy: object = EXECUTION_POLICY_REVIEW_ONLY,
    now: datetime | None = None,
) -> tuple[str, dict[str, object]]:
    """Create a named API key for ``user`` and return the shown-once secret."""
    _require_enabled_saved_user(user)
    assert user.key is not None
    now = _utc(now)
    clean_name = _normalize_key_name(name)
    preset = _normalize_expiry_preset(expiry_preset)
    policy = _normalize_execution_policy(execution_policy)

    existing = list_credentials(user, now=now)
    if len(existing) >= MAX_ACTIVE_KEYS:
        raise AgentAPICredentialError(
            f"You can have at most {MAX_ACTIVE_KEYS} active API keys. Revoke an unused key first."
        )

    lifetime = EXPIRY_PRESETS[preset]
    expires_at = (now + lifetime) if lifetime is not None else None
    legacy_id = credential_id(user)
    identifier = _random_credential_id()
    while identifier == legacy_id:
        identifier = _random_credential_id()
    secret = secrets.token_urlsafe(32)
    token = f"{TOKEN_PREFIX}{identifier}.{secret}"
    row = credential_store.create_credential(
        identifier,
        user.key,
        token_digest=_token_digest(token),
        display_prefix=f"{TOKEN_PREFIX}{identifier[:8]}…",
        name=clean_name,
        execution_policy=policy,
        expiry_preset=preset,
        issued_at=now,
        expires_at=expires_at,
    )
    return token, _credential_details(row, now=now)


def update_credential(
    user: User,
    identifier: str,
    *,
    name: object = None,
    execution_policy: object = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Update label and/or execution policy on one active named API key."""
    _require_enabled_saved_user(user)
    assert user.key is not None
    now = _utc(now)
    ident = str(identifier or "").strip()
    if not CREDENTIAL_ID_PATTERN.fullmatch(ident):
        raise AgentAPICredentialError("API key not found.")
    if name is None and execution_policy is None:
        raise AgentAPICredentialError("Provide a key name or execution policy to update.")
    clean_name = _normalize_key_name(name) if name is not None else None
    policy = (
        _normalize_execution_policy(execution_policy)
        if execution_policy is not None
        else None
    )
    existing = credential_store.get_credential(ident)
    if (
        existing is None
        or existing.get("user") != user.key
        or not _row_is_active(existing, now=now)
    ):
        raise AgentAPICredentialError("API key not found.")
    if not _is_named_row(existing):
        raise AgentAPICredentialError(
            "Legacy API keys cannot be edited. Create a named key and revoke the legacy key instead."
        )
    updated = credential_store.update_credential(
        ident,
        user.key,
        name=clean_name,
        execution_policy=policy,
    )
    if updated is None:
        raise AgentAPICredentialError("API key not found.")
    return _credential_details(updated, now=now)


def revoke_credential_by_id(
    user: User, identifier: str, *, now: datetime | None = None
) -> dict[str, object]:
    """Revoke one specific API key (named or legacy) owned by ``user``."""
    if user.key is None:
        raise AgentAPICredentialError("External AI access requires a saved user.")
    now = _utc(now)
    ident = str(identifier or "").strip()
    if not CREDENTIAL_ID_PATTERN.fullmatch(ident):
        raise AgentAPICredentialError("API key not found.")
    row = credential_store.revoke_credential(ident, user.key, revoked_at=now)
    if row is None:
        raise AgentAPICredentialError("API key not found.")
    return _credential_details(row, now=now)


def get_active_credential_for_user(
    identifier: str, user: object, *, now: datetime | None = None
) -> dict[str, object] | None:
    """Reload one specific credential and return its details only if active for ``user``."""
    user_key = getattr(user, "key", None)
    if user_key is None:
        return None
    ident = str(identifier or "").strip()
    if not CREDENTIAL_ID_PATTERN.fullmatch(ident):
        return None
    now = _utc(now)
    row = credential_store.get_credential(ident)
    if row is None or row.get("user") != user_key or not _row_is_active(row, now=now):
        return None
    if not _is_named_row(row):
        urlsafe = getattr(user, "urlsafe_key", None)
        if not isinstance(urlsafe, str):
            return None
        digest = hmac.new(
            str(CONFIG.SECRET_KEY).encode("utf-8"),
            urlsafe.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        if _urlsafe(digest[:18]) != ident:
            return None
    return _credential_details(row, now=now)


def _should_touch_last_used(row: Mapping[str, object], *, now: datetime) -> bool:
    if not _is_named_row(row):
        return False
    previous = row.get("last_used_at")
    if not isinstance(previous, datetime):
        return True
    return (now - _utc(previous)) >= LAST_USED_UPDATE_INTERVAL


def authenticate_credential(
    token: str, *, now: datetime | None = None
) -> tuple[User, dict[str, object]]:
    """Return the current User for a valid external-agent bearer token."""
    if not CONFIG.AI_ENABLED or not CONFIG.EXTERNAL_AI_ENABLED:
        raise AgentAPICredentialError("External AI access is disabled.")
    cleaned = str(token or "").strip()
    match = TOKEN_PATTERN.fullmatch(cleaned)
    if not match:
        raise AgentAPICredentialError("Invalid API credential.")

    now = _utc(now)
    identifier = match.group(1)
    row = credential_store.get_credential(identifier)
    if not row or row.get("active") is not True or not row.get("token_digest"):
        raise AgentAPICredentialError("Invalid API credential.")

    named = _is_named_row(row)
    expires_at = row.get("expires_at")
    if not (named and expires_at is None) and (
        not isinstance(expires_at, datetime) or _utc(expires_at) <= now
    ):
        raise AgentAPICredentialError("API credential expired.")

    if not hmac.compare_digest(str(row["token_digest"]), _token_digest(cleaned)):
        raise AgentAPICredentialError("Invalid API credential.")

    user = Entities.fetch_one(row.get("user"), request=Fetch.direct())
    if not isinstance(user, Entities.USER) or user.key != row.get("user"):
        raise AgentAPICredentialError("Invalid API credential.")
    if named:
        if row.get("credential_id") != identifier:
            raise AgentAPICredentialError("Invalid API credential.")
    else:
        if credential_id(user) != identifier:
            raise AgentAPICredentialError("Invalid API credential.")

    if not named:
        return user, _public_metadata(row, now=now)

    touched = False
    if user.key is not None and _should_touch_last_used(row, now=now):
        try:
            touched = credential_store.touch_credential_last_used(
                identifier,
                user.key,
                used_at=now,
                min_interval=LAST_USED_UPDATE_INTERVAL,
            )
        except Exception:
            touched = False
    details = _credential_details(row, now=now)
    if touched:
        details["last_used_at"] = now.isoformat()
    return user, details


__all__ = [
    "AgentAPICredentialError",
    "DEFAULT_EXPIRY_PRESET",
    "EXECUTION_POLICIES",
    "EXECUTION_POLICY_REVIEW_ONLY",
    "EXECUTION_POLICY_SAFE_AUTO_EXECUTE",
    "EXPIRY_PRESETS",
    "LAST_USED_UPDATE_INTERVAL",
    "MAX_ACTIVE_KEYS",
    "MAX_KEY_NAME_LENGTH",
    "PUBLIC_CREDENTIAL_FIELDS",
    "TOKEN_LIFETIME",
    "authenticate_credential",
    "create_credential",
    "credential_id",
    "credential_status",
    "get_active_credential_for_user",
    "issue_credential",
    "list_credentials",
    "public_credential_metadata",
    "revoke_credential",
    "revoke_credential_by_id",
    "update_credential",
]
