from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.history import TaskHistory
    from lagniappe.core.entities.page import Page
    from lagniappe.core.entities.task import Task
    from lagniappe.core.entities.user import User

import hashlib
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, UTC

from ...definitions import (
    Action,
    Fetch,
    FetchReason,
    MutationEffectType,
    MutationOperation,
    MutationPhase,
)
from ...entities import Entities
from ...exceptions import MutationConflict, ValidationError
from ...mutations import (
    execute_mutation,
    planner_for,
)
from ...mutations.base import MutationPlanBuilder
from ...mutations.delete import collect_delete_plan
from ...mutations.executor import WRITE_EFFECTS
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from .ordering import page_task_roots


_MIN_DATETIME = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class TaskCombineResult:
    main: Task
    removed: tuple[Task, ...]
    histories: tuple


def _compatible(source, candidate, page):
    if not isinstance(source, Entities.TASK) or not isinstance(
        candidate, Entities.TASK
    ):
        return False
    if not isinstance(page, Entities.PAGE):
        return False
    if source.key == candidate.key:
        return False

    source_page_key = source.properties.page.key
    if not source_page_key or source_page_key != page.key:
        return False

    candidate_page_key = candidate.properties.page.key
    if not candidate_page_key or candidate_page_key != page.key:
        return False

    return source.properties.model.key == candidate.properties.model.key


def select_main_task(tasks: Iterable[Task]) -> Task:
    """Choose the task whose current state remains after a combination."""
    tasks = tuple(task for task in tasks if isinstance(task, Entities.TASK))
    if not tasks:
        raise ValidationError("No tasks were selected for combination")

    completed = tuple(task for task in tasks if task.completed_on is not None)
    candidates = completed or tasks
    if completed:
        return max(
            candidates,
            key=lambda task: (
                task.completed_on or _MIN_DATETIME,
                task.modified or _MIN_DATETIME,
                task.urlsafe_key,
            ),
        )

    return max(
        candidates,
        key=lambda task: (
            task.modified or _MIN_DATETIME,
            task.urlsafe_key,
        ),
    )


def compatible_tasks(task: Task, page: Page, user: User) -> tuple[Task, ...]:
    """Return delete-permitted peers owned by the page displaying ``task``."""
    if not isinstance(task, Entities.TASK) or not isinstance(page, Entities.PAGE):
        return ()

    ordered_roots = page_task_roots(page)
    if not any(root.key == task.key for root in ordered_roots):
        return ()

    loaded = {
        candidate.key: candidate
        for candidate in Entities.fetch(*ordered_roots, request=Fetch.nested(because=FetchReason.TASK_COMBINE_REQUIREMENTS))
        if isinstance(candidate, Entities.TASK)
    }
    return tuple(
        candidate
        for root in ordered_roots
        if (candidate := loaded.get(root.key))
        and _compatible(task, candidate, page)
        and candidate.allowed(Action.DELETE, user=user)
    )


def _history_key(main, source):
    source_key = source.urlsafe_key.encode("utf-8")
    digest = hashlib.sha256(source_key).hexdigest()
    identifier = f"combined-{source.entity_kind}-{digest}"
    return database_utility.create_named_key("task_history", identifier, parent=main)


def _source_histories(tasks):
    keys = [
        history_key
        for task in tasks
        for history_key in database_get.task_history(task)
    ]
    if not keys:
        return ()
    return tuple(
        history
        for history in Entities.fetch(
            *keys,
            request=Fetch.nested(because=FetchReason.TASK_COMBINE_REQUIREMENTS),
        )
        if isinstance(history, Entities.TASK_HISTORY)
    )


def _cleanup_migrated(histories: Iterable[TaskHistory]) -> None:
    for history in histories:
        database_assets.cleanup_rejected_attempt(history)


