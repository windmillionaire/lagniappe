"""Plan deterministic Page and Task mutations for one mapped CSV row."""

from __future__ import annotations

import hashlib
from itertools import zip_longest
import json
from typing import TYPE_CHECKING, Any, cast

from lagniappe.core.definitions import Fetch, FetchReason, IngressMutationPlan
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.form_inputs import TextInput
from lagniappe.core.properties.form_select import CategoricalElement
from lagniappe.core.properties.form_table import Table
from lagniappe.core.tools import dates
from lagniappe.core.tools.files import find_page as files
from lagniappe.core.tools.files.html import render_markdown
from lagniappe.core.tools.forms.definitions import capture_completed_submission
from lagniappe.core.tools.tasks.ordering import page_task_roots

from .mapping import IngressMapping, _form_fields
from .parser import CsvColumns, CsvRow

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.form import Form
    from lagniappe.core.entities.ingress import Ingress

    from .service import IngressService


class IngressMutationPlanner:
    """Convert one mapped CSV row into deterministic entity mutations."""

    Entities = Entities
    dates = dates
    files = files

    def __init__(
        self,
        entity: Ingress,
        *,
        row_index: int = 0,
        service: IngressService | None = None,
    ) -> None:
        self.entity = entity
        self.row_index = row_index
        self.service = service
        self.mapping = IngressMapping(entity)
        self.created_entities: list[Entity] = []
        self._history_index = 0

    @property
    def separator(self) -> str | None:
        """Use the saved multi-value separator for categorical submission fields."""
        return self.entity.properties.choose_form.separator

    @property
    def columns(self) -> CsvColumns | None:
        return self.entity.properties.process_csv.columns

    @property
    def field_map(self) -> dict[str, list[str]]:
        verify = self.entity.properties.verify_import
        return getattr(
            verify,
            "field_map",
            self.entity.properties.assign_columns.field_map,
        )

    @property
    def entity_type(self) -> str | None:
        return self.entity.properties.choose_type.entity_type

    @property
    def fuzzy_page_match(self) -> bool | None:
        return self.entity.properties.verify_import.fuzzy_page

    @property
    def combine_history(self) -> bool:
        return bool(getattr(self.entity.properties.verify_import, "combine_history", False))

    def fuzzy_match(self, field_id: str) -> bool:
        verify = self.entity.properties.verify_import
        method = getattr(verify, "fuzzy_match", None)
        return (
            cast(bool, method(field_id)) if callable(method) else self.mapping.fuzzy_match(field_id)
        )

    @property
    def form(self) -> Form | None:
        return self.entity.form

    @staticmethod
    def _message_strings(messages):
        if not messages:
            return []
        if isinstance(messages, (str, ValidationError)):
            return [str(messages)]
        try:
            return [str(message) for message in messages]
        except TypeError:
            return [str(messages)]

    def _extend_messages(self, result, message_type, messages):
        result.setdefault(message_type, []).extend(self._message_strings(messages))

    def _deterministic_key(self, kind, role):
        if not self.service:
            return None
        return self.service.entity_key(
            kind,
            f"row:{self.row_index}:{role}",
        )

    def plan(self, row: CsvRow) -> IngressMutationPlan:
        columns = self.columns
        if columns is None:
            raise ValidationError("The CSV column mapping is missing.")
        values = {
            columns[column_id]["label"]: value
            for column_id, value in row.items()
            if value
        }
        result: dict[str, Any] = {"row": json.dumps(values, sort_keys=True)}
        try:
            to_validate = self._get_to_validate(row, result)
            if self.entity_type == "task":
                created = self._create_task(row, to_validate, result)
                if created and created.new_history_created:
                    for history in created.new_history_created:
                        text = (
                            f"Completed on {history.completed_on.strftime('%d %b %Y')}"
                        )
                        result.setdefault("history", []).append(text)
                    if result.get("appended"):
                        history_keys = [
                            history.urlsafe_key
                            for history in created.new_history_created
                            if getattr(history, "urlsafe_key", None)
                        ]
                        if history_keys:
                            result["history_keys"] = history_keys
                if created:
                    result["entity"] = created.details
                    self._collect_submission_messages(result, created)
                    self._collect_submission_messages(
                        result, *created.new_history_created
                    )
                    self.created_entities.append(created)
            else:
                created = self._create_page(to_validate)
                result["entity"] = created.details
                self._collect_submission_messages(result, created)
                self.created_entities.append(created)

            for field in _form_fields(self.form).values():
                self._extend_messages(result, "warnings", field.warnings)
                self._extend_messages(result, "errors", field.errors)
        except ValidationError as error:
            # Tasks may already be staged when submission validation fails.
            # Do not hand any part of a rejected row to the mutation executor.
            self.created_entities.clear()
            result.pop("entity", None)
            result.pop("history", None)
            result.setdefault("errors", []).append(str(error))
        # Unexpected failures must reach the service's resumable failure boundary,
        # rather than returning a partially staged row as a successful plan.

        entities = []
        seen = set()
        for entity in self.created_entities:
            marker = getattr(entity, "key", None) or id(entity)
            if marker in seen:
                continue
            seen.add(marker)
            entities.append(entity)
        idempotency_key = (
            self.service.idempotency_key(f"row:{self.row_index}")
            if self.service
            else f"row:{self.row_index}"
        )
        result["idempotency_key"] = idempotency_key
        return IngressMutationPlan(
            row_index=self.row_index,
            idempotency_key=idempotency_key,
            result=result,
            entities=tuple(entities),
        )

    def _collect_submission_messages(self, result, *entities):
        for entity in entities:
            submission = getattr(
                getattr(entity, "properties", None), "submission", None
            )
            for field in getattr(submission, "fields", {}).values():
                self._extend_messages(result, "warnings", field.warnings)
                self._extend_messages(result, "errors", field.errors)

    def _get_to_validate(self, row, result):
        to_validate = {}

        def join_values(values, separator=" "):
            return separator.join(
                str(value).strip()
                for value in values
                if value is not None and str(value).strip()
            )

        def import_value(field, values):
            if not values or not any(values):
                return None
            if isinstance(field, (CategoricalElement, TextInput)):
                return values if isinstance(values, list) else [values]
            if getattr(field, "icon", None) == "textarea":
                return join_values(values)
            if len(values) > 1:
                result.setdefault("warnings", []).append(
                    f"Field '{field.label}': Cannot have multiple values"
                )
                return None
            return values[0]

        for field_id, field in _form_fields(self.form).items():
            column_ids = self.field_map.get(field_id)
            if isinstance(field, Table):
                values = [
                    [
                        import_value(field.fields.get(sub_field_id), [row.get(cid)])
                        for cid in self.field_map.get(sub_field_id, [])
                    ]
                    for sub_field_id in field.fields
                ]
                table_rows = (
                    [list(value) for value in zip_longest(*values, fillvalue=None)]
                    if any(values)
                    else []
                )
                to_validate[field_id] = [value for value in table_rows if any(value)]
            elif column_ids:
                to_validate[field_id] = import_value(
                    field, [row.get(column_id) for column_id in column_ids]
                )

        special_fields = (
            ("name", "description", "document")
            if self.entity_type == "page"
            else ("name", "description")
        )
        verify = self.entity.properties.verify_import
        column_map = getattr(
            verify,
            "column_map",
            self.entity.properties.assign_columns.column_map,
        )
        for field_id in special_fields:
            if to_validate.get(field_id):
                continue
            column_ids = [
                column_id
                for column_id, field in column_map.items()
                if field["id"] == field_id
            ]
            separator = "\n\n" if field_id == "document" else " "
            to_validate[field_id] = (
                join_values([row.get(column_id) for column_id in column_ids], separator=separator)
                if column_ids
                else None
            )
        return to_validate

    def _new_page(self, data):
        key = self._deterministic_key("page", "entity")
        if key is None:
            return self.Entities.PAGE.create(data)
        page = self.Entities.PAGE(key)
        page.kind = page.entity_kind
        page.update(data)
        return page

    def _create_page(self, to_validate):
        page = self._new_page({"form": self.form, "model": self.entity.parent})
        page.import_submission(to_validate, self)
        for attribute in ("name", "description"):
            value = getattr(page.submission, "get", lambda *_: None)(attribute)
            value = value or to_validate.get(attribute)
            if isinstance(value, list):
                value = " ".join(
                    str(item).strip()
                    for item in value
                    if item is not None and str(item).strip()
                )
            setattr(page, attribute, value)
        if not _form_fields(self.form).get("document"):
            raw_document = to_validate.get("document")
            if isinstance(raw_document, list):
                document_text = "\n\n".join(
                    str(item).strip()
                    for item in raw_document
                    if item is not None and str(item).strip()
                )
            elif isinstance(raw_document, str):
                document_text = raw_document.strip()
            else:
                document_text = ""
            if document_text:
                rendered_html = str(render_markdown(document_text)).strip()
                if rendered_html:
                    page.properties.document.save(html=rendered_html)
        return page

    def _get_due_date(self, row, task):
        due_dates = [row.get(cid) for cid in self.field_map.get("due_date", [])]
        parsed = [
            self.dates.parse_imported_date_as_utc(value) for value in due_dates if value
        ] + [task.due_date]
        parsed = [value for value in parsed if value]
        return max(parsed) if parsed else None

    def _get_completed_on(self, row):
        values = [row.get(cid) for cid in self.field_map.get("completed_on", [])]
        return sorted(
            value
            for value in (
                self.dates.parse_imported_date_as_utc(raw) for raw in values if raw
            )
            if value
        )

    def _history_key(self, role, *, parent=None):
        if not self.service:
            return None
        role_id = f"row:{self.row_index}:history:{self._history_index}:{role}"
        key = (
            self.service.entity_key("task_history", role_id, parent=parent)
            if parent is not None
            else self.service.entity_key("task_history", role_id)
        )
        self._history_index += 1
        return key

    def _set_history(self, task, row, to_validate, *, reused_external=False):
        due_date = self._get_due_date(row, task)
        completed_on = self._get_completed_on(row)
        if due_date and any(value > due_date for value in completed_on):
            due_date = None
        record_history_only = bool(
            completed_on
            and not task.completed
            and (reused_external or (self.combine_history and due_date))
        )
        for date_completed in completed_on:
            if record_history_only:
                self._record_completed_history(task, date_completed, to_validate)
            else:
                self._apply_completed_import(task, date_completed, to_validate)
        if due_date and task.completed:
            key = self._history_key("due-uncomplete", parent=task)
            task.uncomplete(history_key=key) if key else task.uncomplete()
        if not completed_on and not task.completed and not reused_external:
            task.import_submission(to_validate, self)
        if due_date and task.due_date != due_date:
            task.due_date = due_date
        return task

    def _apply_completed_import(self, task, completed_on, to_validate):
        current = task.completed_on if task.completed else None
        if current and completed_on <= current:
            self._record_completed_history(task, completed_on, to_validate)
            return
        if task.completed:
            key = self._history_key("advance-completion", parent=task)
            task.uncomplete(history_key=key) if key else task.uncomplete()
        task.import_submission(to_validate, self)
        task.completed = True
        task.completed_on = completed_on
        task.completed_by = None
        task.assigned_to = None
        task.due_date = None
        if isinstance(self.Entities.TASK, type) and isinstance(task, self.Entities.TASK):
            capture_completed_submission(task)

    def _record_completed_history(self, task, completed_on, to_validate):
        values = {
            "completed_on": completed_on,
            "files": [],
            "submission": None,
            "name": getattr(task, "name", None) or to_validate.get("name"),
            "description": to_validate.get("description"),
            "form": self.form or getattr(task, "form", None),
        }
        key = self._history_key("older-completion", parent=task)
        if key:
            values["history_key"] = key
        history = task.create_history_entry(**values)
        history.import_submission(to_validate, self)
        return history

    def _new_task(self, data, *, key=None):
        key = key if key is not None else self._deterministic_key("task", "entity")
        if key is None:
            return self.Entities.TASK.create(data)
        task = self.Entities.TASK(key)
        task.kind = task.entity_kind
        task.completed = False
        task.update(data)
        return task

    @staticmethod
    def _normalize_task_name(name: object) -> str:
        if not isinstance(name, str):
            return ""
        return " ".join(name.split()).casefold()

    def _group_task_key(self, page_id: object, effective_task_name: object):
        if not self.service:
            return None
        normalized = self._normalize_task_name(effective_task_name)
        token = hashlib.sha256(f"{page_id}\0{normalized}".encode()).hexdigest()
        return self.service.entity_key("task", f"group:{token}")

    def _task_is_compatible(self, candidate, page, normalized_name: str) -> bool:
        if not (isinstance(self.Entities.TASK, type) and isinstance(candidate, self.Entities.TASK)):
            return False
        if candidate.properties.page.key != getattr(page, "key", None):
            return False
        if self._normalize_task_name(candidate.name) != normalized_name:
            return False
        expected_form_key = self.form.key if self.form is not None else None
        if candidate.properties.form.key != expected_form_key:
            return False
        expected_model_key = self.entity.model.key if self.entity.model is not None else None
        return candidate.properties.model.key == expected_model_key

    def _resolve_grouped_task(self, page, page_id, effective_task_name, data):
        """Return (task, reused_external) for combine-into-history task imports."""
        normalized_name = self._normalize_task_name(effective_task_name)
        cache_key = (str(page_id), normalized_name)
        is_testing = getattr(self.entity, "_testing", False)
        if is_testing and self.service is not None:
            in_memory = getattr(self.service, "_grouped_testing_tasks", None)
            if in_memory is None:
                in_memory = {}
                self.service._grouped_testing_tasks = in_memory
            existing = in_memory.get(cache_key)
            if existing is not None:
                return existing, False

        group_key = self._group_task_key(page_id, effective_task_name)
        fetch_one = getattr(self.Entities, "fetch_one", None)
        can_fetch = callable(fetch_one) and isinstance(self.Entities.TASK, type) and not is_testing
        if group_key is not None and can_fetch:
            existing_import_task = fetch_one(
                group_key,
                request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
            )
            if isinstance(existing_import_task, self.Entities.TASK):
                return existing_import_task, False

        if can_fetch:
            cached_external_keys = (
                getattr(self.service, "_grouped_external_keys", None)
                if self.service is not None
                else None
            )
            if cached_external_keys is not None and cache_key in cached_external_keys:
                external_key = cached_external_keys[cache_key]
                if external_key is not None:
                    external = fetch_one(
                        external_key,
                        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
                    )
                    if isinstance(external, self.Entities.TASK):
                        return external, True
            else:
                matched_key = None
                for candidate in page_task_roots(page):
                    if self._task_is_compatible(candidate, page, normalized_name):
                        matched_key = candidate.key
                        break
                if self.service is not None:
                    if cached_external_keys is None:
                        cached_external_keys = {}
                        self.service._grouped_external_keys = cached_external_keys
                    cached_external_keys[cache_key] = matched_key
                if matched_key is not None:
                    external = fetch_one(
                        matched_key,
                        request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
                    )
                    if isinstance(external, self.Entities.TASK):
                        return external, True

        created = self._new_task(data, key=group_key)
        if is_testing and self.service is not None:
            self.service._grouped_testing_tasks[cache_key] = created
        return created, False

    def _load_task_page(self, page_id):
        fetch_one = getattr(self.Entities, "fetch_one", None)
        if callable(fetch_one) and isinstance(self.Entities.PAGE, type):
            return fetch_one(
                page_id,
                request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
            )
        return self.Entities.PAGE(page_id)

    def _create_task(self, row, to_validate, result):
        task_name = " ".join(
            str(row.get(column_id)).strip()
            for column_id in self.field_map.get("task_name", [])
            if row.get(column_id) is not None and str(row.get(column_id)).strip()
        )
        verify = self.entity.properties.verify_import
        map_to_value = to_validate.get(verify.index_from) or row.get(verify.index_from)
        target = (
            getattr(verify, "index_to_field", None) or self.mapping.index_to_field or {}
        )
        field_label = target.get("label")
        if isinstance(map_to_value, list):
            map_to_value = " ".join(
                str(value).strip()
                for value in map_to_value
                if value is not None and str(value).strip()
            )
        if not field_label:
            result.setdefault("errors", []).append("No page index field set")
            return None
        if not map_to_value:
            result.setdefault("errors", []).append(
                f"The '{field_label}' column does not contain a value in this row"
            )
            return None
        page_id = self._get_task_page(map_to_value, field_label, result)
        if not page_id:
            return None
        page = self._load_task_page(page_id)
        if page is None:
            result.setdefault("errors", []).append(
                f"No page found for {field_label}: '{map_to_value}'"
            )
            return None
        effective_task_name = (
            task_name or self.entity.properties.choose_parent.task_name
        )
        task_data = {
            "page": page,
            "form": self.entity.form,
            "name": effective_task_name,
            "description": to_validate.get("description"),
            "model": self.entity.model,
            "project": self.entity.project,
        }
        reused_external = False
        if self.combine_history:
            task, reused_external = self._resolve_grouped_task(
                page, page_id, effective_task_name, task_data
            )
            if reused_external:
                result["appended"] = True
        else:
            task = self._new_task(task_data)
        if task not in self.created_entities:
            self.created_entities.append(task)
        task = self._set_history(
            task, row, to_validate, reused_external=reused_external
        )
        if task_name and not reused_external:
            task.name = task_name
        return task

    def _get_task_page(self, map_to_value, field_label, result):
        match = self.files.find_page(
            map_to_value,
            match_field_label=field_label,
            fuzzy=self.fuzzy_page_match,
        )
        if match["warnings"]:
            self._extend_messages(result, "warnings", match["warnings"])
        if match["errors"]:
            self._extend_messages(result, "errors", match["errors"])
        return match["id"]
