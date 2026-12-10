"""Traceback entity extraction for error reports."""

from types import TracebackType

from .constants import SKIP_TYPES
from .utility import safe_repr

_SKIP_PATH_PARTS = ("werkzeug", "flask/app.py", "flask/ctx.py", "site-packages")
_TEMPLATE_EXTENSIONS = (".html", ".jinja2", ".jinja", ".htm")


def extract_entity_from_traceback(
    tb: TracebackType | None, max_frames: int = 10
) -> str | None:
    """Return the formatted representation of the first ``entity`` local in ``tb``."""
    frame_count = 0
    while tb is not None and frame_count < max_frames:
        frame = tb.tb_frame
        filename = frame.f_code.co_filename
        tb = tb.tb_next

        if any(skip in filename for skip in _SKIP_PATH_PARTS) or filename.endswith(
            _TEMPLATE_EXTENSIONS
        ):
            continue

        frame_count += 1
        if "entity" not in frame.f_locals:
            continue

        value = frame.f_locals["entity"]
        if isinstance(value, SKIP_TYPES):
            continue

        try:
            formatted = safe_repr(value)
        except Exception:
            formatted = f"<Unable to repr: {type(value).__name__}>"

        if formatted:
            return formatted

    return None
