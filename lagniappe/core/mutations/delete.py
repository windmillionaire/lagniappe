"""Kind-routed delete cascades and property-masked survivor repairs."""
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import messaging as database_messaging
from lagniappe.core.tools.database.utility import ExactEntityState

from ..definitions import (
    Fetch,
    FetchReason,
    MutationEffectType,
    MutationOperation,
    Restriction,
)
from .base import MutationPlanBuilder
from .registry import planner_for

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from ..definitions import MutationPlan
    from ..entities import EntityRegistry, Identifier
    from ..entities.entity import Entity
    from ..entities.types import (
        Category,
        File,
        Form,
        MessageConversation,
        ModelTask,
        Note,
        Page,
        Project,
        Task,
        TaskHistory,
        User,
        UserGroup,
    )
    from ..mixins.related import RelatedEntityListMixin
    from ..properties.page_related import PageModelCategory, PageUser


@dataclass
class Survivor:
    entity: Entity
    properties: set[str] = field(default_factory=set)
    property_updates: set[str] = field(default_factory=lambda: {"modified"})
    reasons: set[str] = field(default_factory=set)
    refresh_cache: bool = True


class DeleteCollector:
    def __init__(
        self,
        registry: EntityRegistry,
        *,
        preserve_user_pages: bool = False,
        skip_file_keys: Iterable[Key] = (),
    ) -> None:
        self.entities = registry
        self.preserve_user_pages = preserve_user_pages
        self.skip_file_keys: frozenset[Key] = frozenset(skip_file_keys)
        self.to_delete: list[Entity] = []
        self.survivors: list[Survivor] = []
        self.search_deletes: list[tuple[str, Entity]] = []
        self._message_conversations: dict[Key | None, MessageConversation] = {}
        self._message_users: set[Key | None] = set()

    def delete(self, entity: Entity | None) -> None:
        if entity:
            self.to_delete.append(entity)

    def repair(
        self,
        entity: Entity | None,
        *properties: str,
        property_updates: Iterable[str] = ("modified",),
        refresh_cache: bool = True,
        reason: str,
    ) -> None:
        if entity:
            self.survivors.append(
                Survivor(
                    entity,
                    set(properties),
                    set(property_updates),
                    {reason},
                    refresh_cache,
                )
            )

    def preserve_user_page(self, user: User, page: Page) -> None:
        users_model = (
            page.model if isinstance(page.model, self.entities.USERS) else None
        )

        page.user = None
        if users_model:
            page.properties.categories.remove(users_model)

        self.delete(user)
        self.repair(
            page,
            "categories",
            "model",
            "requires",
            "user",
            property_updates=("requires", "modified"),
            reason="user-delete-page-preservation",
        )
        self.repair(users_model, reason="user-delete-page-preservation")
        self.search_deletes.append(("user", page))

    def _page_user(self, page: Page) -> User | None:
        user_relation = cast("PageUser | None", page.properties.get("user"))
        if not user_relation:
            return None
        user = user_relation.value if user_relation.is_set else None
        if user:
            return cast("User", user)
        user_key = user_relation.key
        return (
            cast("User | None", self.entities.fetch_one(user_key, request=Fetch.direct()))
            if user_key
            else None
        )

    def _page_categories(self, pages: Iterable[Page]) -> list[Category]:
        """Resolve non-users categories for deleted Pages without unloaded relation reads."""
        loaded: dict[Key, Category] = {}
        missing_keys: list[Key] = []
        seen_missing: set[Key] = set()

        def _collect(entity: Entity | None) -> None:
            if (
                entity
                and isinstance(entity, self.entities.CATEGORY)
                and getattr(entity, "kind", None) != "users"
                and entity.key is not None
            ):
                loaded[entity.key] = entity

        def _queue_key(key: Key | None) -> None:
            if key is not None and key not in loaded and key not in seen_missing:
                seen_missing.add(key)
                missing_keys.append(key)

        for page in pages:
            model_relation = cast(
                "PageModelCategory | None", page.properties.get("model")
            )
            if model_relation:
                if model_relation.is_set:
                    _collect(model_relation.value)
                else:
                    _queue_key(model_relation.key)

            categories_relation = cast(
                "RelatedEntityListMixin[Category] | None",
                page.properties.get("categories"),
            )
            if categories_relation:
                if categories_relation.is_set:
                    for category in categories_relation._read_related_list():
                        _collect(category)
                else:
                    for key in categories_relation.keys:
                        _queue_key(key)

        if missing_keys:
            for entity in self.entities.fetch(*missing_keys, request=Fetch.direct()):
                _collect(entity)

        return list(loaded.values())

    def page(self, page: Page, *, force: bool = False) -> None:
        if force or not page.categories:
            self.page_notes(page)
            self.document_mentions(page)
            page_user = self._page_user(page)
            self.user_messages(page_user)
            self.delete(page_user)
            self.delete(page)
            for category in self._page_categories((page,)):
                self.repair(category, reason="page-delete-category-invalidation")
            self.page_tasks(page)
            self.page_task_references(page)
            self.page_page_references(page)
            self.page_linked_targets(page)
            self.page_files(page)
        else:
            self.repair(
                page,
                "categories",
                "model",
                "requires",
                property_updates=("requires", "modified"),
                reason="category-delete-page-unlink",
            )

    def pages(self, pages: Iterable[Page], *, force: bool = False) -> None:
        """Collect deletes and survivor repairs for multiple Pages in batched queries."""
        deleting: list[Page] = []
        for page in pages:
            if force or not page.categories:
                deleting.append(page)
            else:
                self.repair(
                    page,
                    "categories",
                    "model",
                    "requires",
                    property_updates=("requires", "modified"),
                    reason="category-delete-page-unlink",
                )
        if not deleting:
            return
        if len(deleting) == 1:
            self.page(deleting[0], force=True)
            return

        page_keys = [page.key for page in deleting if page.key is not None]
        deleting_key_set = set(page_keys)
        deleting_by_key = {page.key: page for page in deleting if page.key is not None}

        if page_keys:
            note_rows = database_get.pages_notes(page_keys)
            if note_rows:
                for note in self.entities.fetch(*note_rows, request=Fetch.direct()):
                    if isinstance(note, self.entities.NOTE):
                        self.note(note)
            for marker_key in database_get.documents_mention_markers(page_keys):
                self.delete(self.entities.MENTION_MARKER(marker_key))

        loaded_users: dict[Key | None, User] = {}
        missing_user_keys: list[Key] = []
        for page in deleting:
            user_relation = cast("PageUser | None", page.properties.get("user"))
            if not user_relation:
                continue
            if user_relation.is_set and user_relation.value is not None:
                user = user_relation.value
                loaded_users[user.key] = user
            elif user_relation.key is not None and user_relation.key not in loaded_users:
                missing_user_keys.append(user_relation.key)
        if missing_user_keys:
            for entity in self.entities.fetch(*missing_user_keys, request=Fetch.direct()):
                if isinstance(entity, self.entities.USER):
                    loaded_users[entity.key] = entity
        if loaded_users:
            self.users_messages(loaded_users.values())
            for user in loaded_users.values():
                self.delete(user)

        for page in deleting:
            self.delete(page)
        for category in self._page_categories(deleting):
            self.repair(category, reason="page-delete-category-invalidation")

        if page_keys:
            task_rows = database_get.pages_tasks(page_keys)
            history_rows = (
                database_get.tasks_history(
                    row.key for row in task_rows if row.key is not None
                )
                if task_rows
                else []
            )
            all_task_rows = [*task_rows, *history_rows]
            live_tasks: list[Task] = []
            if all_task_rows:
                for task in self.entities.fetch(*all_task_rows, request=Fetch.direct()):
                    if not isinstance(
                        task, (self.entities.TASK, self.entities.TASK_HISTORY)
                    ):
                        continue
                    self.delete(task)
                    self.task_owners(task)
                    if isinstance(task, self.entities.TASK):
                        live_tasks.append(task)
            if len(live_tasks) == 1:
                self.task_files(live_tasks[0])
            elif live_tasks:
                self.tasks_files(live_tasks)

            ref_task_rows, ref_page_rows = database_get.pages_references(page_keys)
            if ref_task_rows:
                for task in self.entities.fetch(*ref_task_rows, request=Fetch.direct()):
                    if not isinstance(task, self.entities.TASK):
                        continue
                    repaired: list[str] = []
                    linked_pages = task.db.get("linked_pages")
                    if isinstance(linked_pages, list) and any(
                        key in deleting_key_set for key in linked_pages
                    ):
                        for key in list(linked_pages):
                            if key in deleting_by_key:
                                task.properties.linked_pages.remove(deleting_by_key[key])
                        current_linked = task.db.get("linked_pages")
                        if isinstance(current_linked, list):
                            remaining = [
                                key
                                for key in current_linked
                                if key not in deleting_key_set
                            ]
                            if remaining:
                                task.db["linked_pages"] = remaining
                            else:
                                task.db.pop("linked_pages", None)
                        repaired.append("linked_pages")
                    if task.properties.assigned_to.key in deleting_key_set:
                        task.assigned_to = None
                        repaired.append("assigned_to")
                    if repaired:
                        self.repair(task, *repaired, reason="page-delete-task-unlink")
            if ref_page_rows:
                for referencing in self.entities.fetch(
                    *ref_page_rows, request=Fetch.direct()
                ):
                    if not isinstance(referencing, self.entities.PAGE):
                        continue
                    linked_pages = referencing.db.get("linked_pages")
                    if isinstance(linked_pages, list) and any(
                        key in deleting_key_set for key in linked_pages
                    ):
                        for key in list(linked_pages):
                            if key in deleting_by_key:
                                referencing.properties.linked_pages.remove(
                                    deleting_by_key[key]
                                )
                        current_linked = referencing.db.get("linked_pages")
                        if isinstance(current_linked, list):
                            remaining = [
                                key
                                for key in current_linked
                                if key not in deleting_key_set
                            ]
                            if remaining:
                                referencing.db["linked_pages"] = remaining
                            else:
                                referencing.db.pop("linked_pages", None)
                        self.repair(
                            referencing,
                            "linked_pages",
                            reason="page-delete-page-unlink",
                        )

        linked_target_keys: list[Key] = []
        seen_target_keys: set[Key] = set()
        for page in deleting:
            raw_linked = page.db.get("linked_pages")
            if not isinstance(raw_linked, list):
                continue
            for key in raw_linked:
                if (
                    key is not None
                    and key not in deleting_key_set
                    and key not in seen_target_keys
                ):
                    seen_target_keys.add(key)
                    linked_target_keys.append(key)
        if linked_target_keys:
            for target in self.entities.fetch(*linked_target_keys, request=Fetch.direct()):
                if isinstance(target, self.entities.PAGE):
                    self.repair(target, reason="page-delete-linked-page-invalidation")

        if page_keys:
            file_rows = database_get.pages_files(page_keys)
            if file_rows:
                self._delete_files(file_rows)

    def tasks(self, tasks: Iterable[Task]) -> None:
        """Collect deletes, history, and owned files for multiple root Tasks in batched queries."""
        task_list = list(tasks)
        if not task_list:
            return
        if len(task_list) == 1:
            self.collect(task_list[0])
            return
        for task in task_list:
            self.delete(task)
            self.task_owners(task)
        self.tasks_files(task_list)
        task_keys = [task.key for task in task_list if task.key is not None]
        if task_keys:
            history_rows = database_get.tasks_history(task_keys)
            if history_rows:
                for history in self.entities.fetch(*history_rows, request=Fetch.direct()):
                    self.delete(history)

    def _delete_files(self, rows: Iterable[Identifier]) -> None:
        remaining = [
            row
            for row in rows
            if not self.skip_file_keys
            or (
                row
                if not hasattr(row, "key")
                else getattr(row, "key", None)
            )
            not in self.skip_file_keys
        ]
        if not remaining:
            return
        files = [
            entity
            for entity in self.entities.fetch(*remaining, request=Fetch.direct())
            if isinstance(entity, self.entities.FILE)
            and (not self.skip_file_keys or entity.key not in self.skip_file_keys)
        ]
        for file in files:
            self.delete(file)
        if files:
            self.files_tasks(files)

    def page_files(self, page: Page) -> None:
        self._delete_files(database_get.page_files(page.key))

    def page_tasks(self, page: Page) -> None:
        rows = database_get.page_tasks_with_history(page)
        live_tasks: list[Task] = []
        for task in self.entities.fetch(*rows, request=Fetch.direct()):
            if not isinstance(task, (self.entities.TASK, self.entities.TASK_HISTORY)):
                continue
            self.delete(task)
            self.task_owners(task)
            if isinstance(task, self.entities.TASK):
                live_tasks.append(task)
        if len(live_tasks) == 1:
            self.task_files(live_tasks[0])
        elif live_tasks:
            self.tasks_files(live_tasks)

    def task_files(self, task: Task | TaskHistory) -> None:
        if task.entity_kind == "task_history":
            return
        self._delete_files(database_get.task_files(task.key))

    def tasks_files(self, tasks: Iterable[Task]) -> None:
        task_keys = [task.key for task in tasks if task.key is not None]
        if not task_keys:
            return
        self._delete_files(database_get.tasks_files(task_keys))

    def file_tasks(self, file: File) -> None:
        self.files_tasks((file,))

    def files_tasks(self, files: Iterable[File]) -> None:
        file_list = [file for file in files if file.key is not None]
        if not file_list:
            return
        rows = (
            database_get.file_references(file_list[0].key)
            if len(file_list) == 1
            else database_get.files_references([file.key for file in file_list])
        )
        if not rows:
            return
        tasks = [
            entity
            for entity in self.entities.fetch(
                *rows,
                request=Fetch.nested(because=FetchReason.TASK_SAVE_REQUIREMENTS),
            )
            if isinstance(entity, (self.entities.TASK, self.entities.TASK_HISTORY))
        ]
        for task in tasks:
            removed = [file for file in file_list if task.properties.files.remove(file)]
            if not removed:
                continue

            is_history = isinstance(task, self.entities.TASK_HISTORY)
            self.repair(
                task,
                "files",
                property_updates=() if is_history else ("modified",),
                reason="file-delete-task-unlink",
            )
            owners = (
                [task.task, task.page, *task.linked_pages]
                if isinstance(task, self.entities.TASK_HISTORY)
                else cast("Task", task).task_list_owners
            )
            for owner in owners:
                self.repair(owner, reason="file-delete-task-list-owner")

    def task_owners(self, task: Task | TaskHistory) -> None:
        owners = getattr(task, "task_list_owners", None)
        if owners is None:
            owners = []
            for name in ("page", "project", "assigned_to"):
                if task.properties.get(name):
                    owner = getattr(task, name, None)
                    if owner:
                        owners.append(owner)
            if task.properties.get("linked_pages"):
                owners.extend(page for page in task.linked_pages if page)
        for owner in owners:
            self.repair(owner, reason="task-delete-list-owner")

    def note(self, note: Note) -> None:
        self.delete(note)
        owners = {
            owner.key: owner
            for owner in cast("tuple[Entity | None, Entity | None]", (note.parent, note.user))
            if owner
        }
        for owner in owners.values():
            self.repair(owner, refresh_cache=False, reason="note-delete-list-owner")

    def page_notes(self, page: Page) -> None:
        notes = self.entities.fetch(
            *database_get.page_notes(page),
            request=Fetch.direct(),
        )
        for note in notes:
            if isinstance(note, self.entities.NOTE):
                self.note(note)

    def user_notes(self, user: User) -> None:
        notes = self.entities.fetch(
            *database_get.notes_by_user(user),
            request=Fetch.direct(),
        )
        for note in notes:
            if isinstance(note, self.entities.NOTE):
                self.note(note)

    def user_messages(self, user: User | None) -> None:
        if not user or user.key in self._message_users:
            return
        self._message_users.add(user.key)
        conversations = self.entities.fetch(
            *database_messaging.message_conversation_keys(user),
            request=Fetch.direct(),
        )
        for conversation in conversations:
            if isinstance(conversation, self.entities.MESSAGE_CONVERSATION):
                self._message_conversations[conversation.key] = conversation

    def users_messages(self, users: Iterable[User]) -> None:
        unseen = [
            user
            for user in users
            if user and user.key is not None and user.key not in self._message_users
        ]
        if not unseen:
            return
        if len(unseen) == 1:
            self.user_messages(unseen[0])
            return
        for user in unseen:
            self._message_users.add(user.key)
        conversation_keys = database_messaging.users_message_conversation_keys(unseen)
        if not conversation_keys:
            return
        for conversation in self.entities.fetch(
            *conversation_keys, request=Fetch.direct()
        ):
            if isinstance(conversation, self.entities.MESSAGE_CONVERSATION):
                self._message_conversations[conversation.key] = conversation

    def finalize_message_conversations(self) -> None:
        if not self._message_conversations:
            return
        deleting_users = {
            entity.key
            for entity in self.to_delete
            if isinstance(entity, self.entities.USER)
        }
        all_participants: set[Key] = set()
        for conversation in self._message_conversations.values():
            all_participants.update(
                cast("Iterable[Key]", conversation.db.get("participants") or ())
            )
        existing_all = (
            {
                entity.key
                for entity in self.entities.fetch(
                    *all_participants,
                    request=Fetch.root(),
                )
                if isinstance(entity, self.entities.USER)
            }
            if all_participants
            else set()
        )
        for conversation in self._message_conversations.values():
            participants = set(cast("Iterable[Key]", conversation.db.get("participants") or ()))
            existing_users = participants & existing_all
            survivors = existing_users - deleting_users
            if survivors:
                conversation.db["visible_to"] = [
                    key
                    for key in cast("Iterable[Key]", conversation.db.get("visible_to") or ())
                    if key in survivors
                ]
                self.repair(
                    conversation,
                    "visible_to",
                    refresh_cache=False,
                    reason="user-delete-message-history-preservation",
                )
                continue

            self.delete(conversation)
            for message_key in database_messaging.message_keys(conversation):
                self.delete(self.entities.MESSAGE(message_key))

    def project_models(self, project: Project) -> None:
        models = list(project.model_tasks)
        for model in models:
            self.delete(model)
        for form in self.model_forms(*models):
            self.delete(form)

    def model_forms(self, *models: ModelTask) -> list[Form]:
        forms = {model.form.key: model.form for model in models if model.form}
        if not forms:
            return []
        model_keys = {model.key for model in models}
        form_users = list(database_get.form_users(*forms.values()))
        used_by = {
            form_key: [
                model.key
                for model in form_users
                if model.get("form") == form_key
                or form_key in (model.get("forms") or ())
            ]
            for form_key in forms
        }
        return [
            form
            for form_key, form in forms.items()
            if used_by[form_key] and set(used_by[form_key]) <= model_keys
        ]

    def filters(self, entity: Entity) -> None:
        for filter_key in database_get.filters(entity):
            self.delete(self.entities.FILTER(filter_key))

    def document_mentions(self, document: Entity) -> None:
        if document.key is None:
            return
        for marker_key in database_get.mention_markers(document):
            self.delete(self.entities.MENTION_MARKER(marker_key))

    def page_task_references(self, page: Page) -> None:
        if page.key is None:
            return
        rows = database_get.tasks_referencing_page(page)
        if not rows:
            return
        for task in self.entities.fetch(*rows, request=Fetch.direct()):
            if not isinstance(task, self.entities.TASK):
                continue
            repaired: list[str] = []
            linked_pages = task.db.get("linked_pages")
            if isinstance(linked_pages, list) and page.key in linked_pages:
                if not task.properties.linked_pages.remove(page):
                    remaining = [key for key in linked_pages if key != page.key]
                    if remaining:
                        task.db["linked_pages"] = remaining
                    else:
                        task.db.pop("linked_pages", None)
                repaired.append("linked_pages")
            if task.properties.assigned_to.key == page.key:
                task.assigned_to = None
                repaired.append("assigned_to")
            if repaired:
                self.repair(task, *repaired, reason="page-delete-task-unlink")

    def page_page_references(self, page: Page) -> None:
        if page.key is None:
            return
        rows = database_get.referencing_pages(page, active_only=False)
        if not rows:
            return
        for referencing in self.entities.fetch(*rows, request=Fetch.direct()):
            if not isinstance(referencing, self.entities.PAGE):
                continue
            linked_pages = referencing.db.get("linked_pages")
            if isinstance(linked_pages, list) and page.key in linked_pages:
                if not referencing.properties.linked_pages.remove(page):
                    remaining = [key for key in linked_pages if key != page.key]
                    if remaining:
                        referencing.db["linked_pages"] = remaining
                    else:
                        referencing.db.pop("linked_pages", None)
                self.repair(referencing, "linked_pages", reason="page-delete-page-unlink")

    def page_linked_targets(self, page: Page) -> None:
        raw_linked = page.db.get("linked_pages")
        if not isinstance(raw_linked, list):
            return
        linked_keys = [
            key
            for key in raw_linked
            if key is not None and key != page.key
        ]
        if not linked_keys:
            return
        for target in self.entities.fetch(*linked_keys, request=Fetch.direct()):
            if isinstance(target, self.entities.PAGE):
                self.repair(target, reason="page-delete-linked-page-invalidation")

    def project_tasks(self, project: Project) -> None:
        if project.key is None:
            return
        rows = database_get.tasks_by_project(project)
        if not rows:
            return
        model_keys = {model.key for model in project.model_tasks if model.key is not None}
        for task in self.entities.fetch(*rows, request=Fetch.direct()):
            if not isinstance(task, self.entities.TASK):
                continue
            repaired: list[str] = []
            if task.properties.project.key == project.key:
                task.project = None
                repaired.append("project")
            if task.properties.model.key in model_keys:
                task.model = None
                repaired.append("model")
            if repaired:
                self.repair(task, *repaired, reason="project-delete-task-unlink")

    def model_task_references(self, model: ModelTask) -> None:
        if model.key is None:
            return
        rows = database_get.tasks_by_model(model)
        if not rows:
            return
        for task in self.entities.fetch(*rows, request=Fetch.direct()):
            if not isinstance(task, self.entities.TASK):
                continue
            if task.properties.model.key == model.key:
                task.model = None
                self.repair(task, "model", reason="model-delete-task-unlink")

    def category_pages(self, category: Category) -> None:
        if category.key is None:
            return
        pages_in_category = database_get.pages(
            category.key,
            limit=None,
            hashes=Restriction.UNRESTRICTED,
        ).results
        entities = [*pages_in_category, category]
        pages = [
            page
            for page in self.entities.fetch(*entities, request=Fetch.direct())
            if isinstance(page, self.entities.PAGE)
        ]
        if not pages:
            return
        deleting: list[Page] = []
        surviving: list[Page] = []
        for page in pages:
            if any(owner.key != category.key for owner in page.categories):
                page.properties.categories.remove(category)
                surviving.append(page)
            else:
                deleting.append(page)
        for page in surviving:
            self.page(page)
        if deleting:
            self.pages(deleting, force=True)

    def collect(self, entity: Entity) -> None:
        delete_planner_for(entity).collect(entity, self)


