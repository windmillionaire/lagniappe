"""Direct Python renderer for entity index and filter table rows.

Mirrors the DOM contracts declared in ``table.html``, ``cell.html``,
``common.html``, and ``controls.html`` while avoiding per-cell Jinja macro
dispatch and per-row ``SchemaField`` instantiation across large tables.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
import json
import re
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote

from flask import url_for
from jinja2 import Undefined
from markupsafe import Markup, escape

from lagniappe.core.definitions import Action, Ordering
from lagniappe.core.definitions.fingerprints import (
    base_fingerprint,
    restricted_fingerprint,
)
from lagniappe.core.mixins.date import OLD_FORMAT
from lagniappe.core.tools import dates
from lagniappe.core.tools.auth.context import current_context_user
from lagniappe.web.start import formatters, styles
from lagniappe.web.start.jinja import _safe_json_default, render_icon

if TYPE_CHECKING:
    from zoneinfo import ZoneInfo

    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.form import Form
    from lagniappe.core.mixins.field_host import FieldUser


_SENTINEL = "__LP_KEY__"
_EMAIL_LINK_CLASS = (
    "inline-block max-w-full break-all rounded-sm hover:underline "
    "focus-visible:outline-2 focus-visible:outline-offset-2 "
    "focus-visible:outline-kind-default"
)
_DIGITS_RE = re.compile(r"\D")

_HTML_JSON_ESCAPES = str.maketrans(
    {
        "&": "\\u0026",
        "<": "\\u003c",
        ">": "\\u003e",
        "'": "\\u0027",
    }
)


def _json_attr(value: object) -> str:
    """Serialize a value safely for single-quoted HTML data-* attributes."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return json.dumps(value)
    dumped = json.dumps(value, default=_safe_json_default, separators=(",", ":"))
    return dumped.translate(_HTML_JSON_ESCAPES)


