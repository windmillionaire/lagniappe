from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities import types as models

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, UTC
import hashlib
import math
import re
from urllib.parse import parse_qs, urlsplit

from flask import abort, g, render_template, request
from flask_login import current_user

from config.datastore import decode_urlsafe_key
from lagniappe import CONFIG
from lagniappe.core.definitions import (
    Action,
    DEFERRED_JOB_HEARTBEAT_SECONDS,
    DeferredJobStatus,
    DeferredJobType,
    Resource,
)
from lagniappe.core.tools.database import analytics as analytics_database
from lagniappe.core.tools.ai.observability import (
    OUTCOME_LABELS,
    aggregate_records,
    operation_diagnostic_payload,
    reconcile_generation_records,
)
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs
from lagniappe.web import responses
from lagniappe.web.auth import load_session_user_root, permission

from . import analytics


PERIODS = {
    "today": "Today",
    "7d": "Last 7 Days",
    "30d": "Last 30 Days",
    "all": "All Time",
}
VALID_TABS = ("activity", "ai")
QUERY_LIMIT = 1000
DETAIL_LIMIT = 50
DELETE_BATCH_SIZE = 500
MAX_READ_SECONDS = 86_400
MAX_TIMING_MS = 60_000
MAX_CLICK_COUNT = 1_000
ALLOWED_COLOR_SCHEMES = frozenset({"dark", "light"})
ALLOWED_VIEWPORTS = frozenset({"mobile", "tablet", "desktop"})
_UTM_SOURCE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_BOT_UA_RE = re.compile(
    r"bot|crawl|spider|slurp|facebookexternalhit|whatsapp|telegrambot|slackbot|discordbot|headlesschrome|curl/|python-requests",
    re.IGNORECASE,
)
_COUNTRY_NAMES = {
    "AR": "Argentina",
    "AT": "Austria",
    "AU": "Australia",
    "BE": "Belgium",
    "BR": "Brazil",
    "CA": "Canada",
    "CH": "Switzerland",
    "CN": "China",
    "CZ": "Czechia",
    "DE": "Germany",
    "DK": "Denmark",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "GB": "United Kingdom",
    "HK": "Hong Kong",
    "IE": "Ireland",
    "IL": "Israel",
    "IN": "India",
    "IT": "Italy",
    "JP": "Japan",
    "KR": "South Korea",
    "MX": "Mexico",
    "NL": "Netherlands",
    "NO": "Norway",
    "NZ": "New Zealand",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SE": "Sweden",
    "SG": "Singapore",
    "TW": "Taiwan",
    "UA": "Ukraine",
    "US": "United States",
    "ZA": "South Africa",
}
VIEW_ACTIONS = ("view", "public_view")
ACTION_LABELS = {
    "view": "View",
    "public_view": "Public View",
    "login": "Login",
    "create": "Create",
    "update": "Update",
    "delete": "Delete",
}
ROUTE_ICON_KEYS = {
    "analytics": "analytics",
    "assets": "files",
    "automations": "automations",
    "categories": "category",
    "files": "files",
    "filters": ("filter", "list"),
    "forms": "form",
    "home": "home",
    "manual": "manual",
    "pages": "page",
    "process": "status",
    "projects": "project",
    "public": "public",
    "reference": "overview",
    "tasks": "tasks",
    "users": "group",
}
ROUTE_KINDS = {
    "assets": "file",
    "categories": "category",
    "files": "file",
    "filters": "page",
    "forms": "form",
    "home": "page",
    "manual": "page",
    "pages": "page",
    "process": "file",
    "projects": "project",
    "public": "page",
    "reference": "page",
    "tasks": "task",
    "users": "user",
}
class _ClearRetentionOption(TypedDict):
    label: str
    days: int | None


class _ActivityVisitor(TypedDict):
    name: str
    count: int
    label: str


class _ActivityGroup(TypedDict):
    action: str
    action_label: str
    title: str
    path: str
    count: int
    visitors: Counter[str]


class _ActivityDetail(TypedDict):
    action: str
    action_label: str
    title: str
    path: str
    count: int
    visitors: list[_ActivityVisitor]
    remaining_visitors: int


class _InflightAIRow(TypedDict):
    workflow: str
    stage: str
    provider_stage: str
    model: str
    requests: int
    age_seconds: int
    duration_seconds: int
    job_type: object
    attempt: object
    telemetry_id: object
    job_key: object
    stale: bool


class _RouteGroup(TypedDict):
    prefix: str
    label: str
    icon: str | tuple[str, str]
    kind: str
    count: int


