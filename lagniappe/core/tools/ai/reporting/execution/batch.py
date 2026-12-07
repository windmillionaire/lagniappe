"""Working entities and atomic commits for deterministic report execution."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from google.cloud.datastore import Key
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.tools.ai.reporting.execution.ledger import ReportLedger


from contextlib import ExitStack
from contextlib import nullcontext
from copy import copy, deepcopy
from dataclasses import replace as replace_intent
import json
from uuid import uuid4


from lagniappe.core import exceptions
from lagniappe.core.definitions import Fetch, MutationIntent, MutationIntentType
from lagniappe.core.mixins.related import RelatedEntityListMixin, RelatedEntityMixin
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import MutationConflict
from lagniappe.core.tools.cache import documents
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.document_crdt import document_state
from lagniappe.core.tools.document_updates import document_seed
from lagniappe.core.tools.deferred_jobs.errors import DeferredJobInfrastructureError

MAX_BATCH_ACTIONS = 50
MAX_BATCH_BYTES = 4 * 1024 * 1024


def _asset_cleanup_record(asset: object) -> dict[str, object] | None:
    if isinstance(asset, dict):
        path = asset.get("path")
        visibility = asset.get("visibility") or "private"
        generation = asset.get("generation")
    else:
        path = getattr(asset, "path", None)
        raw_visibility = getattr(asset, "visibility", "private")
        visibility = getattr(raw_visibility, "value", raw_visibility) or "private"
        generation = getattr(asset, "generation", None)
    if not isinstance(path, str) or not path:
        return None
    return {
        "path": path,
        "visibility": str(visibility),
        "generation": generation,
    }


def publish_pending_documents(
    report: models.AIReport, workspace: WorkingEntities | None = None
) -> None:
    """Finish committed collaborative publications without replaying actions."""
    pending = report.db.get("execution_documents") or []
    if not isinstance(pending, list) or not pending:
        return
    try:
        for reference in pending:
            page = workspace.resolve(reference) if workspace is not None else Entities.fetch_one(reference, request=Fetch.direct())
            if not isinstance(page, Entities.PAGE):
                continue
            sync_id = page.properties.document.sync_id
            with nullcontext() if workspace is not None else documents.document_write_lock(sync_id):
                documents.publish_document_checkpoint(sync_id, seed=document_seed(page))
        report.db["execution_documents"] = []
        report._form_additional_guards = [(report.key, {"execution_commit": report.db.get("execution_commit")})]
        Entities.save(report)
    except Exception as error:
        raise DeferredJobInfrastructureError("Changes were saved; document publication needs recovery.") from error
    finally:
        report._form_additional_guards = []


class WorkingEntities(dict["Key | str | None", "Entity"]):
    """Resolve saved references once and share staged outputs by key and alias."""

    def __init__(self) -> None:
        super().__init__()
        self.new_keys: set[Key | None] = set()
        self.references: dict[str | Key, Key | None] = {}

    def resolve(self, reference: str | Key) -> Entity | None:
        if reference in self:
            return self[reference]
        if reference in self.references:
            return self[self.references[reference]]
        from .actions.references import _fetch_report_entity

        entity = _fetch_report_entity(reference)
        if entity is not None:
            entity = self.remember(entity, replace=False)
            self.references[reference] = entity.key
        return entity

    def copy_input(self, entity: Entity) -> Entity:
        """Keep report inputs and their loaded relations outside staged edits."""
        pending, copied = [entity], []
        while pending:
            current = pending.pop()
            if current.key in self:
                continue
            candidate = copy(current)
            candidate._db = deepcopy(current.db)
            candidate._processes = deepcopy(current._processes)
            if hasattr(current, "_assets"):
                candidate._assets = deepcopy(current._assets)
            candidate._mutation_intents = list(current.mutation_intents)
            candidate._properties = candidate._relations = candidate._related_keys = None
            candidate._details = candidate._reference_details = candidate._to_cache = candidate._readonly = None
            for relation in current.relations:
                if relation.is_set:
                    copied_relation = candidate.properties[relation.id]
                    if not isinstance(copied_relation, (RelatedEntityListMixin, RelatedEntityMixin)):
                        raise TypeError("Registered report relation cannot attach entities.")
                    copied_relation.attach(relation.attached_entities)
            self[current.key] = self[current.urlsafe_key] = candidate
            copied.append(candidate)
            pending.extend(current.related_entities.values())
        for candidate in copied:
            for relation in candidate.relations:
                if relation.is_set:
                    relation.attach(self)
        return self[entity.key]

    def remember(self, entity: Entity, *, replace: bool = True) -> Entity:
        pending = [entity]
        seen = set()
        while pending:
            current = pending.pop()
            if current.key in seen:
                continue
            seen.add(current.key)
            previous = self.get(current.key)
            if previous is None or (current is entity and replace):
                for alias, value in list(self.items()):
                    if value.key == current.key:
                        self[alias] = current
                self[current.key] = self[current.urlsafe_key] = current
            pending.extend(current.related_entities.values())
        by_key = {key: value for value in self.values() if (key := value.key) is not None}
        for value in by_key.values():
            rebound = False
            for relation in value.relations:
                attached = relation.attached_entities
                if any(key in by_key and by_key[key] is not linked for key, linked in attached.items()):
                    relation.attach({**attached, **by_key})
                    rebound = True
            if rebound:
                # Derived relationships (for example Page categories including
                # its model) can cache another relation's attached instance.
                for relation in value.relations:
                    relation._invalidate_projections()
            value._mutation_intents = [
                replace_intent(intent, entity=replacement)
                if intent.entity is not None
                and (key := intent.entity.key) is not None
                and (replacement := by_key.get(key)) is not None
                and replacement is not intent.entity
                else intent
                for intent in value.mutation_intents
            ]
        return self[entity.key]


class ExecutionBatch:
    """Stage final entity states; publish documents only after their receipt commits."""

    def __init__(
        self,
        report: models.AIReport,
        result: ReportLedger,
        workspace: WorkingEntities,
        ensure_active: Callable[[], None],
    ) -> None:
        self.report, self.result, self.workspace = report, result, workspace
        self.ensure_active = ensure_active
        self.roots = {}
        self.documents = {}
        self.staged_assets: list[dict[str, object]] = []
        self.retired_assets: list[dict[str, object]] = []
        self.indices = []
        self.before = deepcopy(result)
        self.previous_commit = report.db.get("execution_commit")
        self.previous_documents = deepcopy(report.db.get("execution_documents") or [])

    def stage(
        self, index: int, entity: Entity | None, writes: Iterable[Entity]
    ) -> None:
        for item in writes:
            # Detached preparation can also patch a shared relationship owner.
            # Adopt its final state so the next action extends the same record.
            for intent in item.mutation_intents:
                if intent.intent is MutationIntentType.PATCH and intent.entity is not None:
                    self.workspace.remember(intent.entity)
            self.workspace.remember(item)
            self.roots[item.key] = True
        if entity is not None:
            self.workspace.remember(entity)
        self.indices.append(index)

    @property
    def full(self) -> bool:
        if len(self.indices) >= MAX_BATCH_ACTIONS:
            return True
        size = sum(len(json.dumps(dict(self.workspace[key].db), default=str).encode()) for key in self.roots)
        return size >= MAX_BATCH_BYTES

    def add_document(self, entity: models.Page) -> bool:
        if entity.key not in self.documents:
            self.documents[entity.key] = {
                "expected": deepcopy(entity.db.get("assets")),
                "seed": document_seed(entity),
                "sync_id": entity.properties.document.sync_id,
            }
            return True
        return False

    def add_staged_asset(self, asset: object) -> None:
        """Record an isolated GCS write that must be removed by exact generation on discard."""
        record = _asset_cleanup_record(asset)
        if record:
            self.staged_assets.append(record)

    def add_retired_asset(self, asset: object) -> None:
        """Record a replaced or removed GCS asset to delete only after Datastore commit."""
        record = _asset_cleanup_record(asset)
        if record:
            self.retired_assets.append(record)

    def _cleanup_staged_assets(self) -> None:
        staged = list(self.staged_assets)
        self.staged_assets.clear()
        self.retired_assets.clear()
        for record in staged:
            path = str(record["path"])
            visibility = str(record["visibility"])
            generation = record.get("generation")
            if generation is None:
                continue
            try:
                storage_assets.delete_file_generation(
                    path,
                    visibility,
                    cast("str | int", generation),
                )
            except Exception as error:
                exceptions.capture(
                    error,
                    context={
                        "ai_report_runner": {
                            "phase": "discard_staged_asset",
                            "report_key": getattr(self.report, "urlsafe_key", None),
                            "path": path,
                            "visibility": visibility,
                            "generation": generation,
                        }
                    },
                )

    def _cleanup_retired_assets(self) -> None:
        staged_paths = {
            (str(record["visibility"]), str(record["path"]))
            for record in self.staged_assets
        }
        retired = list(self.retired_assets)
        self.staged_assets.clear()
        self.retired_assets.clear()
        for record in retired:
            path = str(record["path"])
            visibility = str(record["visibility"])
            generation = record.get("generation")
            if (visibility, path) in staged_paths:
                continue
            try:
                if generation is not None:
                    storage_assets.delete_file_generation(
                        path,
                        visibility,
                        cast("str | int", generation),
                    )
                else:
                    storage_assets.delete_file(path, visibility)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={
                        "ai_report_runner": {
                            "phase": "cleanup_retired_asset",
                            "report_key": getattr(self.report, "urlsafe_key", None),
                            "path": path,
                            "visibility": visibility,
                            "generation": generation,
                        }
                    },
                )

    def discard(self) -> None:
        """Discard uncommitted results; no staged workspace writes were published."""
        self.report.db["execution_documents"] = self.previous_documents
        for index in self.indices:
            self.result["actions"][index] = deepcopy(self.before["actions"][index])
        self._cleanup_staged_assets()

    def commit(self) -> None:
        self.ensure_active()
        report = self.report
        token = uuid4().hex
        previous_intents = list(report.mutation_intents)
        if report.key is None:
            raise MutationConflict("Cannot commit an unsaved report.")
        guards: list[tuple[Key, dict[str, object] | None]] = [(report.key, {"execution_commit": self.previous_commit})]
        with ExitStack() as locks:
            document_intents = []
            for key, document in sorted(self.documents.items(), key=lambda item: item[1]["sync_id"]):
                locks.enter_context(documents.document_write_lock(document["sync_id"]))
                current = documents.current_document_state(document["sync_id"], seed=document["seed"], reconcile=False)
                if current.get("updates") or document_state(current.get("ydoc")) != document_state(document["seed"].get("ydoc")):
                    raise MutationConflict("Document changed during execution; retry the plan.")
                page = self.workspace[key]
                if not isinstance(page, Entities.PAGE):
                    raise MutationConflict("The document no longer belongs to a Page.")
                guards.append((key, None if key in self.workspace.new_keys else {"assets": document["expected"]}))
                if key not in self.roots:
                    document_intents.extend((
                        MutationIntent.patch(page, "assets", "document_history", reason="report-document"),
                        *page.mutation_intents,
                        *(MutationIntent.touch(owner, reason="report-document-owner") for owner in page.page_list_owners),
                    ))
            self.ensure_active()
            try:
                if document_intents:
                    report.add_mutation_intents(*document_intents)
                report.db["execution_commit"] = token
                report.db["execution_documents"] = [self.workspace[key].urlsafe_key for key in self.documents]
                report._form_additional_guards = guards
                # TypedDict ledgers retain the same mutable mapping throughout a batch.
                report.result = cast("dict[str, object]", self.result)
                Entities.save(*(self.workspace[key] for key in self.roots), report)
            except Exception as error:
                # A timeout or a post-commit cache error is not evidence that the
                # write failed. Read just the batch receipt, never replay writes.
                try:
                    saved = Entities.fetch_one(report.key, request=Fetch.root())
                except Exception:
                    # Leave the durable ledger alone until recovery can read it.
                    raise DeferredJobInfrastructureError("Could not reconcile the batch commit; recovery must read its receipt.") from error
                if saved is None or saved.db.get("execution_commit") != token:
                    report.db["execution_commit"] = self.previous_commit
                    if saved is not None and saved.db.get("execution_commit") != self.previous_commit:
                        raise DeferredJobInfrastructureError("Another batch was committed; recovery must use its saved receipt.") from error
                    raise
                if self.result.get("status") != "complete":
                    # The server accepted the writes, but local save lifecycle
                    # cleanup may not have run. Continue from fresh objects on
                    # recovery instead of reusing uncertain in-memory intents.
                    raise DeferredJobInfrastructureError("The batch was saved; recovery will continue the remaining actions.") from error
            finally:
                report._form_additional_guards = []
                report._mutation_intents = previous_intents

            publish_pending_documents(report, self.workspace)
        self._cleanup_retired_assets()
        # Keep report inputs at the last committed state. A later rejected
        # batch must not retain ownership or summaries from discarded edits.
        if getattr(report, "input_files", None):
            committed_files = []
            for file in report.input_files:
                committed = self.workspace.get(file.key, file)
                if not isinstance(committed, Entities.FILE):
                    raise MutationConflict("A report input no longer identifies a File.")
                committed_files.append(committed)
            report.input_files = committed_files
        self.previous_commit = token
        self.previous_documents = []
        self.before = deepcopy(self.result)
        self.roots.clear()
        self.documents.clear()
        self.indices.clear()
        self.workspace.new_keys.clear()
