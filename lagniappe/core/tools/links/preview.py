"""Text-only metadata previews for editor links."""

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.user import User
    from lagniappe.core.entities.project import Project
    from urllib.parse import ParseResult

from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

from lagniappe import CONFIG
from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.page_public import (
    normalize_public_settings,
    normalize_public_slug,
)
from lagniappe.core.tools.database import get as database_get, public_slugs
from ..http import HTML_METADATA_POLICY, OutboundStatus, fetch_user_content
from . import metadata as link_metadata

class RoutePreview(TypedDict, total=False):
    recognized: bool
    entity: Entity | None
    kind: str
    title: str | None
    description: str | None
    public: bool


ALLOWED_EXTERNAL_SCHEMES = {"http", "https"}
DIRECT_ENTITY_ROUTES = {
    "categories": ("category",),
    "files": ("file",),
    "forms": ("form",),
    "pages": ("page",),
    "projects": ("project",),
    "tasks": ("task",),
}
RESTRICTED_TITLE = "Access Restricted"
RESTRICTED_DESCRIPTION = "You do not have access to preview this link."


class PreviewError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _parse_url(value, base_url=None):
    try:
        return urlparse(urljoin(base_url or "http://localhost/", value))
    except ValueError as error:
        raise PreviewError("Invalid URL") from error


def _is_internal_url(parsed, base_url=None):
    base = urlparse(base_url or "")
    if not parsed.netloc:
        return not parsed.scheme
    return (
        parsed.scheme in ALLOWED_EXTERNAL_SCHEMES
        and bool(base.netloc)
        and parsed.netloc == base.netloc
    )


def _configured_hostnames():
    hosts = set()
    custom_domain = getattr(CONFIG, "CUSTOM_DOMAIN", None)
    if custom_domain:
        parsed = urlparse(
            custom_domain
            if "://" in custom_domain
            else f"https://{custom_domain}"
        )
        if parsed.hostname:
            hosts.add(parsed.hostname.lower())

    return hosts


def _is_app_url(parsed, base_url=None):
    if _is_internal_url(parsed, base_url=base_url):
        return True
    if parsed.scheme not in ALLOWED_EXTERNAL_SCHEMES or not parsed.hostname:
        return False

    return parsed.hostname.lower() in _configured_hostnames()


def _internal_url(parsed):
    path = parsed.path or "/"
    return urlunparse(("", "", path, "", parsed.query, parsed.fragment))


def _external_url(parsed):
    path = parsed.path or "/"
    return urlunparse((parsed.scheme, parsed.netloc, path, "", parsed.query, ""))


def _display_url(parsed, internal=False):
    if internal:
        return _internal_url(parsed)

    path = parsed.path if parsed.path and parsed.path != "/" else ""
    return f"{parsed.netloc}{path}{('?' + parsed.query) if parsed.query else ''}"


def _route_parts(path):
    return [part for part in path.split("/") if part]


def _restricted_preview(parsed, kind="internal"):
    return {
        "title": RESTRICTED_TITLE,
        "description": RESTRICTED_DESCRIPTION,
        "url": _internal_url(parsed),
        "display_url": _display_url(parsed, internal=True),
        "kind": kind,
        "internal": True,
    }


def _status_route_preview(
    project_key: str,
    task_key: str,
    parsed: ParseResult,
    *,
    default_completed: str | None = "false",
) -> RoutePreview:
    project = Entities.fetch_one(project_key, request=Fetch.direct())
    if not project or project.kind != "project":
        return {"recognized": True, "entity": None, "kind": "project"}

    project = cast("Project", project)
    model = next(
        (model for model in project.model_tasks if model.urlsafe_key == task_key),
        None,
    )
    query = parse_qs(parsed.query)
    raw_completed = query.get("completed", [default_completed])[0]
    if raw_completed == "true":
        title = f"Completed {model.name}" if model else "Completed Tasks"
    elif raw_completed == "false":
        title = f"In Progress {model.name}" if model else "In Progress Tasks"
    else:
        title = model.name if model else project.name

    return {
        "recognized": True,
        "entity": project,
        "kind": "project",
        "title": title,
        "description": f"{project.name} task status",
    }