CLEAR_RETENTION_OPTIONS: dict[str, _ClearRetentionOption] = {
    "7d": {
        "label": "Delete Records Older Than 7 Days",
        "days": 7,
    },
    "30d": {
        "label": "Delete Records Older Than 30 Days",
        "days": 30,
    },
    "90d": {
        "label": "Delete Records Older Than 90 Days",
        "days": 90,
    },
    "all": {
        "label": "Delete All Records",
        "days": None,
    },
}


@analytics.before_request
def _no_cache():
    g.NO_CACHE = True


def enabled() -> bool:
    return bool(getattr(CONFIG, "ANALYTICS", False))


def ai_enabled() -> bool:
    return bool(getattr(CONFIG, "AI_OBSERVABILITY", False))


def _period(value):
    return value if value in PERIODS else "7d"


def _active_tab(
    value: str | None, *, analytics_enabled: bool, ai_observability_enabled: bool
) -> str:
    if analytics_enabled and ai_observability_enabled:
        return value if value in VALID_TABS else "activity"
    return "activity" if analytics_enabled else "ai"


def _bounded_str(value: object, max_len: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_len]


def _bounded_int(
    value: object, *, minimum: int = 0, maximum: int
) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return None
        parsed = round(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = round(float(text))
        except ValueError:
            return None
    else:
        return None
    return max(minimum, min(maximum, parsed))


def _parse_user_agent(user_agent: str) -> tuple[str, str, str]:
    """Return coarse ``(device_type, browser, os_family)`` buckets without storing raw UA."""
    ua = user_agent.strip()
    if not ua:
        return "", "", ""

    if _BOT_UA_RE.search(ua):
        device_type = "Bot"
    elif "iPad" in ua or "Tablet" in ua or ("Android" in ua and "Mobile" not in ua):
        device_type = "Tablet"
    elif any(token in ua for token in ("Mobile", "iPhone", "iPod", "Android")):
        device_type = "Mobile"
    else:
        device_type = "Desktop"

    if "Edg/" in ua or "EdgiOS/" in ua or "EdgA/" in ua:
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "SamsungBrowser/" in ua:
        browser = "Samsung"
    elif "Firefox/" in ua or "FxiOS/" in ua:
        browser = "Firefox"
    elif "Chrome/" in ua or "CriOS/" in ua:
        browser = "Chrome"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        browser = "Other"

    if any(token in ua for token in ("iPhone", "iPad", "iPod")):
        os_family = "iOS"
    elif "Android" in ua:
        os_family = "Android"
    elif "CrOS" in ua:
        os_family = "ChromeOS"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        os_family = "macOS"
    elif "Windows" in ua:
        os_family = "Windows"
    elif "Linux" in ua:
        os_family = "Linux"
    else:
        os_family = "Other"

    return device_type, browser, os_family


def _request_geo() -> tuple[str, str]:
    country = (request.headers.get("X-AppEngine-Country") or "").strip().upper()
    if len(country) != 2 or not country.isalpha() or country == "ZZ":
        return "", ""
    region = (request.headers.get("X-AppEngine-Region") or "").strip().lower()[:16]
    if region in {"?", "zz"}:
        region = ""
    return country, region


def _daily_visitor_hash(created: datetime) -> str:
    """Compute a cookie-free daily-rotating visitor hash without persisting IP or UA."""
    forwarded = (request.headers.get("X-Forwarded-For") or "").split(",", 1)[0].strip()
    client_ip = forwarded or (request.remote_addr or "").strip()
    user_agent = (request.headers.get("User-Agent") or "").strip()
    if not client_ip and not user_agent:
        return ""
    seed = f"{CONFIG.SECRET_KEY}:{created.date().isoformat()}:{client_ip}:{user_agent}"
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def _normalize_host(raw: str) -> str:
    host = raw.strip().lower().split(":", 1)[0]
    return host.removeprefix("www.")


def _referrer_source(referrer: str, query: str, *, site_host: str = "") -> str:
    if referrer:
        try:
            host = _normalize_host(urlsplit(referrer).hostname or "")
        except ValueError:
            host = ""
        if host:
            if site_host and host == _normalize_host(site_host):
                return "Internal"
            return host
    if query:
        params = parse_qs(query.lstrip("?"), keep_blank_values=False)
        for key in ("utm_source", "ref"):
            values = params.get(key)
            if values:
                candidate = values[0].strip()
                if _UTM_SOURCE_RE.match(candidate):
                    return candidate.lower()
    return "Direct"


def _format_duration(seconds: float | int | None) -> str | None:
    if seconds is None:
        return None
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total}s"
    minutes, rem_seconds = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {rem_seconds:02d}s" if rem_seconds else f"{minutes}m"
    hours, rem_minutes = divmod(minutes, 60)
    return f"{hours}h {rem_minutes:02d}m"


