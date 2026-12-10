"""Generate 1-row UTF-8 CSV import templates aligned to IngressMapping."""

from __future__ import annotations

import csv
import io
import re
from typing import TYPE_CHECKING

from lagniappe.core.properties.form_special import HTML, Signature, Status
from lagniappe.core.properties.form_table import Table

if TYPE_CHECKING:
    from lagniappe.core.entities.form import Form


_FILENAME_SLUG_RE = re.compile(r"[^a-z0-9]+")


def template_columns(
    form: Form | None = None,
    *,
    entity_type: str | None = None,
) -> list[str]:
    """Return ordered CSV header titles that auto-match IngressMapping.guess_field."""
    resolved_type = entity_type or getattr(form, "form_type", None) or "page"
    form_fields = (form.fields if form is not None else None) or {}
    columns: list[str] = []
    emitted_ids: set[str] = set()

    if resolved_type == "task":
        columns.extend(("Name", "Task Name", "Due Date", "Completed On"))
        emitted_ids.update({"name", "task_name", "due_date", "completed_on"})
    else:
        name_field = form_fields.get("name")
        columns.append(str(name_field.label).strip() if name_field and name_field.label else "Name")
        emitted_ids.add("name")

        desc_field = form_fields.get("description")
        columns.append(
            str(desc_field.label).strip() if desc_field and desc_field.label else "Description"
        )
        emitted_ids.add("description")

        if "document" not in form_fields:
            columns.append("Document")
            emitted_ids.add("document")

    for field_id, field in form_fields.items():
        if field_id in emitted_ids:
            continue
        if isinstance(field, (Signature, HTML, Status)):
            continue
        if isinstance(field, Table):
            for sub_field in field.fields.values():
                label = str(sub_field.label or "").strip()
                if label:
                    columns.append(label)
        else:
            label = str(field.label or "").strip()
            if label:
                columns.append(label)

    return columns


def render_template_csv(
    form: Form | None = None,
    *,
    entity_type: str | None = None,
) -> str:
    """Serialize a 1-row UTF-8 CSV header for bulk Page or Task import."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(template_columns(form, entity_type=entity_type))
    return buffer.getvalue()


def template_filename(name: str | None) -> str:
    """Build a safe ASCII download filename for a CSV import template."""
    slug = _FILENAME_SLUG_RE.sub("-", str(name or "").strip().casefold()).strip("-")
    slug = slug[:64].strip("-")
    return f"{slug}-import-template.csv" if slug else "import-template.csv"