def _public_file_route_preview(parts: list[str]) -> RoutePreview:
    if (
        len(parts) < 3
        or len(parts) > 4
        or (len(parts) == 4 and parts[3] not in {"content", "download"})
    ):
        return {"recognized": True, "entity": None, "kind": "file"}

    rows = database_get.public_files(parts[2])
    if not rows:
        return {"recognized": True, "entity": None, "kind": "file"}

    candidates = Entities.fetch(
        *rows,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )
    file = next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, Entities.FILE)
            and candidate.active
            and candidate.is_public
            and candidate.is_publishable
            and not candidate.restricted_to
        ),
        None,
    )
    if not file:
        return {"recognized": True, "entity": None, "kind": "file"}
    if len(parts) == 4 and parts[3] == "download" and file.is_artifact:
        return {"recognized": True, "entity": None, "kind": "file"}

    file = cast("File", file)
    settings = normalize_public_settings(getattr(file, "public_settings", None))
    title = (
        settings["title"]
        or file.name
        or getattr(file, "filename", None)
        or "Public File"
    )
    summary = (getattr(file, "summary", None) or "").strip()[:300].strip()
    description = settings["description"] or summary or None
    return {
        "recognized": True,
        "entity": file,
        "kind": "file",
        "title": title,
        "description": description,
        "public": True,
    }


def _public_page_route_preview(parts: list[str]) -> RoutePreview:
    if len(parts) != 3:
        return {"recognized": True, "entity": None, "kind": "page"}

    rows = database_get.public_pages(parts[2])
    if not rows:
        return {"recognized": True, "entity": None, "kind": "page"}

    candidates = Entities.fetch(
        *rows,
        request=Fetch.nested(
            because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
        ),
    )
    page = next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, Entities.PAGE)
            and candidate.active
            and candidate.is_public
            and not candidate.restricted_to
        ),
        None,
    )
    if not page:
        return {"recognized": True, "entity": None, "kind": "page"}

    page = cast("Page", page)
    settings = normalize_public_settings(getattr(page, "public_settings", None))
    title = settings["title"] or page.name
    description = settings["description"] or None
    return {
        "recognized": True,
        "entity": page,
        "kind": "page",
        "title": title,
        "description": description,
        "public": True,
    }


def _public_slug_route_preview(slug: str) -> RoutePreview:
    try:
        normalized = normalize_public_slug(slug)
    except ValidationError:
        return {"recognized": True, "entity": None, "kind": "page"}
    if not normalized or normalized != slug:
        return {"recognized": True, "entity": None, "kind": "page"}

    claim = public_slugs.get_claim(normalized)
    if not claim:
        return {"recognized": True, "entity": None, "kind": "page"}

    entity_kind = claim.get("entity_kind")
    entity_key = claim.get("entity_key")
    if entity_key is None:
        return {"recognized": True, "entity": None, "kind": "page"}

    if entity_kind == "page":
        page = Entities.fetch_one(entity_key, request=Fetch.direct())
        if (
            not isinstance(page, Entities.PAGE)
            or not page.active
            or not page.is_public
            or bool(page.restricted_to)
            or page.public_settings.get("slug") != normalized
        ):
            return {"recognized": True, "entity": None, "kind": "page"}
        settings = normalize_public_settings(getattr(page, "public_settings", None))
        return {
            "recognized": True,
            "entity": page,
            "kind": "page",
            "title": settings["title"] or page.name,
            "description": settings["description"] or None,
            "public": True,
        }

    if entity_kind == "file":
        file = Entities.fetch_one(
            entity_key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if (
            not isinstance(file, Entities.FILE)
            or not file.active
            or not file.is_public
            or not file.is_publishable
            or bool(file.restricted_to)
            or file.public_settings.get("slug") != normalized
        ):
            return {"recognized": True, "entity": None, "kind": "file"}
        settings = normalize_public_settings(getattr(file, "public_settings", None))
        title = (
            settings["title"]
            or file.name
            or getattr(file, "filename", None)
            or "Public File"
        )
        summary = (getattr(file, "summary", None) or "").strip()[:300].strip()
        return {
            "recognized": True,
            "entity": file,
            "kind": "file",
            "title": title,
            "description": settings["description"] or summary or None,
            "public": True,
        }

    return {"recognized": True, "entity": None, "kind": "page"}


def _route_preview(parsed: ParseResult) -> RoutePreview:
    parts = _route_parts(parsed.path or "")
    if len(parts) < 2:
        return {"recognized": False}

    if parts[0] == "public" and len(parts) == 2:
        return _public_slug_route_preview(parts[1])

    if (
        parts[0] == "projects"
        and len(parts) >= 4
        and parts[2] == "status"
    ):
        return _status_route_preview(parts[1], parts[3], parsed)

    if parts[0] == "projects" and len(parts) == 2:
        model_key = parse_qs(parsed.query).get("model", [None])[0]
        if model_key:
            return _status_route_preview(
                parts[1], model_key, parsed, default_completed=None
            )

    if parts[0] == "files" and parts[1] == "public":
        return _public_file_route_preview(parts)

    if parts[0] == "pages" and parts[1] == "public":
        return _public_page_route_preview(parts)

    expected_kinds = DIRECT_ENTITY_ROUTES.get(parts[0])
    if not expected_kinds:
        return {"recognized": False}

    entity = Entities.fetch_one(
        parts[1],
        request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION)
        if parts[0] in {"tasks", "files"} else Fetch.direct(),
    )
    if not entity or entity.kind not in expected_kinds:
        return {
            "recognized": True,
            "entity": None,
            "kind": expected_kinds[0],
        }

    return {
        "recognized": True,
        "entity": entity,
        "kind": entity.kind,
        "title": entity.name,
        "description": getattr(entity, "description", None) or getattr(entity, "summary", None),
    }