def combine_tasks(task: Task, selected_keys: Iterable[str] | None, page: Page, user: User) -> TaskCombineResult:
    """Combine ``task`` with selected compatible peers and return the outcome."""
    selected_keys = tuple(selected_keys or ())
    if not selected_keys:
        raise ValidationError("Select at least one compatible task")
    if any(not isinstance(key, str) or not key for key in selected_keys):
        raise ValidationError("One or more selected tasks can no longer be combined")
    if (
        len(set(selected_keys)) != len(selected_keys)
        or task.urlsafe_key in selected_keys
    ):
        raise ValidationError("One or more selected tasks can no longer be combined")

    loaded = Entities.fetch(
        task.urlsafe_key,
        *selected_keys,
        request=Fetch.nested(because=FetchReason.TASK_COMBINE_REQUIREMENTS),
    )
    loaded_by_key = {
        candidate.urlsafe_key: candidate
        for candidate in loaded
        if isinstance(candidate, Entities.TASK)
    }
    current = loaded_by_key.get(task.urlsafe_key)
    if not current or any(key not in loaded_by_key for key in selected_keys):
        raise ValidationError("One or more selected tasks can no longer be combined")

    if not isinstance(page, Entities.PAGE) or not any(
        root.key == current.key for root in page_task_roots(page)
    ):
        raise ValidationError("One or more selected tasks can no longer be combined")

    selected = tuple(loaded_by_key[key] for key in selected_keys)
    combined = (current, *selected)
    if not current.allowed(Action.DELETE, user=user) or any(
        not _compatible(current, candidate, page)
        or not candidate.allowed(Action.DELETE, user=user)
        for candidate in selected
    ):
        raise ValidationError("One or more selected tasks can no longer be combined")

    main = select_main_task(combined)
    removed = tuple(candidate for candidate in combined if candidate.key != main.key)
    old_histories = _source_histories(removed)
    owned_files: tuple[File, ...] = tuple(
        file
        for file in Entities.fetch(
            *[row for source in removed for row in database_get.task_files(source.key)],
            request=Fetch.nested(because=FetchReason.TASK_COMBINE_REQUIREMENTS),
        )
        if isinstance(file, Entities.FILE)
    )
    # Capture exact pre-mutation state before mutating main.history or file.task.
    guards: list[tuple[Key, database_utility.ExactEntityState]] = [
        (entity_key, database_utility.ExactEntityState(deepcopy(dict(entity.db))))
        for entity in (main, *removed, *old_histories, *owned_files)
        if (entity_key := entity.key) is not None
    ]

    migrated: list[TaskHistory] = []
    for source in (*removed, *old_histories):
        migrated.append(
            main.create_history_entry(
                history_key=_history_key(main, source),
                source=source,
            )
        )

    for file in owned_files:
        # These snapshots refer to the surviving Task, without making old
        # attachments current again.
        file.task = main

    builder = MutationPlanBuilder(
        MutationOperation.SAVE,
        (main, *owned_files),
        registry=Entities,
        planner_for=planner_for,
    )
    builder.plan_standard(main, reason="task-combine-main")
    for file in owned_files:
        builder.plan_standard(file, reason="task-combine-file")
    reparented_file_keys = [
        file_key for file in owned_files if (file_key := file.key) is not None
    ]
    collect_delete_plan(
        builder,
        *removed,
        *old_histories,
        registry=Entities,
        skip_file_keys=reparented_file_keys,
    )
    plan = builder.build()

    authorized_delete_keys = {
        entity_key
        for entity in (*removed, *old_histories)
        if (entity_key := entity.key) is not None
    }
    if any(
        effect.effect is MutationEffectType.DELETE
        and (effect.entity is None or effect.entity.key not in authorized_delete_keys)
        for effect in plan.effects
    ):
        _cleanup_migrated(migrated)
        raise MutationConflict(
            "One or more selected tasks changed while combining; reload and retry."
        )

    planned_writes = [
        (effect.entity, effect.property_mask)
        for effect in plan.effects
        if effect.phase is MutationPhase.DURABLE
        and effect.effect in WRITE_EFFECTS
        and effect.entity is not None
    ]
    planned_deletes = [
        effect.entity
        for effect in plan.effects
        if effect.phase is MutationPhase.DURABLE
        and effect.effect is MutationEffectType.DELETE
        and effect.entity is not None
    ]
    units = database_utility.plan_guarded_mutation_units(
        planned_writes, guards, deletes=planned_deletes
    )
    if len(units) > 1:
        _cleanup_migrated(migrated)
        raise MutationConflict(
            "Combining these tasks exceeds the single-transaction limit. Select fewer tasks and try again."
        )

    execute_mutation(plan, guards=guards)
    return TaskCombineResult(main, removed, tuple(migrated))