class StandardDeleteMutation[Target: Entity = Entity]:
    def collect(self, entity: Target, collector: DeleteCollector) -> None:
        collector.delete(entity)


class PageDeleteMutation(StandardDeleteMutation["Page"]):
    def collect(self, entity: Page, collector: DeleteCollector) -> None:
        collector.page(entity, force=True)


class UserDeleteMutation(StandardDeleteMutation["User"]):
    def collect(self, entity: User, collector: DeleteCollector) -> None:
        collector.user_notes(entity)
        collector.user_messages(entity)
        if entity.properties.page.exists:
            if collector.preserve_user_pages:
                collector.preserve_user_page(entity, entity.page)
            else:
                collector.page(entity.page, force=True)
        else:
            collector.delete(entity)


class TaskDeleteMutation(StandardDeleteMutation["Task | TaskHistory"]):
    def collect(self, entity: Task | TaskHistory, collector: DeleteCollector) -> None:
        collector.delete(entity)
        collector.task_owners(entity)
        collector.task_files(entity)
        if entity.entity_kind == "task":
            for history in collector.entities.fetch(*database_get.task_history(entity), request=Fetch.direct()):
                collector.delete(history)


class FileDeleteMutation(StandardDeleteMutation["File"]):
    def collect(self, entity: File, collector: DeleteCollector) -> None:
        collector.delete(entity)
        collector.file_tasks(entity)
        if entity.owner:
            collector.repair(entity.owner, reason="file-delete-owner")