def _internal_preview(parsed: ParseResult, user: User | None = None, route_preview: RoutePreview | None = None) -> dict[str, object]:
    route_preview = route_preview or _route_preview(parsed)
    if not route_preview.get("recognized"):
        raise PreviewError("Preview not found", status=404)

    entity = route_preview.get("entity")
    kind = route_preview.get("kind", "internal")
    is_public = bool(route_preview.get("public"))
    if not entity or (not is_public and not entity.allowed(Action.VIEW, user=user)):
        return _restricted_preview(parsed, kind=kind)

    url = _internal_url(parsed)
    return {
        "title": route_preview.get("title") or entity.name,
        "description": route_preview.get("description"),
        "url": url,
        "display_url": _display_url(parsed, internal=True),
        "kind": kind,
        "internal": True,
    }


def _external_metadata(url):
    result = fetch_user_content(
        url,
        HTML_METADATA_POLICY,
        headers=link_metadata.METADATA_HEADERS,
    )
    if result.status is OutboundStatus.REJECTED:
        raise PreviewError("Preview URL is not allowed")
    if not result.ok:
        return {}

    parsed = urlparse(result.final_url or "")
    if parsed.path.startswith("/users/login") or parsed.path == "/login":
        return {"name": RESTRICTED_TITLE, "description": None}
    try:
        return link_metadata.extract_link_metadata(
            result.body,
            base_url=result.final_url,
        )
    except Exception:
        return {}


def _external_title(parsed):
    host = (parsed.hostname or parsed.netloc or "").lower()
    return host[4:] if host.startswith("www.") else host


def _external_preview(parsed):
    url = _external_url(parsed)
    metadata = _external_metadata(url)

    return {
        "title": metadata.get("name") or _external_title(parsed) or url,
        "description": metadata.get("description"),
        "url": url,
        "display_url": _display_url(parsed),
        "kind": "external",
        "internal": False,
    }


def preview_for_url(url: str | None, user: User | None = None, base_url: str | None = None) -> dict[str, object]:
    value = str(url or "")
    if not value.strip():
        raise PreviewError("URL is required")
    if value != value.strip():
        raise PreviewError("Preview URL is not allowed")

    parsed = _parse_url(value, base_url=base_url)
    route_preview = _route_preview(parsed) if _is_app_url(parsed, base_url) else None
    if route_preview and route_preview.get("recognized"):
        return _internal_preview(parsed, user=user, route_preview=route_preview)
    if _is_internal_url(parsed, base_url=base_url):
        return _internal_preview(parsed, user=user, route_preview=route_preview)

    return _external_preview(parsed)