def _format_us_tel_form_value(value: str) -> str:
    digits = _DIGITS_RE.sub("", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return f"+1 ({digits[:3]}) {digits[3:6]}-{digits[6:]}"


@dataclass(frozen=True, slots=True)
class _ColumnSpec:
    field_id: str
    label_escaped: str
    icon: str
    is_compact: bool
    is_textarea: bool
    is_exists_ordering: bool
    link: bool
    parent: bool
    col_obj: object


@dataclass(frozen=True, slots=True)
class _CompiledField:
    field_id: str
    kind: str
    label_escaped: str
    editable: bool
    multiple: bool = False
    choices: Mapping[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class _StaticFragments:
    true_icon: str
    false_icon: str
    expand_btn: str
    delete_btn_class: str
    delete_icons: str
    task_checkbox_container: str
    task_checkbox_input: str
    task_checkbox_icon: str
    name_wrapper_class: str
    name_parent_class: str
    name_separator: str
    link_default_class: str
    link_title_class: str
    tbody_class: str
    loading_cell_class: str


def _style_str(root: Mapping[str, object], *path: str) -> str:
    current: object = root
    for key in path:
        if not isinstance(current, Mapping):
            raise TypeError(f"Expected style mapping at {'.'.join(path)}")
        current = current[key]
    return str(current)


def _build_static_fragments() -> _StaticFragments:
    st = styles.STYLES
    toggle_container = str(escape(_style_str(st, "toggle", "container")))
    expand_btn = (
        f'<button class="{toggle_container}"'
        ' data-kind="base" data-open="false" data-visible="true"'
        ' data-role="expand" type="button" aria-expanded="false"'
        ' aria-label="Expand" title="Expand">'
        f'{render_icon("expand")}'
        "</button>"
    )
    delete_icons = (
        f'{render_icon("trash.active", _style_str(st, "toggle", "icon", "active"))}'
        f'{render_icon("trash.inactive", _style_str(st, "toggle", "icon", "inactive"))}'
    )
    return _StaticFragments(
        true_icon=(
            '<span class="text-success" aria-label="True" title="True">'
            f'{render_icon("check")}</span>'
        ),
        false_icon=(
            '<span class="text-failure" aria-label="False" title="False">'
            f'{render_icon("x")}</span>'
        ),
        expand_btn=expand_btn,
        delete_btn_class=toggle_container,
        delete_icons=delete_icons,
        task_checkbox_container=str(escape(_style_str(st, "checkbox", "container"))),
        task_checkbox_input=str(escape(_style_str(st, "checkbox", "default"))),
        task_checkbox_icon=str(render_icon("check", _style_str(st, "checkbox", "icon"))),
        name_wrapper_class=str(escape(_style_str(st, "entity", "name", "wrapper"))),
        name_parent_class=str(escape(_style_str(st, "entity", "name", "parent"))),
        name_separator=(
            f'<span aria-hidden="true" class="{escape(_style_str(st, "entity", "name", "separator"))}">'
            "/</span>"
        ),
        link_default_class=str(escape(_style_str(st, "link", "default"))),
        link_title_class=str(escape(_style_str(st, "link", "title"))),
        tbody_class=str(escape(_style_str(st, "table", "body"))),
        loading_cell_class=str(escape(_style_str(st, "table", "loading", "cell"))),
    )


_STATIC_CACHE: _StaticFragments | None = None


def _static() -> _StaticFragments:
    global _STATIC_CACHE
    if _STATIC_CACHE is None:
        _STATIC_CACHE = _build_static_fragments()
    return _STATIC_CACHE


def _compile_form_schema(form: Form) -> dict[str, _CompiledField]:
    compiled: dict[str, _CompiledField] = {}
    for defn in form.schema:
        if not isinstance(defn, Mapping):
            continue
        field_id = defn.get("id")
        if not isinstance(field_id, str) or not field_id:
            continue
        schema_type = defn.get("type")
        raw_type = defn.get("input") or schema_type
        if not isinstance(raw_type, str):
            continue
        norm = raw_type.strip().lower()
        label_escaped = str(escape(str(defn.get("title") or "")))
        if norm == "text":
            compiled[field_id] = _CompiledField(field_id, "text", label_escaped, True)
        elif norm == "number":
            compiled[field_id] = _CompiledField(field_id, "number", label_escaped, True)
        elif norm == "textarea":
            compiled[field_id] = _CompiledField(field_id, "textarea", label_escaped, False)
        elif norm == "checkbox":
            compiled[field_id] = _CompiledField(field_id, "checkbox", label_escaped, True)
        elif norm in ("select", "radio"):
            raw_options = defn.get("options")
            options = (
                raw_options
                if isinstance(raw_options, Iterable)
                and not isinstance(raw_options, (str, bytes, Mapping))
                else ()
            )
            choices = {
                str(opt["value"]): str(opt["label"])
                for opt in options
                if isinstance(opt, Mapping) and "value" in opt and "label" in opt
            }
            compiled[field_id] = _CompiledField(
                field_id,
                norm,
                label_escaped,
                True,
                multiple=bool(defn.get("multiple", False)) if norm == "select" else False,
                choices=choices,
            )
        elif norm == "link":
            loc = defn.get("location")
            if loc == "out":
                compiled[field_id] = _CompiledField(field_id, "link_out", label_escaped, False)
            elif loc == "in":
                compiled[field_id] = _CompiledField(field_id, "link_in", label_escaped, False)
            else:
                compiled[field_id] = _CompiledField(field_id, "fallback", label_escaped, False)
        elif norm == "email":
            compiled[field_id] = _CompiledField(field_id, "email", label_escaped, True)
        elif norm == "tel":
            compiled[field_id] = _CompiledField(field_id, "tel", label_escaped, True)
        elif norm == "date":
            compiled[field_id] = _CompiledField(field_id, "date", label_escaped, True)
        elif norm == "time":
            compiled[field_id] = _CompiledField(field_id, "time", label_escaped, True)
        else:
            compiled[field_id] = _CompiledField(field_id, "fallback", label_escaped, False)
    return compiled


def _split_url_template(endpoint: str, param: str = "key") -> tuple[str, str]:
    if param == "key":
        built = url_for(endpoint, key=_SENTINEL)
    else:
        built = url_for(endpoint, **cast("dict[str, Any]", {param: _SENTINEL}))
    prefix, _, suffix = built.partition(_SENTINEL)
    return prefix, suffix


class _TableRenderContext:
    """Request-local memoization shared across all rows in one render call."""

    __slots__ = (
        "parent",
        "table",
        "embedded",
        "table_kind",
        "columns",
        "columns_by_id",
        "static",
        "viewer",
        "is_authenticated",
        "is_admin",
        "is_demo_guest",
        "user_permissions",
        "tz",
        "today",
        "current_year",
        "_url_templates",
        "_delete_modal_template",
        "_icon_cache",
        "_related_view_allowed",
        "_related_ref_details",
        "_compiled_schemas",
        "_form_restrictions",
    )

    def __init__(self, parent: Any) -> None:
        self.parent = parent
        self.table: Any = parent.table
        self.embedded = bool(self.table.embedded)
        self.table_kind = str(self.table.kind)
        self.static = _static()

        raw_fields = self.table.fields
        columns: list[_ColumnSpec] = []
        columns_by_id: dict[str, _ColumnSpec] = {}
        for col in raw_fields.values():
            field_id = str(col.field)
            col_schema = getattr(col, "schema", None)
            is_compact = bool(
                isinstance(col_schema, Mapping) and col_schema.get("type") == "checkbox"
            )
            icon = str(getattr(col, "icon", "") or "")
            ordering = col.ordering
            ordering_value = (
                ordering.value if isinstance(ordering, Ordering) else ordering
            )
            spec = _ColumnSpec(
                field_id=field_id,
                label_escaped=str(escape(str(col.label or ""))),
                icon=icon,
                is_compact=is_compact,
                is_textarea=(icon == "textarea"),
                is_exists_ordering=(ordering_value == "exists"),
                link=bool(getattr(col, "link", True)),
                parent=bool(getattr(col, "parent", True)),
                col_obj=col,
            )
            columns.append(spec)
            columns_by_id[field_id] = spec
        self.columns = columns
        self.columns_by_id = columns_by_id

        viewer: FieldUser = current_context_user(None)
        self.viewer = viewer
        self.is_authenticated = bool(viewer and viewer.is_authenticated)
        self.is_admin = bool(
            self.is_authenticated
            and (getattr(viewer, "is_admin", False) or getattr(viewer, "is_owner", False))
        )
        self.is_demo_guest = bool(
            self.is_authenticated and not self.is_admin and getattr(viewer, "is_demo_guest", False)
        )
        self.user_permissions: Mapping[str, str] | None = (
            viewer.permissions
            if (self.is_authenticated and not self.is_admin and viewer is not None)
            else None
        )
        self.tz: ZoneInfo = dates.user_timezone(viewer)
        self.today: date = dates.user_today(viewer).date()
        self.current_year: int = self.today.year

        self._url_templates: dict[str, tuple[str, str]] = {}
        self._delete_modal_template: tuple[str, str] | None = None
        self._icon_cache: dict[tuple[str, str, str], str] = {}
        self._related_view_allowed: dict[int, bool] = {}
        self._related_ref_details: dict[int, Mapping[str, object]] = {}
        self._compiled_schemas: dict[tuple[object, int], dict[str, _CompiledField]] = {}
        self._form_restrictions: dict[int, list[str]] = {}

    def format_date(self, value: datetime | date | str | None) -> str:
        if not value:
            return ""
        if isinstance(value, str):
            return value
        month = value.strftime("%b")
        if value.year == self.current_year:
            return f"{month} {value.day}"
        return f"{month} {value.day}, {value.year}"

    def entity_url(self, details: Mapping[str, object]) -> str:
        explicit = details.get("url")
        if explicit:
            return str(explicit)
        kind = details.get("kind")
        item_id = details.get("id")
        if not item_id:
            return ""
        if kind == "model":
            parent_details = details.get("parent")
            if isinstance(parent_details, Mapping) and parent_details.get("id"):
                return url_for(
                    "projects.view",
                    key=parent_details["id"],
                    tab="tasks",
                    model=item_id,
                )
            return ""

        endpoint_map = {
            "page": ("pages.view", "key"),
            "user": ("pages.view", "key"),
            "task": ("tasks.view", "key"),
            "group": ("users.user_index", "group"),
            "category": ("categories.index", "key"),
            "project": ("projects.view", "key"),
            "form": ("forms.view", "key"),
            "file": ("files.view", "key"),
            "report": ("tools.report", "key"),
        }
        target = endpoint_map.get(str(kind or ""))
        if target is None:
            return ""
        endpoint, param = target
        tpl = self._url_templates.get(endpoint)
        if tpl is None:
            tpl = _split_url_template(endpoint, param)
            self._url_templates[endpoint] = tpl
        prefix, suffix = tpl
        encoded_id = quote(str(item_id), safe="-_.~")
        return f"{prefix}{encoded_id}{suffix}"

    def delete_modal_url(self, key: str) -> str:
        if self._delete_modal_template is None:
            self._delete_modal_template = _split_url_template("internal.delete", "key")
        prefix, suffix = self._delete_modal_template
        return f"{prefix}{quote(key, safe='-_.~')}{suffix}"

    def icon_html(self, key: str, classes: str, kind: str | None) -> str:
        cache_key = (key, classes, kind or "")
        cached = self._icon_cache.get(cache_key)
        if cached is None:
            cached = str(render_icon(key, classes, kind))
            self._icon_cache[cache_key] = cached
        return cached

    def related_view_allowed(self, entity: Entity) -> bool:
        eid = id(entity)
        cached = self._related_view_allowed.get(eid)
        if cached is None:
            cached = bool(entity.allowed(Action.VIEW, self.viewer)) and not entity.reserved
            self._related_view_allowed[eid] = cached
        return cached

    def related_ref_details(self, entity: Entity) -> Mapping[str, object]:
        eid = id(entity)
        cached = self._related_ref_details.get(eid)
        if cached is None:
            cached = entity.reference_details
            self._related_ref_details[eid] = cached
        return cached

    def compiled_schema(self, form: Form, generation: int) -> dict[str, _CompiledField]:
        key = (form.key if form.key is not None else id(form), generation)
        cached = self._compiled_schemas.get(key)
        if cached is None:
            cached = _compile_form_schema(form)
            self._compiled_schemas[key] = cached
        return cached

    def form_stored_restrictions(self, form: Form) -> list[str]:
        fid = id(form)
        cached = self._form_restrictions.get(fid)
        if cached is None:
            raw = form.db.get("restricted_to")
            cached = list(raw) if isinstance(raw, list) else []
            self._form_restrictions[fid] = cached
        return cached

    def fast_has_permission(self, entity: Entity, action: Action) -> bool:
        if self.is_demo_guest and action.value > Action.VIEW.value:
            return False
        if self.is_admin:
            return True
        perms = self.user_permissions
        if not perms:
            return False
        raw_requires = entity.db.get("requires")
        required = (
            raw_requires
            if isinstance(raw_requires, list) and raw_requires
            else entity.requires
        )
        for r in required:
            level = perms.get(r)
            if level and Action[level].implies(action):
                return True
        return False

    def format_name(
        self,
        details: Mapping[str, object],
        *,
        link: bool = True,
        parent: bool = True,
        icon: object = False,
    ) -> str:
        st = self.static
        kind = str(details.get("kind") or "")
        is_completed_task = kind == "task" and details.get("completed") is True
        form_type = details.get("form_type")
        default_icon = str(details.get("icon") or form_type or kind)
        icon_id = (
            "selected"
            if is_completed_task
            else "unselected"
            if kind == "task"
            else default_icon
        )
        wrapper_cls = (
            f"{st.name_wrapper_class} inline-flex items-center"
            if icon
            else st.name_wrapper_class
        )
        parts: list[str] = [f'<span class="{wrapper_cls}">']
        if icon:
            icon_cls = (
                "text-kind-default mr-1 icon-xs"
                if kind == "help"
                else "text-kind-default mr-1"
            )
            parts.append(self.icon_html(icon_id, icon_cls, str(form_type or kind)))
            parts.append('<span class="min-w-0">')

        name_html = str(escape(str(details.get("name") or "")))
        if not link or not details.get("id"):
            parts.append(f'<span class="text-kind-default">{name_html}</span>')
        else:
            if parent:
                parent_details = details.get("parent")
                if isinstance(parent_details, Mapping) and parent_details:
                    parent_url = str(escape(self.entity_url(parent_details)))
                    parent_kind = str(escape(str(parent_details.get("kind") or "")))
                    parent_name = str(escape(str(parent_details.get("name") or "")))
                    parts.append(
                        f'<span class="{st.name_parent_class}">'
                        f'<a href="{parent_url}" data-kind="{parent_kind}"'
                        f' class="{st.link_default_class}">{parent_name}</a>'
                        f"{st.name_separator}</span><wbr>"
                    )
            href = str(escape(self.entity_url(details)))
            kind_esc = str(escape(kind))
            parts.append(
                f'<a href="{href}" data-kind="{kind_esc}" data-role="title"'
                f' class="{st.link_title_class}">{name_html}</a>'
            )

        if icon:
            parts.append("</span>")
        parts.append("</span>")
        return "".join(parts)

    def format_delete_button(self, label: str, modal_route: str | None = None) -> str:
        st = self.static
        label_esc = str(escape(label))
        modal_attr = (
            f' data-delete-modal-route="{escape(modal_route)}"' if modal_route else ""
        )
        return (
            f'<button class="{st.delete_btn_class}"'
            ' lp-control="delete" data-controls="delete" lp-delete'
            f' data-kind="delete" data-active="false"{modal_attr}'
            f' type="button" aria-label="{label_esc}" title="{label_esc}">'
            f"{st.delete_icons}</button>"
        )

    def _render_td_open(
        self,
        *,
        is_compact: bool,
        is_textarea: bool,
        sort_value: object,
        editable: bool,
        form_value: object,
        form_generation: int | None,
        field_id: str,
        label_escaped: str,
    ) -> str:
        parts = ["<td"]
        if is_compact:
            parts.append(' data-compact="true"')
        if sort_value is not None:
            parts.append(f" data-sort-value='{_json_attr(sort_value)}'")
        if editable:
            parts.append(' data-editable="true"')
            parts.append(f" data-edit-value='{_json_attr(form_value)}'")
            if form_generation is not None:
                parts.append(f' data-form-generation="{form_generation}"')
        if is_textarea:
            parts.append(' data-column-type="textarea"')
        parts.append(f' data-column="{escape(field_id)}" data-label="{label_escaped}">')
        return "".join(parts)

    def _render_generic_cell(
        self, col: _ColumnSpec, entity: Entity, form_generation: int | None
    ) -> str:
        field_obj: Any = entity.column(col.field_id)
        if field_obj is None:
            compact_attr = ' data-compact="true"' if col.is_compact else ""
            textarea_attr = ' data-column-type="textarea"' if col.is_textarea else ""
            return (
                f"<td{compact_attr}{textarea_attr}"
                f' data-column="{escape(col.field_id)}"'
                f' data-label="{col.label_escaped}"></td>'
            )

        resolved_col = self.columns_by_id.get(field_obj.id) or col
        editable = bool(field_obj.editable)
        sort_value = field_obj.sort_value
        if resolved_col.is_exists_ordering:
            sort_value = bool(sort_value)
        form_value = field_obj.form_value if editable else None
        col_label = getattr(resolved_col.col_obj, "label", None)
        field_label_escaped = (
            resolved_col.label_escaped
            if field_obj.label == col_label
            else str(escape(str(field_obj.label or "")))
        )
        td_open = self._render_td_open(
            is_compact=resolved_col.is_compact,
            is_textarea=resolved_col.is_textarea,
            sort_value=sort_value,
            editable=editable,
            form_value=form_value,
            form_generation=form_generation if editable else None,
            field_id=field_obj.id,
            label_escaped=field_label_escaped,
        )
        if field_obj.value is None:
            return f"{td_open}</td>"

        inner = self._format_field_value(field_obj, entity, resolved_col, editable)
        return f"{td_open}{inner}</td>"

    def _format_field_value(
        self, field_obj: Any, entity: Entity, col: _ColumnSpec, editable: bool
    ) -> str:
        st = self.static
        field_id = str(field_obj.id)
        value: Any = (
            entity.reference_details
            if field_id == "name" and not col.parent
            else field_obj.column_value
        )

        if field_id == "image" and value:
            url = str(value)
            thumb_src = f"{url}?thumb=1" if url.startswith("/assets/") else url
            return (
                f'<img src="{escape(thumb_src)}" width="80" height="40"'
                f' alt="{escape(str(entity.name or ""))} image"'
                ' loading="lazy" decoding="async" class="object-cover">'
            )

        field_icon = getattr(field_obj, "icon", "")
        if field_icon == "signature" and isinstance(value, str) and value:
            thumb_src = (
                f"{value}?thumb=signature" if value.startswith("/assets/") else value
            )
            return (
                f'<img src="{escape(thumb_src)}"'
                f' alt="{escape(str(entity.name or ""))} signature"'
                ' loading="lazy" decoding="async"'
                ' class="h-8 w-auto max-w-36 object-contain dark:invert">'
            )

        if field_icon == "table" and value:
            row_count = value.get("num_rows") if isinstance(value, Mapping) else None
            noun = "row" if row_count == 1 else "rows"
            return (
                '<div data-role="expandable-cell" class="flex flex-row items-center gap-1">'
                f"{st.expand_btn}"
                '<div class="flex flex-col gap-2" data-kind="default">'
                f'<p class="text-kind-default">{escape(str(row_count))} {noun}</p>'
                "</div></div>"
            )

        if field_id == "name" and isinstance(value, Mapping):
            form_icon = (
                value.get("form_type") if value.get("kind") == "form" else False
            )
            return self.format_name(
                value, link=col.link, parent=col.parent, icon=form_icon
            )

        is_entity_valued = bool(getattr(field_obj, "is_entity_valued", False))
        if is_entity_valued and isinstance(value, Mapping):
            return self.format_name(value)

        if is_entity_valued and isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
            items = [
                f"<p>{self.format_name(item)}</p>"
                for item in value
                if isinstance(item, Mapping)
            ]
            if items:
                return "".join(items)
            if field_id == "groups":
                return '<span class="text-base-medium" aria-label="None">—</span>'
            return ""

        if field_icon == "tel" and value:
            return str(escape(formatters.format_phone(str(value))))

        if field_icon == "email" and value:
            val_esc = str(escape(str(value)))
            return (
                f'<a href="mailto:{val_esc}" class="{_EMAIL_LINK_CLASS}">'
                f"{val_esc}</a>"
            )

        if field_id == "form_type" and isinstance(value, str):
            return str(escape(value.title()))

        if isinstance(value, str):
            return str(escape(value))

        if field_id == "due_date" and isinstance(value, (datetime, date, str)):
            dt_date = value.date() if isinstance(value, datetime) else value
            formatted = str(escape(self.format_date(value)))
            if isinstance(dt_date, date):
                if dt_date > self.today:
                    return f'<span class="text-project-default">{formatted}</span>'
                if dt_date < self.today:
                    return f'<span class="text-delete-default">{formatted}</span>'
            return f'<span class="text-note-dark font-semibold">{formatted}</span>'

        if field_icon == "time" and isinstance(value, datetime) and value:
            return str(escape(formatters.format_time(value)))

        if isinstance(value, datetime) and value:
            return str(escape(self.format_date(value)))

        if isinstance(value, Mapping) and value.get("url"):
            href = str(escape(str(value.get("url"))))
            title = str(escape(str(value.get("title") or "")))
            kind_esc = str(escape(str(getattr(field_obj, "kind", ""))))
            return (
                f'<a class="{st.link_default_class}" data-kind="{kind_esc}"'
                f' href="{href}" target="_blank">{title}</a>'
            )

        if field_id == "completed" and editable and not self.embedded:
            checked = " checked" if value else ""
            action_word = "incomplete" if value else "complete"
            aria_label = str(escape(f"Mark {entity.name or ''} {action_word}"))
            return (
                '<label data-role="task-complete-toggle" data-type="checkbox"'
                f' class="{st.task_checkbox_container} cursor-pointer">'
                '<input type="checkbox" name="completed" data-kind="task"'
                f'{checked} aria-label="{aria_label}"'
                f' class="{st.task_checkbox_input}">'
                f"{st.task_checkbox_icon}</label>"
            )

        if isinstance(value, bool):
            return st.true_icon if value else st.false_icon

        if isinstance(value, (int, float)):
            return str(escape(formatters.format_number(value)))

        if isinstance(value, Iterable):
            kind_esc = str(escape(str(getattr(field_obj, "kind", ""))))
            return "".join(
                f'<p class="text-kind-default" data-kind="{kind_esc}">'
                f"{escape(str(label))}</p>"
                for label in value
            )

        if value is not None:
            kind_esc = str(escape(str(getattr(field_obj, "kind", ""))))
            return (
                f'<p class="text-kind-default" data-kind="{kind_esc}">'
                f"{escape(str(value))}</p>"
            )

        return ""

    def _render_fast_submission_cell(
        self,
        col: _ColumnSpec,
        cf: _CompiledField,
        raw_sub: Mapping[str, object],
        *,
        entity: Entity,
        entity_kind: str,
        can_edit: bool,
        form_generation: int,
    ) -> str:
        if cf.kind == "fallback":
            return self._render_generic_cell(col, entity, form_generation)

        field_id = cf.field_id
        editable = can_edit and cf.editable
        in_sub = field_id in raw_sub
        raw_val = raw_sub[field_id] if in_sub else None

        if cf.kind == "text":
            val = raw_val if raw_val is not None else None
            sort_val = (
                val.replace("The ", "").lower()
                if isinstance(val, str) and val
                else None
            )
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if val is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(str(val))}</td>"

        if cf.kind == "number":
            sort_val = None
            if raw_val is not None:
                try:
                    sort_val = float(cast("int | float | str", raw_val))
                except (ValueError, TypeError):
                    sort_val = None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=raw_val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if raw_val is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(formatters.format_number(raw_val))}</td>"

        if cf.kind == "textarea":
            sort_val = bool(raw_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=False,
                form_value=None,
                form_generation=None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if raw_val is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(str(raw_val))}</td>"

        if cf.kind == "checkbox":
            val = raw_val if isinstance(raw_val, bool) else None
            sort_val = bool(val) if col.is_exists_ordering else val
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if val is None:
                return f"{td_open}</td>"
            icon = self.static.true_icon if val else self.static.false_icon
            return f"{td_open}{icon}</td>"

        if cf.kind in ("select", "radio"):
            val = raw_val
            if isinstance(val, list) and val and not cf.multiple:
                val = val[0]
            elif isinstance(val, str) and cf.multiple:
                val = [val]
            choices = cf.choices
            sort_dict: dict[str, str] | None = None
            labels: list[str] = []
            if val:
                if isinstance(val, list):
                    sort_dict = {v: choices[v] for v in val if isinstance(v, str) and v in choices}
                    labels = list(dict.fromkeys(sort_dict.values()))
                elif isinstance(val, str) and val in choices:
                    label = choices[val]
                    sort_dict = {val: label}
                    labels = [label]
            sort_val: object = bool(sort_dict) if col.is_exists_ordering else sort_dict
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if val is None or not labels:
                return f"{td_open}</td>"
            inner = "".join(
                f'<p class="text-kind-default" data-kind="{entity_kind}">'
                f"{escape(label)}</p>"
                for label in labels
            )
            return f"{td_open}{inner}</td>"

        if cf.kind == "link_out":
            is_map = isinstance(raw_val, Mapping)
            label = (raw_val.get("title") or raw_val.get("name")) if is_map else None
            sort_val: object = label.lower() if isinstance(label, str) and label else None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=False,
                form_value=None,
                form_generation=None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if not is_map or not raw_val.get("url"):
                return f"{td_open}</td>"
            href = str(escape(str(raw_val.get("url"))))
            title = str(escape(str(raw_val.get("title") or "")))
            return (
                f"{td_open}"
                f'<a class="{self.static.link_default_class}" data-kind="{entity_kind}"'
                f' href="{href}" target="_blank">{title}</a></td>'
            )

        if cf.kind == "link_in":
            is_map = isinstance(raw_val, Mapping)
            label = (raw_val.get("title") or raw_val.get("name")) if is_map else None
            sort_val = label.lower() if isinstance(label, str) and label else None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=False,
                form_value=None,
                form_generation=None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if not is_map:
                return f"{td_open}</td>"
            return f"{td_open}{self.format_name(raw_val)}</td>"

        if cf.kind == "email":
            sort_val = raw_val if raw_val is not None else None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=raw_val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if not raw_val:
                return f"{td_open}</td>"
            val_esc = str(escape(str(raw_val)))
            return (
                f"{td_open}"
                f'<a href="mailto:{val_esc}" class="{_EMAIL_LINK_CLASS}">'
                f"{val_esc}</a></td>"
            )

        if cf.kind == "tel":
            sort_val = raw_val if raw_val is not None else None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            form_val = (
                _format_us_tel_form_value(str(raw_val))
                if editable and raw_val
                else None
            )
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=form_val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if not raw_val:
                return f"{td_open}</td>"
            return f"{td_open}{escape(formatters.format_phone(str(raw_val)))}</td>"

        if cf.kind == "date":
            utc_dt: datetime | None = None
            if isinstance(raw_val, datetime):
                utc_dt = (
                    raw_val.astimezone(UTC)
                    if raw_val.tzinfo
                    else raw_val.replace(tzinfo=self.tz).astimezone(UTC)
                )
            elif isinstance(raw_val, str) and raw_val:
                try:
                    if OLD_FORMAT.match(raw_val):
                        parsed = datetime.strptime(raw_val, "%Y-%m-%d %H:%M:%S").replace(
                            tzinfo=UTC
                        )
                    else:
                        parsed = datetime.fromisoformat(raw_val)
                    if not parsed.tzinfo:
                        return self._render_generic_cell(col, entity, form_generation)
                    utc_dt = parsed.astimezone(UTC)
                except ValueError:
                    return self._render_generic_cell(col, entity, form_generation)
            elif raw_val is not None:
                return self._render_generic_cell(col, entity, form_generation)

            sort_val = utc_dt.timestamp() if utc_dt else None
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            user_dt = utc_dt.astimezone(self.tz) if utc_dt else None
            form_val = user_dt.date().isoformat() if (editable and user_dt) else None
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=form_val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if user_dt is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(self.format_date(user_dt))}</td>"

        if cf.kind == "time":
            parsed_time: datetime | None = None
            if isinstance(raw_val, str) and raw_val:
                try:
                    parsed_time = datetime.strptime(raw_val, "%H:%M")
                except ValueError:
                    return self._render_generic_cell(col, entity, form_generation)
            elif raw_val is not None:
                return self._render_generic_cell(col, entity, form_generation)
            sort_val: object = parsed_time
            if col.is_exists_ordering:
                sort_val = bool(sort_val)
            form_val = parsed_time.strftime("%H:%M") if (editable and parsed_time) else None
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=editable,
                form_value=form_val,
                form_generation=form_generation if editable else None,
                field_id=field_id,
                label_escaped=cf.label_escaped,
            )
            if parsed_time is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(formatters.format_time(parsed_time))}</td>"

        return self._render_generic_cell(col, entity, form_generation)

    def _render_fast_page_core_cell(
        self,
        col: _ColumnSpec,
        entity: Entity,
        *,
        db: Mapping[str, object],
        urlsafe_key: str,
        entity_name: str,
        can_edit: bool,
        form_generation: int,
        form: Form | None,
    ) -> str | None:
        fid = col.field_id
        if fid == "name" and not col.parent:
            name_val = entity_name or None
            sort_val = (
                name_val.removeprefix("The ").lower() if name_val else None
            )
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=sort_val,
                editable=can_edit,
                form_value=name_val,
                form_generation=form_generation if can_edit else None,
                field_id="name",
                label_escaped=col.label_escaped,
            )
            if name_val is None:
                return f"{td_open}</td>"
            details = {"id": urlsafe_key, "kind": "page", "name": name_val}
            return f"{td_open}{self.format_name(details, link=col.link, parent=False)}</td>"

        if fid == "image":
            if "image" in entity.properties._instances:
                return None
            raw_assets = db.get("assets")
            if entity._assets is not None:  # type: ignore[attr-defined]
                assets = entity._assets  # type: ignore[attr-defined]
            elif isinstance(raw_assets, str) and raw_assets and raw_assets != "{}":
                assets = json.loads(raw_assets)
                entity._assets = assets  # type: ignore[attr-defined]
            else:
                assets = None

            img_def = assets.get("image") if isinstance(assets, Mapping) else None
            if not isinstance(img_def, Mapping) or not img_def:
                return (
                    "<td data-sort-value='false'"
                    ' data-column="image"'
                    f' data-label="{col.label_escaped}"></td>'
                )
            if (
                img_def.get("type") == "image"
                and img_def.get("visibility", "private") == "private"
            ):
                path = img_def.get("path")
                ext = str(path).split(".")[-1] if path else "jpeg"
                thumb_src = f"/assets/{urlsafe_key}/image.{ext}?thumb=1"
                return (
                    "<td data-sort-value='true'"
                    ' data-column="image"'
                    f' data-label="{col.label_escaped}">'
                    f'<img src="{escape(thumb_src)}" width="80" height="40"'
                    f' alt="{escape(entity_name)} image"'
                    ' loading="lazy" decoding="async" class="object-cover">'
                    "</td>"
                )
            return None

        if fid == "description":
            desc = db.get("description")
            val = desc if isinstance(desc, str) and desc else None
            td_open = self._render_td_open(
                is_compact=col.is_compact,
                is_textarea=col.is_textarea,
                sort_value=bool(val),
                editable=False,
                form_value=None,
                form_generation=None,
                field_id="description",
                label_escaped=col.label_escaped,
            )
            if val is None:
                return f"{td_open}</td>"
            return f"{td_open}{escape(val)}</td>"

        if fid == "modified":
            mod = db.get("modified")
            if isinstance(mod, datetime):
                utc_dt = mod.astimezone(UTC) if mod.tzinfo else mod.replace(tzinfo=UTC)
                user_dt = utc_dt.astimezone(self.tz)
                td_open = self._render_td_open(
                    is_compact=col.is_compact,
                    is_textarea=col.is_textarea,
                    sort_value=utc_dt.timestamp(),
                    editable=False,
                    form_value=None,
                    form_generation=None,
                    field_id="modified",
                    label_escaped=col.label_escaped,
                )
                return f"{td_open}{escape(self.format_date(user_dt))}</td>"
            return None

        if fid == "form":
            if form is None:
                return (
                    f'<td data-column="form" data-label="{col.label_escaped}"></td>'
                )
            if not self.related_view_allowed(form):
                return (
                    f"<td data-sort-value='{_json_attr({form.hash: form.name})}'"
                    f' data-column="form" data-label="{col.label_escaped}"></td>'
                )
            ref = self.related_ref_details(form)
            sort_val = {ref["hash"]: ref.get("name")}
            return (
                f"<td data-sort-value='{_json_attr(sort_val)}'"
                f' data-column="form" data-label="{col.label_escaped}">'
                f"{self.format_name(ref)}</td>"
            )

        return None

    def render_row(self, entity: Entity) -> str:
        entity_kind = entity.entity_kind
        is_user_row = entity_kind == "user"
        identity: Entity = (
            cast("Entity", getattr(entity, "page", entity)) if is_user_row else entity
        )
        db = entity.db

        is_standard_page = entity_kind == "page" and not db.get("user")
        form: Form | None = None
        if is_standard_page:
            form_prop = entity.properties._instances.get("form")
            if form_prop is not None and getattr(form_prop, "is_set", False):
                form = cast("Form | None", getattr(form_prop, "value", None))
            elif not db.get("form"):
                form = None
            else:
                form = cast("Form | None", getattr(entity, "form", None))

            entity_restricted_stored = db.get("restricted_to")
            form_restricted_stored = (
                self.form_stored_restrictions(form) if form is not None else []
            )
            has_restrictions = bool(entity_restricted_stored or form_restricted_stored)

            if has_restrictions:
                restricted = entity.restricted_access(self.viewer)
                fingerprint = entity.fingerprint
            else:
                restricted = not self.is_authenticated
                mod = db.get("modified")
                mod_dt = mod if isinstance(mod, datetime) else datetime.now(UTC)
                form_version = (
                    str(form.db.get("version") or "") if form is not None else ""
                )
                fingerprint = restricted_fingerprint(
                    base_fingerprint(mod_dt), {}, form_version=form_version
                )

            if entity._readonly is not None:
                readonly = entity._readonly
            elif restricted:
                readonly = True
                entity._readonly = True
            else:
                readonly = not self.fast_has_permission(entity, Action.EDIT)
                entity._readonly = readonly

            if self.embedded or restricted:
                can_delete = False
            else:
                can_delete = self.fast_has_permission(entity, Action.DELETE)

            urlsafe_key = entity.urlsafe_key
            entity_hash = str(db.get("hash") or entity.hash)
            mod_val = db.get("modified")
            if isinstance(mod_val, datetime):
                modified_iso = mod_val.isoformat()
            else:
                entity_mod = entity.modified
                modified_iso = entity_mod.isoformat() if entity_mod is not None else ""
            entity_name = str(db.get("name") or "")
        else:
            urlsafe_key = identity.urlsafe_key
            entity_hash = str(identity.hash)
            fingerprint = identity.fingerprint
            identity_mod = identity.modified
            modified_iso = identity_mod.isoformat() if identity_mod is not None else ""
            readonly = bool(entity.readonly)
            can_delete = (not self.embedded) and bool(entity.allowed(Action.DELETE))
            entity_name = str(entity.name or "")

        parts: list[str] = [
            f'<tr data-key="{escape(urlsafe_key)}"'
            f' data-hash="{escape(entity_hash)}"'
            " lp-entity"
            f' data-fingerprint="{escape(fingerprint)}"'
            f' data-modified="{escape(modified_iso)}"'
            " lp-link"
        ]
        if not self.embedded:
            parts.append(' class="cursor-pointer"')
        if self.table_kind == "user":
            is_pub = "true" if getattr(entity, "is_public", False) else "false"
            parts.append(f' data-public="{is_pub}"')
        parts.append(f' data-readonly="{"true" if readonly else "false"}">')

        # Prepare fast submission path for active Pages (and non-completed Tasks)
        # whose Form matches their stored generation.
        entity_gen: int | None = None
        compiled_schema: dict[str, _CompiledField] | None = None
        raw_sub: Mapping[str, object] | None = None
        core_registry = entity.properties._registry
        can_edit = not readonly and not (
            entity_kind == "task" and bool(db.get("completed"))
        )

        if entity_kind in ("page", "task"):
            entity_gen = int(cast("int | str", db.get("generation", 0) or 0))
            if not is_standard_page and getattr(entity.properties.form, "is_set", False):
                form = cast("Form | None", getattr(entity, "form", None))
            stored_form_key = db.get("form")
            if (
                form is not None
                and not db.get("completed_submission")
                and not db.get("default_submission")
                and not (entity_kind == "task" and bool(db.get("completed")))
                and "submission" not in entity.properties._instances
                and (form.key is stored_form_key or form.key == stored_form_key)
                and int(cast("int | str", form.db.get("generation", 0) or 0)) == entity_gen
            ):
                raw = db.get("submission")
                if raw is None or raw == "":
                    raw_sub = {}
                    compiled_schema = self.compiled_schema(form, entity_gen)
                elif isinstance(raw, Mapping):
                    raw_sub = raw
                    compiled_schema = self.compiled_schema(form, entity_gen)
                elif isinstance(raw, str):
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, Mapping):
                            raw_sub = parsed
                            compiled_schema = self.compiled_schema(form, entity_gen)
                    except ValueError:
                        raw_sub = None

        for col in self.columns:
            fid = col.field_id
            if is_standard_page and fid in core_registry:
                fast_core = self._render_fast_page_core_cell(
                    col,
                    entity,
                    db=db,
                    urlsafe_key=urlsafe_key,
                    entity_name=entity_name,
                    can_edit=can_edit,
                    form_generation=entity_gen or 0,
                    form=form,
                )
                if fast_core is not None:
                    parts.append(fast_core)
                    continue
            if compiled_schema is not None and raw_sub is not None and fid not in core_registry:
                cf = compiled_schema.get(fid)
                if cf is None:
                    compact_attr = ' data-compact="true"' if col.is_compact else ""
                    textarea_attr = ' data-column-type="textarea"' if col.is_textarea else ""
                    parts.append(
                        f"<td{compact_attr}{textarea_attr}"
                        f' data-column="{escape(fid)}"'
                        f' data-label="{col.label_escaped}"></td>'
                    )
                    continue
                parts.append(
                    self._render_fast_submission_cell(
                        col,
                        cf,
                        raw_sub,
                        entity=entity,
                        entity_kind=entity_kind,
                        can_edit=can_edit,
                        form_generation=entity_gen or 0,
                    )
                )
                continue

            parts.append(self._render_generic_cell(col, entity, entity_gen))

        if not self.embedded:
            if can_delete:
                modal_route = (
                    self.delete_modal_url(entity.urlsafe_key) if is_user_row else None
                )
                btn = self.format_delete_button(f"Delete {entity_name}", modal_route)
                parts.append(f'<td data-column="delete">{btn}</td>')
            else:
                parts.append('<td data-column="delete"></td>')

        parts.append("</tr>")
        return "".join(parts)

    def render_tbody(
        self,
        entities: Sequence[Entity],
        *,
        card: bool = False,
        prefetch: bool = False,
    ) -> str:
        st = self.static
        is_filter = bool(getattr(self.parent, "is_filter", False))
        route = getattr(self.parent, "route", None)
        append = getattr(self.parent, "append", None)
        widget = "IndexTable" if not self.embedded else "EmbeddedTable"

        parts: list[str] = [f'<tbody class="{st.tbody_class}"']
        if prefetch and not is_filter and not card:
            parts.append(" lp-prefetch")
        if route:
            parts.append(f' data-route="{escape(str(route))}"')
        parts.append(f' data-persistent="true" data-widget="{widget}">')

        if not entities:
            col_count = len(self.table.columns)
            kind_esc = str(escape(self.table_kind))
            if card and not is_filter:
                parts.append(
                    '<tr data-role="loading" data-visible="true" aria-live="polite">'
                    f'<td colspan="{col_count + 1}" role="status"'
                    f' class="{st.loading_cell_class}">'
                    f"Loading {kind_esc}s…</td></tr>"
                )
            if is_filter:
                parts.append(
                    f'<tr class="text-kind-default font-semibold italic"'
                    f' data-kind="{kind_esc}" data-visible="true" data-role="empty">'
                    f'<td colspan="{col_count}" class="text-center py-4 text-lg">'
                    f"No matching {kind_esc}s found</td></tr>"
                )
            else:
                parts.append(
                    f'<tr class="text-kind-default font-semibold italic"'
                    f' data-kind="{kind_esc}" data-visible="false" data-role="empty">'
                    f'<td colspan="{col_count}" class="text-center py-4 text-lg">'
                    f"No {kind_esc}s created yet</td></tr>"
                )
        else:
            for entity in entities:
                parts.append(self.render_row(entity))

        if append and not is_filter:
            lazy_attr = (
                ' data-lazy="true"'
                if getattr(self.parent, "lazy_pagination", False)
                else ""
            )
            parts.append(
                f'<tr lp-load data-route="{escape(str(append))}"{lazy_attr} class="hidden"></tr>'
            )

        parts.append("</tbody>")
        return "".join(parts)


def _normalize_entities(entities: object) -> list[Entity]:
    if isinstance(entities, Undefined) or entities is None:
        return []
    if isinstance(entities, (str, bytes)):
        return []
    if isinstance(entities, list):
        return entities
    if isinstance(entities, Iterable):
        return list(entities)
    return []


def render_table_rows(
    entities: object, parent: object, *, card: bool = False
) -> Markup:
    """Render a full ``<tbody>...</tbody>`` for an index or filter table."""
    ctx = _TableRenderContext(parent)
    return Markup(
        ctx.render_tbody(
            _normalize_entities(entities),
            card=card,
            prefetch=isinstance(entities, Undefined),
        )
    )


def render_table_row(entity: Entity, parent: object) -> Markup:
    """Render a single ``<tr>...</tr>`` for an index or filter table."""
    ctx = _TableRenderContext(parent)
    return Markup(ctx.render_row(entity))


def render_table_rows_batch(
    entities: Sequence[Entity], parent: object
) -> list[str]:
    """Render multiple standalone ``<tr>...</tr>`` strings sharing one context."""
    ctx = _TableRenderContext(parent)
    return [ctx.render_row(entity) for entity in entities]
