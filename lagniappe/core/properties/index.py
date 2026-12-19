from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..entities.entity import Entity
    from ..entities.site import Site
    from ..entities.history import TaskHistory
    from ..entities.task import Task

from ..definitions import Action
from ..entities import Entities
from ..tools.auth.context import current_context_user
from .base_property import build_field
from .base_columns import Columns
from .common_entity import Created, Description, Modified, Name
from .common_related import Categories, Projects
from .form import FormType
from .task_related import AssignedBy, AssignedTo, CompletedBy, TaskFiles, TaskPage, TaskStatus
from .task_dates import Completed, CompletedOn, DueDate
from .user_related import Groups
from .user_entity import Email, LastLogin
from ..mixins import ColumnMixin


class TaskTable(Columns["Entity | Site"]):
    _id = "table"
    _kind = "task"

    def __init__(self, *args: object, entity: Entity | Site | None = None, **kwargs: object) -> None:
        self.column_fields = [
            Completed,
            Name,
            TaskPage,
            TaskStatus,
            Description,
            DueDate,
            AssignedTo,
            AssignedBy,
            CompletedOn,
            CompletedBy,
            Created,
            Modified,
        ]
        self.default_selected = (Completed, Name, DueDate, Modified)
        super().__init__(*args, entity=entity, **kwargs)

    @property
    def fields(self) -> dict[str, ColumnMixin]:
        if cached := getattr(self, "_fields", None):
            return cached

        fields: dict[str, ColumnMixin] = {}
        for f in self.column_fields:
            field = build_field(f, self.entity)
            field.selected = isinstance(field, self.default_selected)
            fields[field.id] = field

        project = (
            self.entity
            if isinstance(self.entity, Entities.PROJECT)
            else getattr(self.entity, "_project", None)
        )
        if isinstance(project, Entities.PROJECT):
            viewer = current_context_user(getattr(self.entity, "user", None))
            form_models: dict[str, list[str]] = {}
            ordered_forms = []
            for model in project.model_tasks:
                form = model.form
                if (
                    not form
                    or form.db.get("pending_form_change")
                    or not form.allowed(Action.VIEW, user=viewer)
                ):
                    continue
                if form.hash not in form_models:
                    form_models[form.hash] = []
                    ordered_forms.append(form)
                form_models[form.hash].append(model.hash)
            for form in ordered_forms:
                model_hashes = form_models[form.hash]
                for field_id, field in form.fields.items():
                    if field_id not in fields and isinstance(field, ColumnMixin):
                        field.selected = False
                        fields[field_id] = field
                        self._column_groups[field_id] = {
                            "form_hash": form.hash,
                            "form_name": form.name,
                            "default_form": False,
                            "model_hashes": model_hashes,
                        }

        self._fields = fields
        return self._fields


class TaskHistoryTable(Columns["Task | TaskHistory"]):
    _id = "table"
    _kind = "task"
    _embedded = True
    default_selected = (CompletedOn, Name, Description)

    def __init__(self, *args: object, entity: Task | TaskHistory | None = None, **kwargs: object) -> None:
        self.column_fields = [
            CompletedOn,
            Name,
            Description,
            CompletedBy,
            TaskFiles,
        ]
        super().__init__(*args, entity=entity, **kwargs)

    @property
    def fields(self) -> dict[str, ColumnMixin]:
        if cached := getattr(self, "_fields", None):
            return cached

        fields: dict[str, ColumnMixin] = {}
        for f in self.column_fields:
            field = build_field(f, self.entity)
            fields[field.id] = field

        definition = getattr(self.entity, "submission_definition", None)
        form = definition.source if definition is not None else self.entity.form
        if form and not form.db.get("pending_form_change"):
            fields.update(
                {
                    f.id: f
                    for f in form.fields.values()
                    if isinstance(f, ColumnMixin)
                }
            )

        for field in fields.values():
            field.selected = isinstance(field, self.default_selected)
            if isinstance(field, Name):
                field.link = False
                field.parent = False

        self._fields = fields
        return self._fields


class FormTable(Columns["Entity | Site"]):
    _id = "table"
    _kind = "form"

    def __init__(self, *args: object, entity: Entity | Site | None = None, **kwargs: object) -> None:
        self.column_fields = [Name, FormType, Categories, Projects, Modified]
        super().__init__(*args, entity=entity, **kwargs)

        for field in self.fields.values():
            field.selected = True


class UserTable(Columns["Entity | Site"]):
    _id = "table"
    _kind = "user"

    def __init__(self, *args: object, entity: Entity | Site | None = None, **kwargs: object) -> None:
        self.column_fields = [Name, Email, Groups, LastLogin, Modified]
        super().__init__(*args, entity=entity, **kwargs)

        for field in self.fields.values():
            field.selected = True
