"""Debug logging helpers for AI workflows."""

import json
from pathlib import Path

from lagniappe import CONFIG

MAX_STRING = 1000
MAX_ITEMS = 20
MAX_DEPTH = 4


def enabled() -> bool:
    """Return whether AI debug logging is enabled for this process."""
    return bool(getattr(CONFIG, "AI_DEBUG", False))


def debug_log(message: str) -> None:
    """Write one AI debug line to the configured sink."""
    path = getattr(CONFIG, "AI_DEBUG_LOG", None)
    if path:
        log_path = Path(path).expanduser()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(f"{message}\n")
        return

    print(message, flush=True)


def ai_debug(event: str, **fields: object) -> None:
    """Print a compact AI_DEBUG line when debug logging is enabled."""
    if not enabled():
        return

    payload = compact_value(fields)
    if payload:
        debug_log(
            f"AI_DEBUG {event} "
            f"{json.dumps(payload, default=str, ensure_ascii=False, sort_keys=True)}"
        )
    else:
        debug_log(f"AI_DEBUG {event}")


def compact_value(
    value,
    *,
    depth: int = 0,
    max_depth: int = MAX_DEPTH,
    max_string: int = MAX_STRING,
    max_items: int = MAX_ITEMS,
    mark_truncated_dict: bool = True,
    include_sets: bool = True,
):
    if depth >= max_depth:
        return f"<{type(value).__name__}>"

    if isinstance(value, str):
        if len(value) > max_string:
            return f"{value[:max_string]}...<truncated {len(value)} chars>"
        return value

    if isinstance(value, (int, float, bool)) or value is None:
        return value

    if isinstance(value, dict):
        items = list(value.items())
        compacted = {
            str(key): compact_value(
                child,
                depth=depth + 1,
                max_depth=max_depth,
                max_string=max_string,
                max_items=max_items,
                mark_truncated_dict=mark_truncated_dict,
                include_sets=include_sets,
            )
            for key, child in items[:max_items]
        }
        if mark_truncated_dict and len(items) > max_items:
            compacted["..."] = f"<{len(items) - max_items} more>"
        return compacted

    sequence_types = (list, tuple, set) if include_sets else (list, tuple)
    if isinstance(value, sequence_types):
        items = list(value)
        compacted = [
            compact_value(
                child,
                depth=depth + 1,
                max_depth=max_depth,
                max_string=max_string,
                max_items=max_items,
                mark_truncated_dict=mark_truncated_dict,
                include_sets=include_sets,
            )
            for child in items[:max_items]
        ]
        if len(items) > max_items:
            compacted.append(f"...<{len(items) - max_items} more>")
        return compacted

    return str(value)