class NoteDeleteMutation(StandardDeleteMutation["Note"]):
    def collect(self, entity: Note, collector: DeleteCollector) -> None:
        collector.note(entity)


class ProjectDeleteMutation(StandardDeleteMutation["Project"]):
    def collect(self, entity: Project, collector: DeleteCollector) -> None:
        collector.delete(entity)
        collector.document_mentions(entity)
        collector.filters(entity)
        collector.project_models(entity)
        collector.project_tasks(entity)


class ModelDeleteMutation(StandardDeleteMutation["ModelTask"]):
    def collect(self, entity: ModelTask, collector: DeleteCollector) -> None:
        collector.delete(entity)
        collector.model_task_references(entity)
        for form in collector.model_forms(entity):
            collector.delete(form)


class FormDeleteMutation(StandardDeleteMutation["Form"]):
    def collect(self, entity: Form, collector: DeleteCollector) -> None:
        collector.delete(entity)
        for owner in entity.used_by:
            collector.repair(owner, reason="form-delete-user-invalidation")


class CategoryDeleteMutation(StandardDeleteMutation["Category"]):
    def collect(self, entity: Category, collector: DeleteCollector) -> None:
        collector.delete(entity)
        collector.filters(entity)
        collector.category_pages(entity)


class GroupDeleteMutation(StandardDeleteMutation["UserGroup"]):
    def collect(self, entity: UserGroup, collector: DeleteCollector) -> None:
        collector.delete(entity)
        if entity.key is None:
            return
        from lagniappe.core.tools import groups as group_tools

        users, repaired_restricted, scrubbed_groups = group_tools.group_delete_repairs(
            entity
        )
        for user in users:
            collector.repair(
                user,
                "groups",
                "permissions",
                "requires",
                "invalidate_cache",
                "cache_invalidation_revision",
                property_updates=("requires", "modified"),
                reason="group-delete-user-unlink",
            )
        for target in repaired_restricted:
            if getattr(target, "_permission_sources_changed", False):
                target._reconcile_restrictions = True
            props = (
                ("groups", "restricted_to", "requires")
                if target.entity_kind == "page"
                else ("groups", "restricted_to")
            )
            updates = (
                ("requires", "modified")
                if target.entity_kind == "page"
                else ("modified",)
            )
            collector.repair(
                target,
                *props,
                property_updates=updates,
                reason="group-delete-restriction-repair",
            )
        for other_group in scrubbed_groups:
            collector.repair(
                other_group,
                "permissions",
                reason="group-delete-permission-scrub",
            )


STANDARD_DELETE = StandardDeleteMutation()
DELETE_PLANNERS = {
    "user": UserDeleteMutation(),
    "project": ProjectDeleteMutation(),
    "model": ModelDeleteMutation(),
    "file": FileDeleteMutation(),
    "ingress": STANDARD_DELETE,
    "form": FormDeleteMutation(),
    "category": CategoryDeleteMutation(),
    "users": CategoryDeleteMutation(),
    "page": PageDeleteMutation(),
    "task": TaskDeleteMutation(),
    "group": GroupDeleteMutation(),
    "public_group": STANDARD_DELETE,
    "filter": STANDARD_DELETE,
    "task_history": TaskDeleteMutation(),
    "notification": STANDARD_DELETE,
    "note": NoteDeleteMutation(),
    "form_history": STANDARD_DELETE,
    "document_history": STANDARD_DELETE,
    "job": STANDARD_DELETE,
    "job_lock": STANDARD_DELETE,
    "report": STANDARD_DELETE,
    "automation": STANDARD_DELETE,
    "message_conversation": STANDARD_DELETE,
    "message": STANDARD_DELETE,
    "mention_marker": STANDARD_DELETE,
}


def delete_planner_for(entity: Entity) -> StandardDeleteMutation[Entity]:
    kind = getattr(entity, "entity_kind", None) or getattr(entity, "kind", None)
    try:
        return cast("StandardDeleteMutation[Entity]", DELETE_PLANNERS[cast(str, kind)])
    except KeyError as error:
        raise ValueError(f"No delete planner registered for kind: {kind}") from error


def _unique_entities(entities: Iterable[Entity]) -> list[Entity]:
    unique = {}
    for entity in entities:
        key = getattr(entity, "key", None)
        if key:
            unique[key] = entity
    return list(unique.values())


def _merge_survivors(survivors: Iterable[Survivor]) -> list[Survivor]:
    grouped = {}
    for survivor in survivors:
        key = getattr(survivor.entity, "key", None)
        if key:
            grouped.setdefault(key, []).append(survivor)

    merged = []
    relation_lists = {
        "categories",
        "files",
        "forms",
        "groups",
        "linked_pages",
        "pages",
        "tasks",
    }
    for copies in grouped.values():
        canonical = copies[0].entity
        properties = set().union(*(copy.properties for copy in copies))
        property_updates = set().union(*(copy.property_updates for copy in copies))
        reasons = set().union(*(copy.reasons for copy in copies))
        for property_name in relation_lists & properties:
            values = [
                list(getattr(copy.entity, "db", {}).get(property_name) or [])
                for copy in copies
                if property_name in getattr(copy.entity, "db", {})
                or any(
                    property_name in getattr(other.entity, "db", {})
                    for other in copies
                )
            ]
            if not values:
                continue
            kept = set(values[0])
            for value in values[1:]:
                kept.intersection_update(value)
            ordered = [value for value in values[0] if value in kept]
            if ordered:
                canonical.db[property_name] = ordered
            else:
                canonical.db.pop(property_name, None)

            relation = cast("RelatedEntityListMixin[Entity] | None", canonical.properties.get(property_name))
            if relation is not None and relation.is_set:
                attached: dict[object, Entity] = {}
                for copy in copies:
                    copy_relation = cast(
                        "RelatedEntityListMixin[Entity] | None",
                        copy.entity.properties.get(property_name),
                    )
                    if copy_relation is None or not copy_relation.is_set:
                        continue
                    for item_key, item in copy_relation._attached_entities_from_value().items():
                        if item_key in kept:
                            attached.setdefault(item_key, item)
                relation._sync_attached([attached[key] for key in ordered if key in attached])
        merged.append(Survivor(
            canonical, properties, property_updates, reasons,
            any(copy.refresh_cache for copy in copies),
        ))
    return merged


def collect_delete_plan(
    builder: MutationPlanBuilder,
    *entities: Entity,
    registry: EntityRegistry,
    preserve_user_pages: bool = False,
    skip_file_keys: Iterable[Key] = (),
) -> None:
    """Append delete cascades, survivor repairs, and post-commit cleanups."""
    collector = DeleteCollector(
        registry,
        preserve_user_pages=preserve_user_pages,
        skip_file_keys=skip_file_keys,
    )
    root_pages = [
        cast("Page", entity)
        for entity in entities
        if getattr(entity, "entity_kind", None) == "page"
    ]
    root_tasks = [
        cast("Task", entity)
        for entity in entities
        if getattr(entity, "entity_kind", None) == "task"
    ]
    batched_ids: set[int] = set()
    if len(root_pages) > 1:
        collector.pages(root_pages, force=True)
        batched_ids.update(id(entity) for entity in root_pages)
    if len(root_tasks) > 1:
        collector.tasks(root_tasks)
        batched_ids.update(id(entity) for entity in root_tasks)
    for entity in entities:
        if id(entity) not in batched_ids:
            collector.collect(entity)
    collector.finalize_message_conversations()

    deleted = _unique_entities(collector.to_delete)
    delete_keys = {entity.key for entity in deleted}
    survivors = [
        survivor
        for survivor in _merge_survivors(collector.survivors)
        if survivor.entity.key not in delete_keys
    ]

    for survivor in survivors:
        effect = (
            MutationEffectType.UPSERT
            if builder.has_write(survivor.entity)
            else MutationEffectType.UNLINK
        )
        builder.patch(
            survivor.entity,
            *sorted(survivor.properties),
            property_updates=tuple(sorted(survivor.property_updates)),
            reason="+".join(sorted(survivor.reasons)),
            effect=effect,
            refresh_cache=survivor.refresh_cache,
        )
        if not survivor.refresh_cache:
            builder.cache_invalidate(survivor.entity, reason="modified-owner")
    for kind, entity in collector.search_deletes:
        builder.delete_from_search(
            kind,
            entity,
            reason="user-delete-page-preservation",
        )
    for entity in deleted:
        kind = getattr(entity, "entity_kind", None)
        if kind == "form":
            # Preserve the last generation at the explicit delete boundary,
            # including Forms that never needed a submission transfer.
            from lagniappe.core.tools.forms.drafts import archive_form_generation

            source = registry.fetch_one(entity.key, request=Fetch.root())
            if source is not None:
                history = archive_form_generation(cast("Form", source))
                history._form_save_guard = (source.key, ExactEntityState(dict(source.db)))
                builder.plan_standard(history, reason="deleted-form-generation")
        builder.delete(entity, reason="delete-cascade")
        if kind == "page" and getattr(entity, "is_public", False):
            builder.invalidate_public_discovery(reason="public-page-delete")
        elif kind == "file" and getattr(entity, "is_public", False):
            builder.invalidate_public_discovery(reason="public-file-delete")
        elif kind == "category":
            builder.invalidate_public_discovery(reason="category-delete")
        if getattr(entity, "entity_kind", None) == "notification":
            entity._notification_count_delta = (
                -1 if entity.notification_type == "ordinary" else 0
            )
            if entity.notification_type == "ordinary":
                builder.notification_delete(
                    entity,
                    reason="notification-delete",
                )
        if getattr(entity, "entity_kind", None) == "job":
            builder.operation_delete(
                entity,
                reason="operation-delete",
            )
        for asset in getattr(entity, "assets", {}).values():
            builder.delete_blob(
                asset.get("path"),
                asset.get("visibility", "private"),
                reason="delete-asset",
            )


def plan_delete(
    *entities: Entity, registry: EntityRegistry, preserve_user_pages: bool = False
) -> MutationPlan:
    entities = tuple(entity for entity in entities if entity)
    builder = MutationPlanBuilder(
        MutationOperation.DELETE,
        entities,
        registry=registry,
        planner_for=planner_for,
    )
    collect_delete_plan(
        builder,
        *entities,
        registry=registry,
        preserve_user_pages=preserve_user_pages,
    )
    return builder.build()
