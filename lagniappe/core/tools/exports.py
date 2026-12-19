"""Permission-scoped CSV table exports and single-document Markdown/HTML exports."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import base64
import csv
from dataclasses import dataclass
from datetime import date, datetime
import html as html_module
import io
import re
from typing import TYPE_CHECKING, cast

from bs4 import BeautifulSoup

from lagniappe.core.definitions import Action, Fetch, FetchReason
from lagniappe.core.entities import Entities
from lagniappe.core.mixins import DateMixin
from lagniappe.core.properties.base_property import Property
from lagniappe.core.properties.form_checkbox import Checkbox
from lagniappe.core.properties.form_inputs import NumberInput, TimeInput
from lagniappe.core.properties.form_links import Link, Location
from lagniappe.core.properties.form_select import CategoricalElement
from lagniappe.core.properties.form_special import HTML, Signature, Status
from lagniappe.core.properties.form_table import Table
from lagniappe.core.properties.form_todo import TodoList
from lagniappe.core.tools.ai.page_document import (
    _DocumentMarkdownConverter,
    _code_language,
)
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database.core import KINDS
from lagniappe.core.tools.database.filter import Filter, Query
from lagniappe.core.tools.files.html import sanitize_public_document_html
from lagniappe.core.tools.mentions.content import sanitize_mentions
from lagniappe.core.tools.tasks.ordering import sort_tasks

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from lagniappe.core.entities.category import Category
    from lagniappe.core.entities.form import Form
    from lagniappe.core.entities.model_task import ModelTask
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.project import Project
    from lagniappe.core.entities.task import Task
    from lagniappe.core.mixins.field_host import FieldUser
    from lagniappe.core.properties.schema import SchemaField


MAX_CSV_EXPORT_ROWS = 5000
_PAGE_BATCH_SIZE = 100
_FORMULA_PREFIX_CHARS = frozenset(("=", "+", "-", "@", "\t", "\r"))
_FILENAME_SLUG_RE = re.compile(r"[^a-z0-9]+")
_SKIPPED_FORM_FIELD_TYPES = (Signature, HTML)
_MAX_INLINE_HTML_IMAGE_BYTES = 10 * 1024 * 1024
_SAFE_INLINE_IMAGE_MIMES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

_DOCUMENT_HTML_STYLE = """
:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --surface: #f6f8fa;
  --text: #1f2328;
  --muted: #59636e;
  --border: #d1d9e0;
  --accent: #0969da;
  --note-bg: #eef6ff;
  --note-border: #0969da;
  --tip-bg: #eefaf1;
  --tip-border: #1a7f37;
  --warn-bg: #fff8e6;
  --warn-border: #9a6700;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --surface: #161b22;
    --text: #e6edf3;
    --muted: #8b949e;
    --border: #30363d;
    --accent: #58a6ff;
    --note-bg: #112238;
    --note-border: #58a6ff;
    --tip-bg: #11291b;
    --tip-border: #3fb950;
    --warn-bg: #2b2111;
    --warn-border: #d29922;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.65;
  padding: 2rem 1.25rem 3.5rem;
}
main {
  max-width: 48rem;
  margin: 0 auto;
}
.doc-header {
  margin-bottom: 1.75rem;
  padding-bottom: 1rem;
  border-bottom: 1px solid var(--border);
}
.doc-header h1 {
  margin: 0;
  font-size: 1.85rem;
  line-height: 1.25;
}
.doc-description {
  margin: 0.5rem 0 0;
  color: var(--muted);
}
article > :first-child { margin-top: 0; }
h1, h2, h3, h4, h5, h6 { line-height: 1.3; margin-top: 1.5em; margin-bottom: 0.6em; }
p, ul, ol, blockquote, pre, table, details, aside { margin: 0 0 1rem; }
a { color: var(--accent); text-underline-offset: 2px; }
hr { border: 0; border-top: 1px solid var(--border); margin: 1.5rem 0; }
blockquote {
  padding: 0.25rem 0 0.25rem 1rem;
  border-left: 3px solid var(--border);
  color: var(--muted);
}
code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.9em;
  background: var(--surface);
  padding: 0.15em 0.35em;
  border-radius: 4px;
}
pre {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.85rem 1rem;
  overflow-x: auto;
}
pre code {
  background: transparent;
  padding: 0;
  font-size: 0.88em;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.95rem;
}
th, td {
  border: 1px solid var(--border);
  padding: 0.45rem 0.65rem;
  text-align: left;
  vertical-align: top;
}
th { background: var(--surface); font-weight: 600; }
aside[data-type="callout"] {
  padding: 0.85rem 1rem;
  border-radius: 6px;
  border: 1px solid var(--border);
  border-left-width: 4px;
  background: var(--note-bg);
  border-left-color: var(--note-border);
}
aside[data-type="callout"][data-callout="tip"] {
  background: var(--tip-bg);
  border-left-color: var(--tip-border);
}
aside[data-type="callout"][data-callout="warning"] {
  background: var(--warn-bg);
  border-left-color: var(--warn-border);
}
aside[data-type="callout"] > :last-child { margin-bottom: 0; }
aside[data-type="callout"]::before {
  display: block;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  margin-bottom: 0.35rem;
  content: "Note";
  color: var(--note-border);
}
aside[data-type="callout"][data-callout="tip"]::before {
  content: "Tip";
  color: var(--tip-border);
}
aside[data-type="callout"][data-callout="warning"]::before {
  content: "Warning";
  color: var(--warn-border);
}
pre:has(> code.language-prompt) {
  white-space: pre-wrap;
  word-break: break-word;
}
pre > code.language-prompt {
  font-family: inherit;
  font-size: 0.95em;
}
img {
  max-width: 100%;
  height: auto;
  border-radius: 6px;
}
figure[data-type="image"] {
  margin: 1.25rem 0;
}
figure[data-type="image"] figcaption {
  margin-top: 0.4rem;
  font-size: 0.88rem;
  color: var(--muted);
}
details {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.6rem 0.9rem;
  background: var(--surface);
}
summary {
  cursor: pointer;
  font-weight: 600;
}
details[open] > summary { margin-bottom: 0.6rem; }
ul[data-type="taskList"] {
  list-style: none;
  padding-left: 0;
}
ul[data-type="taskList"] li[data-type="taskItem"] {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  margin-bottom: 0.35rem;
}
ul[data-type="taskList"] li[data-type="taskItem"] > label {
  margin-top: 0.25rem;
  flex-shrink: 0;
}
ul[data-type="taskList"] li[data-type="taskItem"] > div > p {
  margin: 0;
}
""".strip()


@dataclass(frozen=True, slots=True)
class ExportedCsv:
    """Serialized CSV payload and bounded-export metadata."""

    content: str
    row_count: int
    truncated: bool
    max_rows: int


@dataclass(frozen=True, slots=True)
class _FormColumnSpec:
    """One exportable form field or inline-table sub-column."""

    form_hash: str
    field_id: str
    header: str
    table_field_id: str | None = None


def safe_export_filename(
    name: str | None,
    extension: str,
    *,
    default: str = "export",
    suffix: str | None = None,
) -> str:
    """Build a safe ASCII download filename for an exported CSV or document."""
    ext = extension.lstrip(".").lower()
    slug = _FILENAME_SLUG_RE.sub("-", str(name or "").strip().casefold()).strip("-")
    slug = slug[:64].strip("-") or default
    if suffix:
        clean_suffix = _FILENAME_SLUG_RE.sub("-", suffix.strip().casefold()).strip("-")
        if clean_suffix:
            slug = f"{slug}-{clean_suffix[:40].strip('-')}"
    return f"{slug}.{ext}"


_SAFE_NEGATIVE_NUMBER_RE = re.compile(r"^-\d+(?:\.\d+)?$")
_SAFE_PHONE_RE = re.compile(r"^\+\d{7,15}$|^\+\d{1,3}(?: \d{2,5}){2,4}$")


def neutralize_csv_cell(value: object) -> str:
    """Prefix cells starting with spreadsheet formula characters to block CSV injection."""
    if value is None:
        return ""
    text = str(value)
    if not text or text[0] not in _FORMULA_PREFIX_CHARS:
        return text
    if _SAFE_NEGATIVE_NUMBER_RE.match(text) or _SAFE_PHONE_RE.match(text):
        return text
    return f"'{text}"


def _serialize_csv(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([neutralize_csv_cell(header) for header in headers])
    for row in rows:
        writer.writerow([neutralize_csv_cell(cell) for cell in row])
    return buffer.getvalue()


def _format_date_value(value: object, *, include_time: bool = False) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") if include_time else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value)


def _format_entity_date_property(
    entity: object,
    prop_name: str,
    viewer: FieldUser,
    *,
    include_time: bool = False,
) -> str:
    properties = getattr(entity, "properties", None)
    prop = properties.get(prop_name) if properties is not None else None
    if prop is not None:
        prop.user = viewer
        column_value = prop.column_value
        if column_value is not None:
            return _format_date_value(column_value, include_time=include_time)
    raw = getattr(entity, prop_name, None)
    return _format_date_value(raw, include_time=include_time)


def _format_schema_field(field: object, viewer: FieldUser) -> str:
    """Format a single schema field (or table sub-column) as human-readable CSV text."""
    if field is None:
        return ""
    if isinstance(field, Property):
        field.user = viewer

    if isinstance(field, _SKIPPED_FORM_FIELD_TYPES):
        return ""

    if isinstance(field, Status):
        statuses = field.value or []
        return ", ".join(str(item) for item in statuses if item)

    if not getattr(field, "is_set", True):
        return ""

    if isinstance(field, Checkbox):
        value = field.value
        if value is None:
            return ""
        return "Yes" if value else "No"

    if isinstance(field, CategoricalElement):
        value = field.value
        if not value:
            return ""
        choices = field.choices or {}
        if isinstance(value, list):
            return "; ".join(choices.get(item, str(item)) for item in value if item)
        return choices.get(value, str(value))

    if isinstance(field, Location):
        return Location._display_text(field.value) or ""

    if isinstance(field, Link):
        value = field.value
        if not isinstance(value, Mapping):
            return ""
        if field.is_entity_valued:
            return str(value.get("name") or value.get("title") or "")
        return str(value.get("url") or value.get("title") or "")

    if isinstance(field, TodoList):
        items = field.items
        if not items:
            return ""
        return "; ".join(
            f"[{'x' if item.get('checked') else ' '}] {item.get('text', '')}"
            for item in items
        )

    if isinstance(field, DateMixin):
        return _format_date_value(field.column_value, include_time=False)

    if isinstance(field, TimeInput):
        value = field.value
        if isinstance(value, datetime):
            return value.strftime("%H:%M")
        return ""

    if isinstance(field, NumberInput):
        value = field.value
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    value = getattr(field, "value", None)
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(item) for item in value if item is not None and item != "")
    return str(value)


def _format_table_subcolumn(
    table_field: Table,
    sub_field_id: str,
    viewer: FieldUser,
) -> str:
    values: list[str] = []
    for row in table_field.rows:
        sub_field = row.fields.get(sub_field_id)
        if sub_field is None:
            continue
        formatted = _format_schema_field(sub_field, viewer)
        if formatted:
            values.append(formatted)
    return "; ".join(values)


def _form_is_viewable(form: object, viewer: FieldUser) -> bool:
    if form is None:
        return False
    db = getattr(form, "db", None)
    if isinstance(db, Mapping) and db.get("pending_form_change"):
        return False
    allowed = getattr(form, "allowed", None)
    return bool(callable(allowed) and allowed(Action.VIEW, user=viewer))


def _collect_form_columns(
    forms: Iterable[Form | None],
    viewer: FieldUser,
    *,
    reserved_ids: frozenset[str],
    existing_headers: Iterable[str],
) -> list[_FormColumnSpec]:
    """Collect ordered, viewer-permitted form field columns with unique headers."""
    specs: list[_FormColumnSpec] = []
    seen_forms: set[str] = set()
    used_headers = {header.strip().casefold() for header in existing_headers}

    def _unique_header(label: str, form_name: str | None) -> str:
        clean = label.strip()
        if clean.casefold() not in used_headers:
            used_headers.add(clean.casefold())
            return clean
        if form_name:
            candidate = f"{clean} ({form_name.strip()})"
            if candidate.casefold() not in used_headers:
                used_headers.add(candidate.casefold())
                return candidate
        counter = 2
        while True:
            candidate = f"{clean} ({counter})"
            if candidate.casefold() not in used_headers:
                used_headers.add(candidate.casefold())
                return candidate
            counter += 1

    for form in forms:
        if form is None or not _form_is_viewable(form, viewer):
            continue
        form_hash = getattr(form, "hash", None) or str(id(form))
        if form_hash in seen_forms:
            continue
        seen_forms.add(form_hash)
        form_fields = cast("Mapping[str, SchemaField]", getattr(form, "fields", None) or {})
        form_name = getattr(form, "name", None)
        for field_id, field in form_fields.items():
            if field_id in reserved_ids:
                continue
            if isinstance(field, _SKIPPED_FORM_FIELD_TYPES):
                continue
            if isinstance(field, Table):
                for sub_id, sub_field in field.fields.items():
                    label = str(sub_field.label or sub_id).strip()
                    if not label:
                        continue
                    specs.append(
                        _FormColumnSpec(
                            form_hash=form_hash,
                            field_id=sub_id,
                            header=_unique_header(label, form_name),
                            table_field_id=field_id,
                        )
                    )
                continue
            label = str(getattr(field, "label", None) or field_id).strip()
            if not label:
                continue
            specs.append(
                _FormColumnSpec(
                    form_hash=form_hash,
                    field_id=field_id,
                    header=_unique_header(label, form_name),
                )
            )

    return specs


def _entity_form_cell_values(
    entity: Page | Task,
    specs: Sequence[_FormColumnSpec],
    viewer: FieldUser,
) -> list[str]:
    if not specs:
        return []
    form = getattr(entity, "form", None)
    if not _form_is_viewable(form, viewer):
        return [""] * len(specs)
    form_hash = getattr(form, "hash", None) or str(id(form))
    submission = entity.properties.get("submission")
    if submission is None:
        return [""] * len(specs)
    fields = submission.fields

    row_values: list[str] = []
    for spec in specs:
        if spec.form_hash != form_hash:
            row_values.append("")
            continue
        if spec.table_field_id is not None:
            table_field = fields.get(spec.table_field_id)
            if isinstance(table_field, Table):
                row_values.append(_format_table_subcolumn(table_field, spec.field_id, viewer))
            else:
                row_values.append("")
        else:
            row_values.append(_format_schema_field(fields.get(spec.field_id), viewer))
    return row_values


def export_pages_csv(
    pages: Sequence[Page],
    viewer: FieldUser,
    *,
    category: Category | None = None,
    extra_forms: Iterable[Form | None] = (),
    max_rows: int = MAX_CSV_EXPORT_ROWS,
    truncated: bool = False,
) -> ExportedCsv:
    """Build a permission-scoped CSV from Page entities."""
    allowed_pages: list[Page] = []
    was_truncated = truncated
    for page in pages:
        if not page.allowed(Action.VIEW, user=viewer):
            continue
        if len(allowed_pages) >= max_rows:
            was_truncated = True
            break
        allowed_pages.append(page)

    candidate_forms: list[Form | None] = []
    if category is not None:
        candidate_forms.append(getattr(category, "form", None))
        candidate_forms.extend(getattr(category, "forms", None) or ())
    candidate_forms.extend(extra_forms)
    for page in allowed_pages:
        candidate_forms.append(getattr(page, "form", None))

    core_headers = ["Name", "Description"]
    trailing_headers = ["Created", "Modified"]
    form_specs = _collect_form_columns(
        candidate_forms,
        viewer,
        reserved_ids=frozenset({"name", "description"}),
        existing_headers=(*core_headers, *trailing_headers),
    )

    headers = [*core_headers, *(spec.header for spec in form_specs), *trailing_headers]
    rows: list[list[str]] = []
    for page in allowed_pages:
        row = [
            page.name or "",
            page.description or "",
            *_entity_form_cell_values(page, form_specs, viewer),
            _format_entity_date_property(page, "created", viewer, include_time=True),
            _format_entity_date_property(page, "modified", viewer, include_time=True),
        ]
        rows.append(row)

    return ExportedCsv(
        content=_serialize_csv(headers, rows),
        row_count=len(rows),
        truncated=was_truncated,
        max_rows=max_rows,
    )


def export_category_csv(
    category: Category,
    viewer: FieldUser,
    *,
    max_rows: int = MAX_CSV_EXPORT_ROWS,
) -> ExportedCsv:
    """Fetch viewer-permitted Pages in a Category (bounded to `max_rows`) and export CSV."""
    if viewer is None:
        return export_pages_csv([], viewer, category=category, max_rows=max_rows)
    restrictions = viewer.properties.restrictions.unrestricted_pages(category)
    visible_pages: list[Page] = []
    truncated = False
    cursor: str | None = None

    while True:
        batch = database_get.pages(
            cast("Key", category.key),
            start_cursor=cursor,
            limit=_PAGE_BATCH_SIZE,
            hashes=restrictions,
        )
        if batch.results:
            loaded = Entities.fetch(*batch.results, category, request=Fetch.direct())
            for item in loaded:
                if not isinstance(item, Entities.PAGE):
                    continue
                if not item.allowed(Action.VIEW, user=viewer):
                    continue
                if len(visible_pages) >= max_rows:
                    truncated = True
                    break
                visible_pages.append(item)
        if truncated or not batch.next_cursor:
            break
        cursor = batch.next_cursor

    return export_pages_csv(
        visible_pages,
        viewer,
        category=category,
        max_rows=max_rows,
        truncated=truncated,
    )


def export_tasks_csv(
    tasks: Sequence[Task],
    viewer: FieldUser,
    *,
    project: Project | None = None,
    model_task: ModelTask | None = None,
    extra_forms: Iterable[Form | None] = (),
    max_rows: int = MAX_CSV_EXPORT_ROWS,
    truncated: bool = False,
) -> ExportedCsv:
    """Build a permission-scoped CSV from Task entities."""
    allowed_tasks: list[Task] = []
    was_truncated = truncated
    for task in tasks:
        if not task.allowed(Action.VIEW, user=viewer):
            continue
        if len(allowed_tasks) >= max_rows:
            was_truncated = True
            break
        allowed_tasks.append(task)

    candidate_forms: list[Form | None] = []
    if model_task is not None:
        candidate_forms.append(getattr(model_task, "form", None))
    elif project is not None:
        for model in getattr(project, "model_tasks", None) or ():
            if model.allowed(Action.VIEW, user=viewer):
                candidate_forms.append(getattr(model, "form", None))
    candidate_forms.extend(extra_forms)
    for task in allowed_tasks:
        candidate_forms.append(getattr(task, "form", None))

    core_headers = [
        "Page Name",
        "Task Name",
        "Status",
        "Due Date",
        "Completed On",
        "Assignee",
    ]
    form_specs = _collect_form_columns(
        candidate_forms,
        viewer,
        reserved_ids=frozenset({"name", "task_name", "due_date", "completed_on"}),
        existing_headers=core_headers,
    )

    headers = [*core_headers, *(spec.header for spec in form_specs)]
    rows: list[list[str]] = []
    for task in allowed_tasks:
        page = getattr(task, "page", None)
        page_name = (
            page.name or ""
            if page is not None and page.allowed(Action.VIEW, user=viewer)
            else ""
        )
        assignee = getattr(task, "assigned_to", None)
        assignee_name = (
            assignee.name or ""
            if assignee is not None and assignee.allowed(Action.VIEW, user=viewer)
            else ""
        )
        completed = bool(getattr(task, "completed", False))
        row = [
            page_name,
            task.name or "",
            "Completed" if completed else "Open",
            _format_entity_date_property(task, "due_date", viewer, include_time=False),
            _format_entity_date_property(task, "completed_on", viewer, include_time=False)
            if completed
            else "",
            assignee_name,
            *_entity_form_cell_values(task, form_specs, viewer),
        ]
        rows.append(row)

    return ExportedCsv(
        content=_serialize_csv(headers, rows),
        row_count=len(rows),
        truncated=was_truncated,
        max_rows=max_rows,
    )


def export_project_csv(
    project: Project,
    viewer: FieldUser,
    *,
    model_task: ModelTask | None = None,
    completed: bool | None = None,
    max_rows: int = MAX_CSV_EXPORT_ROWS,
) -> ExportedCsv:
    """Fetch viewer-permitted Tasks in a Project (optionally scoped to a Model Task) and export CSV."""
    project_key = database_get.datastore_key(project)
    model_key = model_task.key if model_task is not None else None
    matched: list[Task] = []
    truncated = False
    cursor: str | None = None

    while True:
        query = (
            Query(KINDS.instances)
            .filter(Filter().eq("type", "task").eq("project", project_key))
            .order("-modified")
            .limit(_PAGE_BATCH_SIZE)
        )
        if cursor:
            query.cursor(cursor)
        batch = query.fetch()
        if batch.results:
            loaded = Entities.fetch(
                *batch.results,
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
                ),
            )
            for item in loaded:
                if not isinstance(item, Entities.TASK):
                    continue
                if item.db.get("active") is False:
                    continue
                if not item.allowed(Action.VIEW, user=viewer):
                    continue
                if model_key is not None:
                    task_model = getattr(item, "model", None)
                    if task_model is None or task_model.key != model_key:
                        continue
                if completed is not None and bool(item.completed) is not completed:
                    continue
                if len(matched) >= max_rows:
                    truncated = True
                    break
                matched.append(item)
        if truncated or not batch.next_cursor:
            break
        cursor = batch.next_cursor

    ordered = sort_tasks(matched)
    return export_tasks_csv(
        ordered,
        viewer,
        project=project,
        model_task=model_task,
        max_rows=max_rows,
        truncated=truncated,
    )


def _document_source_html(entity: Page | Project) -> str | None:
    if not entity.get_asset("document"):
        return None
    document = entity.properties.document
    source = document.source_html
    if source is None:
        source = document.html
    return source


def _owned_document_images(entity: Page | Project) -> dict[str, str]:
    images: dict[str, str] = {}
    for name, definition in getattr(entity, "assets", {}).items():
        if not name.startswith("image_") or definition.get("type") != "image":
            continue
        asset = entity.get_asset(name)
        if asset and (url := getattr(asset, "url", None)):
            images[name] = str(url)
    return images


def _clean_export_html(entity: Page | Project, source: str) -> tuple[str, dict[str, str]]:
    owned_images = _owned_document_images(entity)
    mention_safe = sanitize_mentions(source)
    image_sources = [(url, url) for url in owned_images.values()]
    cleaned = str(sanitize_public_document_html(mention_safe, image_sources))
    return cleaned, owned_images


def export_document_markdown(entity: Page | Project) -> str | None:
    """Export a Page or Project document as clean UTF-8 Markdown, or None if absent."""
    source = _document_source_html(entity)
    if source is None:
        return None

    clean, owned_images = _clean_export_html(entity, source)
    body = (
        _DocumentMarkdownConverter(
            owned_images=owned_images,
            use_asset_urls=True,
            heading_style="ATX",
            bullets="-",
            code_language_callback=_code_language,
        )
        .convert(clean)
        .strip()
    )
    title = (getattr(entity, "name", None) or "").strip()
    if title and not body.startswith("# "):
        return f"# {title}\n\n{body}\n" if body else f"# {title}\n"
    return f"{body}\n" if body else ""


def _inline_image_mimetype(asset: object, url: str) -> str:
    candidate = str(getattr(asset, "path", None) or url or "").split("?", 1)[0].lower()
    for ext, mime in _SAFE_INLINE_IMAGE_MIMES.items():
        if candidate.endswith(ext):
            return mime
    return "image/png"


def _inline_html_export_images(
    clean_html: str,
    entity: Page | Project,
    owned_images: Mapping[str, str],
) -> str:
    """Embed owned raster document images as data URIs for standalone HTML exports."""
    if not owned_images or "<img" not in clean_html:
        return clean_html

    soup = BeautifulSoup(clean_html, "html.parser")
    images = soup.find_all("img")
    if not images:
        return clean_html

    url_to_name = {url: name for name, url in owned_images.items()}
    data_uris: dict[str, str] = {}
    total_bytes = 0
    changed = False

    for img in images:
        src = img.get("src")
        if not isinstance(src, str) or src not in url_to_name:
            continue
        if src in data_uris:
            img["src"] = data_uris[src]
            changed = True
            continue
        asset = entity.get_asset(url_to_name[src])
        if not asset or not callable(getattr(asset, "get", None)):
            continue
        try:
            raw = asset.get()
        except Exception:
            continue
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            continue
        if total_bytes + len(raw) > _MAX_INLINE_HTML_IMAGE_BYTES:
            continue
        total_bytes += len(raw)
        mime = _inline_image_mimetype(asset, src)
        encoded = base64.b64encode(bytes(raw)).decode("ascii")
        uri = f"data:{mime};base64,{encoded}"
        data_uris[src] = uri
        img["src"] = uri
        changed = True

    return str(soup) if changed else clean_html


def export_document_html(entity: Page | Project) -> str | None:
    """Export a Page or Project document as a self-contained HTML5 file, or None if absent."""
    source = _document_source_html(entity)
    if source is None:
        return None

    clean_body, owned_images = _clean_export_html(entity, source)
    clean_body = _inline_html_export_images(clean_body, entity, owned_images).strip()
    title = (getattr(entity, "name", None) or "Document").strip()
    escaped_title = html_module.escape(title)
    description = (getattr(entity, "description", None) or "").strip()
    description_html = (
        f'\n      <p class="doc-description">{html_module.escape(description)}</p>'
        if description
        else ""
    )

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{escaped_title}</title>\n"
        f"  <style>\n{_DOCUMENT_HTML_STYLE}\n  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <main>\n"
        '    <header class="doc-header">\n'
        f"      <h1>{escaped_title}</h1>{description_html}\n"
        "    </header>\n"
        "    <article>\n"
        f"{clean_body}\n"
        "    </article>\n"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )
