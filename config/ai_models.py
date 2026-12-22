"""Gemini model catalog, discovery, and retry defaults."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from google.auth.credentials import Credentials
    from google.genai import Client
import logging
import re
import time


class ModelOption(TypedDict):
    id: str
    label: str
    kind: str
    tier: str
    description: str
    source: str
    preview: bool
    custom: bool


class ModelOptions(TypedDict):
    pricing_url: str
    text: list[ModelOption]
    image: list[ModelOption]




AI_PRICING_URL = "https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing"

AI_RETRY_STATUS_CODES = [408, 429, 500, 502, 503, 504]
AI_RETRY_ATTEMPTS = 5
AI_RETRY_INITIAL_DELAY = 1.0
AI_RETRY_MAX_DELAY = 30.0
AI_RETRY_EXP_BASE = 2.0
AI_RETRY_JITTER = 1.0
AI_REQUEST_TIMEOUT_MS = 120 * 1000

DISCOVERY_API_VERSION = "v1beta1"
DISCOVERY_TIMEOUT_MS = 10 * 1000
DISCOVERY_CACHE_SECONDS = 6 * 60 * 60
DISCOVERY_FAILURE_CACHE_SECONDS = 60
MAX_MODEL_OPTIONS_PER_KIND = 10
MINIMUM_GEMINI_GENERATION_VERSION = (4, 0, 0)
MINIMUM_GEMINI_IMAGE_VERSION = (2, 5, 0)

UNSUPPORTED_MODEL_FAMILIES = frozenset(
    {"audio", "cyber", "embedding", "live", "robotics", "transcribe", "tts"}
)
LEGACY_UNNUMBERED_MODEL_PREFIXES = (
    "gemini-exp",
    "gemini-flash",
    "gemini-latest",
    "gemini-pro",
    "gemini-ultra",
)

class _DiscoveryCacheEntry(TypedDict):
    time: float
    options: list[ModelOption]
    ttl: float


_DISCOVERY_CACHE: dict[tuple[str | None, str], _DiscoveryCacheEntry] = {}
_LOGGER = logging.getLogger(__name__)


MODEL_CATALOG = [
    {
        "id": "gemini-4-neon",
        "label": "Gemini 4 Neon",
        "kind": "text",
        "tier": "primary",
        "description": "Default primary model for rich generation, reports, and durable workspace changes.",
    },
    {
        "id": "gemini-helium",
        "label": "Gemini Helium",
        "kind": "text",
        "tier": "utility",
        "description": "Default utility model for fast parsing, classification, and summaries.",
    },
    {
        "id": "gemini-4-carbon",
        "label": "Gemini 4 Carbon",
        "kind": "text",
        "tier": "primary",
        "description": "Higher-capability frontier reasoning option for complex multi-step work.",
    },
    {
        "id": "gemini-4-argon",
        "label": "Gemini 4 Argon",
        "kind": "text",
        "tier": "primary",
        "description": "Efficient frontier reasoning option for complex workspace tasks.",
    },
    {
        "id": "gemini-4-hydrogen",
        "label": "Gemini 4 Hydrogen",
        "kind": "text",
        "tier": "utility",
        "description": "Fast fallback model for lightweight everyday text tasks.",
    },
    {
        "id": "gemini-nano-banana-3",
        "label": "Gemini Nano Banana 3",
        "kind": "image",
        "tier": "image",
        "description": "Default image generation/editing model for page and visual asset workflows.",
    },
    {
        "id": "gemini-3.1-flash-image",
        "label": "Gemini 3.1 Flash Image",
        "kind": "image",
        "tier": "image",
        "description": "Fast image fallback when the default image model is unavailable.",
    },
    {
        "id": "gemini-2.5-flash-image",
        "label": "Gemini 2.5 Flash Image",
        "kind": "image",
        "tier": "image",
        "description": "Stable legacy image fallback.",
    },
]


def _preview_label(option):
    if option.get("preview") and "Preview" not in option["label"]:
        option["label"] = f"{option['label']} (Preview)"
    return option


def _model_id(name):
    return str(name or "").split("/")[-1]


def _model_label(model_id):
    words = [word for word in re.split(r"[-_]+", model_id) if word]
    label = " ".join(
        word if word[:1].isdigit() else word.capitalize() for word in words
    )
    return label.replace("Flash Lite", "Flash-Lite")


def _is_nano_banana_model(model_id):
    tokens = set(re.findall(r"[a-z0-9]+", model_id.lower()))
    return {"nano", "banana"} <= tokens


def _model_version(model_id):
    lowered = model_id.lower()
    banana_match = re.search(r"nano-banana-(\d+)(?:\.(\d+))?(?:\.(\d+))?", lowered)
    if banana_match:
        return tuple(int(part or 0) for part in banana_match.groups())
    match = re.match(r"gemini-(\d+)(?:\.(\d+))?(?:\.(\d+))?", lowered)
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


def _is_legacy_unnumbered_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return any(
        lowered == prefix or lowered.startswith(f"{prefix}-")
        for prefix in LEGACY_UNNUMBERED_MODEL_PREFIXES
    )


def _is_post_numbered_gemini_model(model_id: str) -> bool:
    lowered = model_id.lower()
    if not lowered.startswith("gemini-") or _is_nano_banana_model(lowered):
        return False
    if _model_version(lowered) is not None:
        return False
    tokens = set(re.findall(r"[a-z0-9]+", lowered))
    if tokens & UNSUPPORTED_MODEL_FAMILIES:
        return False
    return not _is_legacy_unnumbered_model(lowered)


def uses_thinking_level_model(model: str | None) -> bool:
    """Return True for Gemini 3+ and post-4 unnumbered models using thinking_level."""
    if not model:
        return False
    model_id = _model_id(model.strip()).lower()
    if not model_id.startswith("gemini-") or _is_nano_banana_model(model_id):
        return False
    version = _model_version(model_id)
    if version is not None:
        return version >= (3, 0, 0)
    return _is_post_numbered_gemini_model(model_id)


def _model_kind(model_id):
    tokens = set(re.findall(r"[a-z0-9]+", model_id.lower()))
    if tokens & UNSUPPORTED_MODEL_FAMILIES:
        return None
    is_nano_banana = _is_nano_banana_model(model_id)
    is_image = "image" in tokens or is_nano_banana
    version = _model_version(model_id)
    if is_image:
        if not is_nano_banana and version and version < MINIMUM_GEMINI_IMAGE_VERSION:
            return None
        return "image"
    if version is None:
        return "text" if _is_post_numbered_gemini_model(model_id) else None
    if version < MINIMUM_GEMINI_GENERATION_VERSION:
        return None
    return "text"


def _model_sort_key(option):
    model_id = option["id"].lower()
    version = _model_version(model_id)
    unnumbered_rank = 0 if version is None else 1
    sort_version = version or (0, 0, 0)
    if _is_nano_banana_model(model_id) and version is not None:
        # Nano Banana generations (e.g. nano-banana-3) outrank older
        # gemini-3.1-flash-image releases with the same major number.
        sort_version = (version[0], 99, version[1])
    prerelease = int(any(marker in model_id for marker in ("preview", "-exp")))
    family_rank = 0 if "-pro" in model_id else 2 if "-lite" in model_id else 1
    return (
        unnumbered_rank,
        *tuple(-part for part in sort_version),
        prerelease,
        family_rank,
        model_id,
    )


def _has_stable_replacement(model_id, provider_ids):
    prerelease = re.search(r"-(?:preview|exp)(?:-|$)", model_id)
    return bool(prerelease and model_id[: prerelease.start()] in provider_ids)


def _catalog_options():
    options = []
    for item in MODEL_CATALOG:
        option = {
            **item,
            "source": "catalog",
            "preview": "preview" in item["id"].lower(),
            "custom": False,
        }
        options.append(_preview_label(option))
    return options


def _option_from_model(model):
    model_id = _model_id(getattr(model, "name", None))
    if not model_id.startswith(("gemini-", "nano-banana-")):
        return None

    kind = _model_kind(model_id)
    if kind is None:
        return None

    supported_actions = list(getattr(model, "supported_actions", None) or [])
    action_text = " ".join(str(action).lower() for action in supported_actions)
    if action_text and not any(
        action in action_text
        for action in (
            "generatecontent",
            "generate_content",
            "generateimages",
            "generate_images",
        )
    ):
        return None

    display_name = getattr(model, "display_name", None) or _model_label(model_id)
    description = getattr(model, "description", None) or (
        "Available Gemini image generation model."
        if kind == "image"
        else "Available Gemini content generation model."
    )
    option = {
        "id": model_id,
        "label": display_name,
        "kind": kind,
        "tier": (
            "image"
            if kind == "image"
            else "utility"
            if "lite" in model_id.lower()
            else "primary"
        ),
        "description": description,
        "source": "provider",
        "preview": "preview" in f"{model_id} {display_name}".lower(),
        "custom": False,
    }
    return _preview_label(option)


def _merge_options(catalog_options, provider_options):
    catalog = {option["id"]: option for option in catalog_options}
    provider_ids = {option["id"] for option in provider_options}
    merged = {}
    for option in provider_options:
        if _has_stable_replacement(option["id"], provider_ids):
            continue
        existing = catalog.get(option["id"], {})
        if existing.get("description") and not option.get("description"):
            option["description"] = existing["description"]
        if existing.get("tier") and option.get("tier") == "primary":
            option["tier"] = existing["tier"]
        merged[option["id"]] = {**existing, **option}
    return sorted(merged.values(), key=_model_sort_key)


def _add_current_model(options, model_id, kind):
    if not model_id or any(option["id"] == model_id for option in options):
        return

    options.append(
        {
            "id": model_id,
            "label": f"Current custom model: {model_id}",
            "kind": kind,
            "tier": "image" if kind == "image" else "primary",
            "description": "Saved model name from this installation.",
            "source": "current",
            "preview": "preview" in model_id.lower(),
            "custom": True,
        }
    )


def _options_response(
    options: list[ModelOption], current_settings: Mapping[str, object] | None = None
) -> ModelOptions:
    current_settings = current_settings or {}
    _add_current_model(options, current_settings.get("AI_MODEL"), "text")
    _add_current_model(options, current_settings.get("AI_UTILITY_MODEL"), "text")
    _add_current_model(options, current_settings.get("AI_IMAGE_MODEL"), "image")

    def limited_options(kind: str, current_ids: tuple[object, ...]) -> list[ModelOption]:
        kind_options = [option for option in options if option["kind"] == kind]
        available_ids = {option["id"] for option in kind_options}
        selected_ids = {
            model_id for model_id in current_ids if model_id in available_ids
        }
        for option in kind_options:
            if len(selected_ids) >= MAX_MODEL_OPTIONS_PER_KIND:
                break
            selected_ids.add(option["id"])
        return [option for option in kind_options if option["id"] in selected_ids]

    text_options = limited_options(
        "text",
        (
            current_settings.get("AI_MODEL"),
            current_settings.get("AI_UTILITY_MODEL"),
        ),
    )
    image_options = limited_options(
        "image",
        (current_settings.get("AI_IMAGE_MODEL"),),
    )
    return {
        "pricing_url": AI_PRICING_URL,
        "text": text_options,
        "image": image_options,
    }


def discover_model_options(
    project: str | None = None,
    location: str = "global",
    credentials: Credentials | None = None,
    client: Client | None = None,
    current_settings: Mapping[str, object] | None = None,
    use_cache: bool = True,
) -> ModelOptions:
    """Return Gemini model options, using live SDK discovery when available."""
    catalog = _catalog_options()
    cache_key = (project, location)
    now = time.monotonic()

    if use_cache and client is None:
        cached = _DISCOVERY_CACHE.get(cache_key)
        if cached and now - cached["time"] < cached["ttl"]:
            return _options_response(
                [option.copy() for option in cached["options"]],
                current_settings=current_settings,
            )

    provider_options = []
    discovery_succeeded = False
    try:
        if client is None:
            if not project:
                raise RuntimeError("project is required for live model discovery")

            from google import genai
            from google.genai import types

            http_options = types.HttpOptions(
                api_version=DISCOVERY_API_VERSION,
                timeout=DISCOVERY_TIMEOUT_MS,
            )
            client = genai.Client(
                vertexai=True,
                project=project,
                location=location,
                credentials=credentials,
                http_options=http_options,
            )
            config = types.ListModelsConfig(
                page_size=100,
                http_options=types.HttpOptions(timeout=DISCOVERY_TIMEOUT_MS),
            )
            models = client.models.list(config=config)
        else:
            models = client.models.list()

        for model in models:
            option = _option_from_model(model)
            if option:
                provider_options.append(option)
        discovery_succeeded = True
    except Exception as error:
        if project or client is not None:
            _LOGGER.warning(
                "Gemini model discovery failed; using the fallback catalog (%s).",
                type(error).__name__,
            )

    using_provider = discovery_succeeded and bool(provider_options)
    merged = _merge_options(catalog, provider_options) if using_provider else catalog
    if use_cache and client is None:
        _DISCOVERY_CACHE[cache_key] = {
            "time": now,
            "options": [option.copy() for option in merged],
            "ttl": (
                DISCOVERY_CACHE_SECONDS
                if using_provider
                else DISCOVERY_FAILURE_CACHE_SECONDS
            ),
        }

    return _options_response(merged, current_settings=current_settings)


def known_model_ids(
    model_options: ModelOptions | None = None, kind: str | None = None
) -> set[str]:
    """Return known model ids from a discovery response or the curated catalog."""
    model_options = model_options or discover_model_options(use_cache=False)
    buckets = []
    if kind in (None, "text"):
        buckets.extend(model_options.get("text", []))
    if kind in (None, "image"):
        buckets.extend(model_options.get("image", []))
    return {option["id"] for option in buckets}