def _percentile(values: Sequence[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    weight = rank - low
    return round(ordered[low] * (1 - weight) + ordered[high] * weight)


def _country_label(code: str) -> str:
    return _COUNTRY_NAMES.get(code, code)


def _event_action(event: Mapping[str, object]) -> str:
    """Use the same default for incoming events and legacy rows without an action."""
    return _bounded_str(event.get("action"), 32) or "view"


def _event_datetime(event: Mapping[str, object]) -> datetime | None:
    raw = event.get("created")
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    return None


def _build_timeline(
    events, period: str, now: datetime
) -> tuple[list[dict[str, object]], int]:
    views = []
    for event in events:
        action = _event_action(event)
        if action in VIEW_ACTIONS and (created := _event_datetime(event)) is not None:
            views.append((created, action))

    buckets: list[tuple[str, str, str]] = []
    counts: Counter[str] = Counter()
    public_counts: Counter[str] = Counter()

    if period == "today":
        day_prefix = now.strftime("%Y-%m-%d")
        for hour in range(24):
            key = f"{day_prefix} {hour:02d}"
            axis = f"{hour:02d}h" if hour % 6 == 0 or hour == 23 else ""
            buckets.append((key, axis, f"{hour:02d}:00 UTC"))
        for created, action in views:
            key = created.strftime("%Y-%m-%d %H")
            counts[key] += 1
            if action == "public_view":
                public_counts[key] += 1
    elif period in {"7d", "30d"}:
        days = _PERIOD_DAYS[period]
        start_day = _first_day(now, days).date()
        for offset in range(days):
            day = start_day + timedelta(days=offset)
            key = day.isoformat()
            show_axis = days == 7 or offset in {0, 9, 19, days - 1}
            axis = day.strftime("%b %d") if show_axis else ""
            buckets.append((key, axis, day.strftime("%b %d, %Y")))
        for created, action in views:
            key = created.date().isoformat()
            counts[key] += 1
            if action == "public_view":
                public_counts[key] += 1
    else:
        dated = [(created.date(), action) for created, action in views]
        if not dated:
            return [], 0
        min_day = min(day for day, _ in dated)
        max_day = max(day for day, _ in dated)
        span_days = (max_day - min_day).days + 1
        if span_days <= 30:
            for offset in range(span_days):
                day = min_day + timedelta(days=offset)
                key = day.isoformat()
                show_axis = span_days <= 10 or offset in {0, span_days // 2, span_days - 1}
                buckets.append((key, day.strftime("%b %d") if show_axis else "", day.strftime("%b %d, %Y")))
            for day, action in dated:
                key = day.isoformat()
                counts[key] += 1
                if action == "public_view":
                    public_counts[key] += 1
        else:
            step = math.ceil(span_days / 24)
            bucket_starts = [
                min_day + timedelta(days=offset)
                for offset in range(0, span_days, step)
            ]
            for index, start_b in enumerate(bucket_starts):
                end_b = min(max_day, start_b + timedelta(days=step - 1))
                key = start_b.isoformat()
                show_axis = index in {0, len(bucket_starts) // 2, len(bucket_starts) - 1}
                axis = start_b.strftime("%b %d") if show_axis else ""
                title = (
                    f"{start_b.strftime('%b %d')}–{end_b.strftime('%b %d, %Y')}"
                    if start_b != end_b
                    else start_b.strftime("%b %d, %Y")
                )
                buckets.append((key, axis, title))
            for day, action in dated:
                bucket_index = min((day - min_day).days // step, len(bucket_starts) - 1)
                key = bucket_starts[bucket_index].isoformat()
                counts[key] += 1
                if action == "public_view":
                    public_counts[key] += 1

    peak = max((counts[key] for key, _, _ in buckets), default=0)
    rows: list[dict[str, object]] = []
    for key, axis, title in buckets:
        count = counts[key]
        public_count = public_counts[key]
        pct = max(4, round((count / peak) * 100)) if count > 0 and peak > 0 else 0
        rows.append(
            {
                "label": axis,
                "title": title,
                "count": count,
                "public_count": public_count,
                "pct": pct,
            }
        )
    return rows, peak


_PERIOD_DAYS = {"today": 1, "7d": 7, "30d": 30}


def _first_day(now: datetime, days: int) -> datetime:
    return datetime.combine(now.date(), time.min, tzinfo=UTC) - timedelta(days=days - 1)


def _period_start(period: str, now: datetime | None = None) -> datetime | None:
    days = _PERIOD_DAYS.get(period)
    return _first_day(now or datetime.now(UTC), days) if days else None


def _route_prefix(path):
    parts = [p for p in (path or "/").split("/") if p]
    return parts[0] if parts else "home"


def _action_label(action):
    return ACTION_LABELS.get(action, action.replace("_", " ").title())


def _route_icon(prefix):
    key = ROUTE_ICON_KEYS.get(prefix, "analytics")
    return ".".join(key) if isinstance(key, tuple) else key or "analytics"


def _activity_key(event):
    action = _event_action(event)
    identity = (
        event.get("entity_key")
        or event.get("entity_hash")
        or event.get("public_id")
        or event.get("path")
        or "/"
    )
    return (action, identity)


def _activity_title(event):
    return event.get("page_title") or event.get("path") or "Untitled"


def _visitor_label(event):
    return event.get("user_name") or event.get("user_email") or "Public visitor"


def _activity_details(events, limit=DETAIL_LIMIT):
    grouped: dict[object, _ActivityGroup] = {}
    for event in events:
        key = _activity_key(event)
        if key not in grouped:
            action, _ = key
            grouped[key] = {
                "action": action,
                "action_label": _action_label(action),
                "title": _activity_title(event),
                "path": event.get("path") or "",
                "count": 0,
                "visitors": Counter(),
            }

        detail = grouped[key]
        detail["count"] += 1
        detail["visitors"][_visitor_label(event)] += 1

    details: list[_ActivityDetail] = []
    for detail in grouped.values():
        visitors = detail["visitors"]
        top_visitors: list[_ActivityVisitor] = [
            {
                "name": name,
                "count": count,
                "label": f"{name} ({count})" if count > 1 else name,
            }
            for name, count in visitors.most_common(4)
        ]
        remaining = max(len(visitors) - len(top_visitors), 0)
        details.append(
            {
                "action": detail["action"],
                "action_label": detail["action_label"],
                "title": detail["title"],
                "path": detail["path"],
                "count": detail["count"],
                "visitors": top_visitors,
                "remaining_visitors": remaining,
            }
        )

    details.sort(key=lambda detail: (-detail["count"], detail["title"].lower()))
    return details[:limit]


def _save_event(data):
    if not enabled():
        return None

    path = _bounded_str(data.get("path") or request.path, 256) or "/"
    if _route_prefix(path) in {"analytics", "api", "mcp", "l"}:
        return None

    created = datetime.now(UTC)
    referrer = _bounded_str(data.get("referrer"), 512)
    query = _bounded_str(data.get("query"), 512)
    device_type, browser, os_family = _parse_user_agent(
        request.headers.get("User-Agent") or ""
    )
    country, region = _request_geo()
    color_scheme = _bounded_str(data.get("color_scheme"), 16).lower()
    if color_scheme not in ALLOWED_COLOR_SCHEMES:
        color_scheme = ""
    viewport = _bounded_str(data.get("viewport"), 16).lower()
    if viewport not in ALLOWED_VIEWPORTS:
        viewport = ""

    record: dict[str, object] = {
        "created": created,
        "action": _event_action(data),
        "route_prefix": _bounded_str(data.get("route_prefix"), 64)
        or _route_prefix(path),
        "path": path,
        "query": query,
        "page_title": _bounded_str(data.get("page_title"), 256),
        "view_kind": _bounded_str(data.get("view_kind"), 64),
        "entity_key": _bounded_str(data.get("entity_key"), 256),
        "entity_hash": _bounded_str(data.get("entity_hash"), 64),
        "index": _bounded_str(data.get("index"), 64),
        "user_key": _bounded_str(data.get("user_key"), 256),
        "user_hash": _bounded_str(data.get("user_hash"), 64),
        "user_name": _bounded_str(data.get("user_name"), 128),
        "user_email": _bounded_str(data.get("user_email"), 256),
        "public_id": _bounded_str(data.get("public_id"), 128),
        "referrer": referrer,
        "navigation_type": _bounded_str(data.get("navigation_type"), 32),
        "visitor_hash": _daily_visitor_hash(created),
        "country": country,
        "region": region,
        "device_type": device_type,
        "browser": browser,
        "os_family": os_family,
        "color_scheme": color_scheme,
        "viewport": viewport,
    }

    optional_ints = (
        ("read_seconds", _bounded_int(data.get("read_seconds"), maximum=MAX_READ_SECONDS)),
        ("scroll_depth", _bounded_int(data.get("scroll_depth"), maximum=100)),
        ("ttfb_ms", _bounded_int(data.get("ttfb_ms"), minimum=1, maximum=MAX_TIMING_MS)),
        ("lcp_ms", _bounded_int(data.get("lcp_ms"), minimum=1, maximum=MAX_TIMING_MS)),
        ("toc_clicks", _bounded_int(data.get("toc_clicks"), maximum=MAX_CLICK_COUNT)),
        ("outbound_clicks", _bounded_int(data.get("outbound_clicks"), maximum=MAX_CLICK_COUNT)),
    )
    for field, parsed in optional_ints:
        if parsed is not None:
            record[field] = parsed

    return analytics_database.create_event(record)


def record_login(user: models.User, provider: str | None = None) -> None:
    if not enabled() or not user:
        return

    _save_event(
        {
            "action": "login",
            "route_prefix": "users",
            "path": request.path,
            "page_title": "Login",
            "user_key": getattr(user, "urlsafe_key", ""),
            "user_hash": getattr(user, "hash", ""),
            "user_name": getattr(user, "name", ""),
            "user_email": getattr(user, "email", ""),
            "navigation_type": provider or "",
        }
    )


def _events(period, prefix=None, limit=QUERY_LIMIT, *, now=None):
    events = analytics_database.events(start=_period_start(period, now), limit=limit)
    if prefix:
        events = [event for event in events if event.get("route_prefix") == prefix]
    return events


def _ai_records(period, limit=QUERY_LIMIT, *, now=None):
    return analytics_database.ai_observability_records(
        start=_period_start(period, now),
        limit=limit,
    )


def _inflight_ai_records(records, job_keys_by_telemetry=None):
    """Project privacy-bounded live generations without payload content."""
    rows: list[_InflightAIRow] = []
    now = datetime.now(UTC)
    job_keys_by_telemetry = job_keys_by_telemetry or {}
    for record in records:
        if record.get("state") != "running":
            continue
        updated = record.get("updated") or record.get("created")
        if updated and updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        age = max(int((now - updated).total_seconds()), 0) if updated else 0
        rows.append(
            {
                "workflow": record.get("workflow") or "unknown",
                "stage": record.get("stage") or "unknown",
                "provider_stage": record.get("active_provider_stage") or "unknown",
                "model": record.get("resolved_model") or "unknown",
                "requests": int(record.get("provider_requests") or 0),
                "age_seconds": age,
                "duration_seconds": max(
                    int(record.get("duration_ms") or 0) // 1000,
                    0,
                ),
                "job_type": record.get("deferred_job_type"),
                "attempt": record.get("deferred_job_attempt"),
                "telemetry_id": record.get("telemetry_id"),
                "job_key": job_keys_by_telemetry.get(record.get("telemetry_id")),
                "stale": age >= DEFERRED_JOB_HEARTBEAT_SECONDS * 2,
            }
        )
    rows.sort(key=lambda row: -row["age_seconds"])
    return rows[:50]


def _recent_operation(key):
    for operation in DeferredJobs.recent(limit=250):
        if operation.get("key") == key:
            return operation
    abort(404)


def _clear_cutoff(retention):
    option = CLEAR_RETENTION_OPTIONS.get(retention)
    if option is None:
        abort(400)

    days = option["days"]
    if days is None:
        return None

    return datetime.now(UTC) - timedelta(days=days)


def _delete_events(retention, batch_size=DELETE_BATCH_SIZE):
    return analytics_database.delete_events(
        before=_clear_cutoff(retention),
        batch_size=batch_size,
    )


def _delete_ai_records(retention, batch_size=DELETE_BATCH_SIZE):
    return analytics_database.delete_ai_observability(
        before=_clear_cutoff(retention),
        batch_size=batch_size,
    )


def _breakdown_rows(
    counter: Counter[str], *, total: int, limit: int = 8, label_fn=None
) -> list[dict[str, object]]:
    if not counter or total <= 0:
        return []
    return [
        {
            "key": key,
            "label": label_fn(key) if label_fn else key,
            "count": count,
            "pct": round((count / total) * 100),
        }
        for key, count in counter.most_common(limit)
    ]


def _dashboard(
    events,
    *,
    period: str = "7d",
    now: datetime | None = None,
    exact_total: int | None = None,
    site_host: str = "",
):
    now = now or datetime.now(UTC)
    first_day = now.date()
    resolved_total = exact_total if exact_total is not None else len(events)
    limited = resolved_total > len(events) or (
        exact_total is None and len(events) >= QUERY_LIMIT
    )
    action_counts: Counter[str] = Counter()
    known_users = {
        event.get("user_hash") or event.get("user_email")
        for event in events
        if event.get("user_hash") or event.get("user_email")
    }
    visitor_days: set[tuple[date, str]] = set()
    top_pages: Counter[str] = Counter()
    page_display: dict[str, tuple[str, str, bool]] = {}
    page_display_created: dict[str, datetime | None] = {}
    page_visitor_days: dict[str, set[tuple[date, str]]] = defaultdict(set)
    page_reads: dict[str, list[int]] = defaultdict(list)
    page_scrolls: dict[str, list[int]] = defaultdict(list)

    referrers: Counter[str] = Counter()
    countries: Counter[str] = Counter()
    devices: Counter[str] = Counter()
    browsers: Counter[str] = Counter()
    color_schemes: Counter[str] = Counter()

    read_seconds_list: list[int] = []
    scroll_depths: list[int] = []
    ttfb_values: list[int] = []
    lcp_values: list[int] = []
    toc_clicks = 0
    outbound_clicks = 0
    view_event_count = 0

    for event in events:
        action = _event_action(event)
        action_counts[action] += 1
        created = None if limited else _event_datetime(event)
        if period == "all" and created is not None:
            first_day = min(first_day, created.date())

        if action in VIEW_ACTIONS:
            view_event_count += 1
            path = str(event.get("path") or "/")
            label = str(event.get("page_title") or path or "Untitled")
            public_id = str(event.get("public_id") or "").strip()
            page_key = f"public:{public_id}" if public_id else f"path:{path}"
            is_public_event = bool(
                public_id or action == "public_view" or path.startswith("/public")
            )
            event_created = _event_datetime(event)
            prev_created = page_display_created.get(page_key)
            if page_key not in page_display or (
                event_created is not None
                and (prev_created is None or event_created > prev_created)
            ):
                page_display[page_key] = (path, label, is_public_event)
                page_display_created[page_key] = event_created
            top_pages[page_key] += 1
            visitor_id = (
                event.get("visitor_hash")
                or event.get("user_hash")
                or event.get("user_email")
            )
            if visitor_id and created is not None:
                # Older records can have a stable user identifier instead of a daily hash.
                visitor_day = (created.date(), str(visitor_id))
                visitor_days.add(visitor_day)
                page_visitor_days[page_key].add(visitor_day)

            source = _referrer_source(
                str(event.get("referrer") or ""),
                str(event.get("query") or ""),
                site_host=site_host,
            )
            referrers[source] += 1

            read_sec = _bounded_int(
                event.get("read_seconds"), maximum=MAX_READ_SECONDS
            )
            if read_sec is not None:
                read_seconds_list.append(read_sec)
                page_reads[page_key].append(read_sec)

            scroll = _bounded_int(event.get("scroll_depth"), maximum=100)
            if scroll is not None:
                scroll_depths.append(scroll)
                page_scrolls[page_key].append(scroll)

            ttfb = _bounded_int(
                event.get("ttfb_ms"), minimum=1, maximum=MAX_TIMING_MS
            )
            if ttfb is not None:
                ttfb_values.append(ttfb)

            lcp = _bounded_int(
                event.get("lcp_ms"), minimum=1, maximum=MAX_TIMING_MS
            )
            if lcp is not None:
                lcp_values.append(lcp)

            toc_clicks += _bounded_int(
                event.get("toc_clicks"), maximum=MAX_CLICK_COUNT
            ) or 0
            outbound_clicks += _bounded_int(
                event.get("outbound_clicks"), maximum=MAX_CLICK_COUNT
            ) or 0

        country = str(event.get("country") or "").strip().upper()
        if country:
            countries[country] += 1
        device = str(event.get("device_type") or "").strip()
        if device:
            devices[device] += 1
        elif viewport := str(event.get("viewport") or "").strip().title():
            devices[viewport] += 1
        browser = str(event.get("browser") or "").strip()
        if browser:
            browsers[browser] += 1
        scheme = str(event.get("color_scheme") or "").strip().title()
        if scheme in {"Dark", "Light"}:
            color_schemes[scheme] += 1

    grouped = defaultdict(list)
    for event in events:
        grouped[event.get("route_prefix") or "home"].append(event)

    groups: list[_RouteGroup] = [
        {
            "prefix": prefix,
            "label": prefix.replace("-", " ").replace("_", " ").title(),
            "icon": _route_icon(prefix),
            "kind": ROUTE_KINDS.get(prefix, "page"),
            "count": len(prefix_events),
        }
        for prefix, prefix_events in grouped.items()
    ]
    groups.sort(key=lambda group: (-group["count"], group["prefix"]))

    scroll_count = len(scroll_depths)
    scroll_funnel = (
        [
            {
                "label": f"{threshold}%+",
                "count": (reached := sum(1 for depth in scroll_depths if depth >= threshold)),
                "pct": round((reached / scroll_count) * 100),
            }
            for threshold in (25, 50, 75, 90)
        ]
        if scroll_count
        else []
    )
    median_read_seconds = _percentile(read_seconds_list, 0.5)
    avg_scroll_depth = (
        round(sum(scroll_depths) / scroll_count) if scroll_count else None
    )
    completion_rate = (
        round(
            (sum(1 for depth in scroll_depths if depth >= 75) / scroll_count)
            * 100
        )
        if scroll_count
        else None
    )

    # Include quiet days, starting at the first retained event for All Time.
    days = _PERIOD_DAYS.get(period, (now.date() - first_day).days + 1)
    top_page_rows = []
    for page_key, count in top_pages.most_common(8):
        path, title, is_public_page = page_display[page_key]
        reads = page_reads[page_key]
        scrolls = page_scrolls[page_key]
        safe_href = (
            path if path.startswith("/") and not path.startswith("//") else None
        )
        top_page_rows.append(
            {
                "path": path,
                "title": title,
                "href": safe_href,
                "is_public": is_public_page,
                "count": count,
                "avg_daily_visitors": (
                    None if limited else len(page_visitor_days[page_key]) / days
                ),
                "median_read_label": _format_duration(_percentile(reads, 0.5)),
                "avg_scroll_depth": (
                    round(sum(scrolls) / len(scrolls)) if scrolls else None
                ),
            }
        )

    timeline, timeline_max = _build_timeline(events, period, now)

    return {
        "total": resolved_total,
        "sampled_total": len(events),
        "limited": limited,
        "page_views": action_counts.get("view", 0),
        "public_views": action_counts.get("public_view", 0),
        "logins": action_counts.get("login", 0),
        "known_users": len(known_users),
        "avg_daily_visitors": None if limited else len(visitor_days) / days,
        "top_pages": top_page_rows,
        "top_referrers": _breakdown_rows(
            referrers, total=view_event_count, limit=8
        ),
        "countries": _breakdown_rows(
            countries,
            total=sum(countries.values()),
            limit=8,
            label_fn=_country_label,
        ),
        "devices": _breakdown_rows(
            devices, total=sum(devices.values()), limit=4
        ),
        "browsers": _breakdown_rows(
            browsers, total=sum(browsers.values()), limit=6
        ),
        "color_schemes": _breakdown_rows(
            color_schemes, total=sum(color_schemes.values()), limit=2
        ),
        "engagement": {
            "samples": max(len(read_seconds_list), scroll_count),
            "median_read_seconds": median_read_seconds,
            "median_read_label": _format_duration(median_read_seconds),
            "avg_scroll_depth": avg_scroll_depth,
            "completion_rate": completion_rate,
            "scroll_funnel": scroll_funnel,
            "toc_clicks": toc_clicks,
            "outbound_clicks": outbound_clicks,
        },
        "performance": {
            "samples": max(len(ttfb_values), len(lcp_values)),
            "p50_ttfb_ms": _percentile(ttfb_values, 0.5),
            "p95_ttfb_ms": _percentile(ttfb_values, 0.95),
            "p50_lcp_ms": _percentile(lcp_values, 0.5),
            "p95_lcp_ms": _percentile(lcp_values, 0.95),
        },
        "timeline": timeline,
        "timeline_max": timeline_max,
        "groups": groups,
    }


def _activity_context(period: str, now: datetime) -> dict[str, object]:
    events = _events(period, now=now)
    exact_total: int | None = None
    if len(events) >= QUERY_LIMIT:
        try:
            exact_total = analytics_database.count_events(
                start=_period_start(period, now)
            )
        except Exception:
            exact_total = None
    return {
        "dashboard": _dashboard(
            events, period=period, now=now, exact_total=exact_total, site_host=request.host or "",
        ),
    }


def _operation_label(operation: Mapping[str, object]) -> str:
    job_type = str(operation.get("type") or "")
    if job_type == DeferredJobType.DOCUMENT_AI.value:
        source_widget = str(operation.get("source_widget") or "")
        if source_widget.startswith("document-ai:image"):
            return "Document Image Generation"
        return "Document Text Generation"
    if job_type == DeferredJobType.REPORT_AI.value:
        operation_id = str(operation.get("operation_id") or "")
        if operation_id.startswith("ai-email/report/"):
            return "Email Plan"
        return "Report"
    return job_type.replace("-", " ").title()


def _ai_context(period: str, now: datetime) -> dict[str, object]:
    ai_records = _ai_records(period, now=now)
    deferred_operations = DeferredJobs.recent(limit=100)
    ai_records = reconcile_generation_records(ai_records, deferred_operations)
    job_keys_by_telemetry = {
        operation.get("telemetry_id"): operation.get("key")
        for operation in deferred_operations
        if operation.get("telemetry_id") and operation.get("key")
    }
    completed_ai_records = [
        record for record in ai_records if record.get("state") != "running"
    ]
    ai_records_by_telemetry = defaultdict(list)
    for record in reversed(ai_records):
        if record.get("telemetry_id"):
            ai_records_by_telemetry[record["telemetry_id"]].append(record)
    deferred_operations = [
        {**operation, "display_label": _operation_label(operation)}
        for operation in deferred_operations
        if (
            operation.get("type") != DeferredJobType.REPORT_EXECUTION.value
            or ai_records_by_telemetry.get(operation.get("telemetry_id"))
        )
        and not (
            operation.get("type") == DeferredJobType.EMAIL_INGEST.value
            and operation.get("status") == DeferredJobStatus.SUCCEEDED.value
            and not ai_records_by_telemetry.get(operation.get("telemetry_id"))
        )
    ]
    own_report_keys = set()
    for operation in deferred_operations:
        refs = operation.get("input_refs")
        report_ref = refs.get("report") if isinstance(refs, dict) else None
        if not isinstance(report_ref, dict) or not isinstance(report_key := report_ref.get("id"), str):
            continue
        try:
            if decode_urlsafe_key(report_key).parent == current_user.key:
                own_report_keys.add(report_key)
        except ValueError:
            pass
    return {
        "ai_dashboard": aggregate_records(completed_ai_records, query_limit=QUERY_LIMIT),
        "ai_inflight": _inflight_ai_records(
            ai_records, job_keys_by_telemetry=job_keys_by_telemetry,
        ),
        "deferred_operations": deferred_operations,
        "ai_records_by_telemetry": ai_records_by_telemetry,
        "ai_outcome_labels": OUTCOME_LABELS,
        "own_report_keys": own_report_keys,
    }


@analytics.route("/", methods=["GET"])
@permission(Resource.SITE, Action.EDIT)
def index() -> ResponseReturnValue:
    analytics_enabled = enabled()
    ai_observability_enabled = ai_enabled()
    if not analytics_enabled and not ai_observability_enabled:
        abort(404)

    period = _period(request.args.get("period"))
    active_tab = _active_tab(
        request.args.get("tab"),
        analytics_enabled=analytics_enabled,
        ai_observability_enabled=ai_observability_enabled,
    )
    now = datetime.now(UTC)
    context = _ai_context(period, now) if active_tab == "ai" else _activity_context(period, now)
    show_tabs = analytics_enabled and ai_observability_enabled
    return (
        render_template(
            "analytics/index.html",
            active_tab=active_tab,
            show_tabs=show_tabs,
            tabs=VALID_TABS if show_tabs else (active_tab,),
            period=period,
            periods=PERIODS,
            retention_options=CLEAR_RETENTION_OPTIONS,
            query_limit=QUERY_LIMIT,
            **context,
        ),
        200,
    )


@analytics.route("/ai/operations/<job_id>.json", methods=["GET"])
@permission(Resource.SITE, Action.EDIT, no_store=True)
def operation_diagnostic(job_id: str) -> ResponseReturnValue:
    """Return one transferable, privacy-bounded job/provider snapshot."""
    if not ai_enabled():
        abort(404)

    operation = _recent_operation(job_id)
    records = _ai_records("all")
    return responses.json_response(
        operation_diagnostic_payload(operation, records, query_limit=QUERY_LIMIT)
    )


@analytics.route("/events/<prefix>", methods=["GET"])
@permission(Resource.SITE, Action.EDIT)
def events(prefix: str) -> ResponseReturnValue:
    if not enabled():
        abort(404)

    period = _period(request.args.get("period"))
    return (
        render_template(
            "analytics/events.html",
            activities=_activity_details(_events(period, prefix=prefix)),
        ),
        200,
    )


@analytics.route("/clear/<retention>", methods=["DELETE"])
@permission(Resource.SITE, Action.EDIT)
def clear_records(retention: str) -> ResponseReturnValue:
    if not enabled():
        abort(404)

    deleted = _delete_events(retention)
    return responses.json_response(
        {
            "deleted": deleted,
            "retention": retention,
            "label": CLEAR_RETENTION_OPTIONS[retention]["label"],
        }
    )


@analytics.route("/ai/clear/<retention>", methods=["DELETE"])
@permission(Resource.SITE, Action.EDIT)
def clear_ai_records(retention: str) -> ResponseReturnValue:
    if not ai_enabled():
        abort(404)

    deleted = _delete_ai_records(retention)
    jobs_deleted = DeferredJobs.delete_terminal(before=_clear_cutoff(retention))
    return responses.json_response(
        {
            "dataset": "ai",
            "deleted": deleted,
            "jobs_deleted": jobs_deleted,
            "retention": retention,
            "label": CLEAR_RETENTION_OPTIONS[retention]["label"],
        }
    )


@analytics.route("/track", methods=["POST"])
def track() -> ResponseReturnValue:
    if not enabled():
        abort(404)

    data = request.get_json(silent=True) or {}
    action = _event_action(data)
    user = load_session_user_root()
    if action in VIEW_ACTIONS and getattr(
        user, "is_admin", getattr(user, "is_owner", False)
    ):
        return responses.ok()

    if getattr(user, "is_authenticated", False):
        data.update(
            {
                "user_key": getattr(user, "urlsafe_key", ""),
                "user_hash": getattr(user, "hash", ""),
                "user_name": getattr(user, "name", ""),
                "user_email": getattr(user, "email", ""),
            }
        )

    _save_event(data)
    return responses.ok()
