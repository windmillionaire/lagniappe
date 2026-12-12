"""Browser pagination controls for collection indexes and task history."""

from datetime import UTC, datetime, timedelta

from flask import request
from itsdangerous import BadData, URLSafeTimedSerializer

from lagniappe import CONFIG
from lagniappe.core.entities.index import CollectionOptions
from lagniappe.core.tools.database.task_history import HistoryCursor

DEFAULT_LIMIT = 25
MAX_LIMIT = 250
_HISTORY_LIFETIME = timedelta(minutes=15)


def pagination_options(*, default_limit: int | None = DEFAULT_LIMIT) -> CollectionOptions:
    options: CollectionOptions = {
        "cursor": request.values.get("cursor"),
    }
    raw_limit = request.values.get("limit", type=int)
    if raw_limit is not None and raw_limit > 0:
        options["limit"] = min(raw_limit, MAX_LIMIT)
    elif default_limit is not None:
        options["limit"] = default_limit
    return options


class HistoryLinks:
    """Bind each cursor to the viewer, task and destination page."""

    def __init__(self, viewer: str, task: str, page_size: int) -> None:
        self._signer = URLSafeTimedSerializer(
            CONFIG.SECRET_KEY, salt=f"task-history-v1:{viewer}:{task}:{page_size}",
        )

    def encode(self, page: int, cursor: HistoryCursor | None) -> str | None:
        if cursor is None:
            return None
        return self._signer.dumps([
            page, cursor.read_time.isoformat(), cursor.total, cursor.reverse,
            cursor.boundary.decode("ascii"),
        ])

    def decode(self, page: int, token: str | None) -> HistoryCursor | None:
        """Expired or invalid links reopen the numbered page against live history."""
        if not token:
            return None
        try:
            target, stamp, total, reverse, boundary = self._signer.loads(
                token, max_age=int(_HISTORY_LIFETIME.total_seconds()),
            )
            at = datetime.fromisoformat(stamp)
        except (BadData, ValueError, TypeError):
            return None
        # Following a link signs another one, but never extends the snapshot.
        if page != target or not timedelta(0) <= datetime.now(UTC) - at < _HISTORY_LIFETIME:
            return None
        return HistoryCursor(at, total, reverse, boundary.encode("ascii"))
