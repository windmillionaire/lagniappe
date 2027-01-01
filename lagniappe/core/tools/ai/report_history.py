"""Creator-owned report history deletion, tab-wide bulk deletes, and upload cleanup."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    Fetch,
    MutationEffect,
    MutationEffectType,
    MutationOperation,
    MutationPhase,
    MutationPlan,
)
from lagniappe.core.entities import Entities
from lagniappe.core.mutations import (
    consume_mutation_intents,
    execute_post_commit,
    plan_mutation,
    prepare_durable_writes,
)
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.database.utility import ExactEntityState
from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

from . import external_operations
from .reporting import uploads as report_uploads

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from ...entities.ai_report import AIReport
    from ...entities.deferred_job import DeferredJob
    from ...entities.file import File
    from ...entities.user import User

REPORT_TABS = frozenset({"active", "executed", "answers"})
IN_PROGRESS_STATUSES = frozenset({"pending", "running", "revising", "undoing"})
CONNECTOR_QUIET_RETENTION_LIMIT = 20
_CONNECTOR_PRUNE_MAX_SCAN = 250
_REPORT_SCAN_BATCH_SIZE = 100
_INLINE_CLEANUP_WORKERS = 6


def is_quiet_connector_report(report: object) -> bool:
    """Return True when ``report`` is an API plan submitted with notify='on_failure'."""
    if getattr(report, "origin", None) != "api":
        return False
    manifest = getattr(report, "agent_manifest", None)
    return isinstance(manifest, Mapping) and manifest.get("notify") == "on_failure"


def is_routine_quiet_connector_report(report: object) -> bool:
    """Return True for a cleanly executed quiet connector report (hidden by default in Executed)."""
    return (
        is_quiet_connector_report(report)
        and getattr(report, "output_kind", None) == "proposal"
        and getattr(report, "status", None) == "complete"
    )


def report_connector_name(report: object) -> str | None:
    """Return the API key display label recorded on an API-origin report, if any."""
    if getattr(report, "origin", None) != "api":
        return None
    manifest = getattr(report, "agent_manifest", None)
    if not isinstance(manifest, Mapping):
        return None
    raw = manifest.get("credential_name")
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def prune_quiet_connector_reports(
    user: User,
    credential_id: str,
    *,
    keep: int = CONNECTOR_QUIET_RETENTION_LIMIT,
) -> int:
    """Keep the newest ``keep`` succeeded quiet reports per connector key; never prune failed or paused runs."""
    clean_cred_id = str(credential_id or "").strip()
    if not clean_cred_id or keep < 0:
        return 0
    raw_rows = []
    cursor: str | None = None
    while len(raw_rows) < _CONNECTOR_PRUNE_MAX_SCAN:
        batch_limit = min(_REPORT_SCAN_BATCH_SIZE, _CONNECTOR_PRUNE_MAX_SCAN - len(raw_rows))
        page = database_get.ai_reports(user, start_cursor=cursor, limit=batch_limit)
        if not page.results:
            break
        raw_rows.extend(page.results)
        cursor = page.next_cursor
        if not cursor or len(page.results) < batch_limit:
            break
    if not raw_rows:
        return 0

    loaded = [
        entity
        for entity in Entities.fetch(*raw_rows, user, request=Fetch.direct())
        if isinstance(entity, Entities.REPORT)
    ]
    matching = [
        rep
        for rep in loaded
        if is_routine_quiet_connector_report(rep)
        and not rep.pending
        and isinstance(rep.agent_manifest, Mapping)
        and rep.agent_manifest.get("credential_id") == clean_cred_id
    ]
    if len(matching) <= keep:
        return 0

    deleted = 0
    for stale in matching[keep:]:
        try:
            outcome = delete_report_record(stale)
            if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
                deleted += 1
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "connector-report-prune",
                    "credential_id": clean_cred_id,
                    "report_key": stale.urlsafe_key,
                },
            )
    if deleted:
        Entities.touch(user)
    return deleted


def report_tab(report: AIReport) -> str:
    """Return the Plans & Reports tab name for a report."""
    if not report.available:
        return "active"
    if report.output_kind == "answer":
        return "answers"
    if report.output_kind == "proposal" and report.status == "complete":
        return "executed"
    return "active"


def is_report_in_progress(report: AIReport) -> bool:
    """Return whether a report currently has active work that bulk delete must skip."""
    if not report.available:
        return False
    if report.pending or report.status in IN_PROGRESS_STATUSES:
        return True
    return bool(report.origin == "api" and report.deferred_job)


def is_report_deletable_in_tab(
    report: AIReport,
    tab: str,
    *,
    check_migration: bool = True,
) -> bool:
    """Return whether ``report`` is eligible for bulk deletion from ``tab``."""
    if tab not in REPORT_TABS:
        return False
    if report_tab(report) != tab:
        return False
    if is_report_in_progress(report):
        return False
    if tab == "executed":
        if (
            not report.available
            or report.output_kind != "proposal"
            or report.status != "complete"
        ):
            return False
    elif tab == "answers" and (
        not report.available or report.output_kind != "answer"
    ):
        return False
    if check_migration and report.available:
        from .reporting.schema_updates import migration_pending

        if migration_pending(report):
            return False
    return True


def _is_owned_report(report: object, user: User) -> bool:
    if not isinstance(report, Entities.REPORT):
        return False
    if report.properties.parent.key == user.key:
        return True
    return bool(
        report.origin == "automation" and report.properties.user.key == user.key
    )


def _normalize_timestamp(value: object) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _within_snapshot(
    report: AIReport,
    *,
    before: datetime | None,
    visible_keys: frozenset[str],
) -> bool:
    if before is None:
        return True
    if report.urlsafe_key in visible_keys:
        return True
    created = _normalize_timestamp(getattr(report, "created", None))
    modified = _normalize_timestamp(getattr(report, "modified", None)) or created
    if created is not None and created > before:
        return False
    return not (modified is not None and modified > before)


def _other_report_references(
    file: File,
    report: AIReport,
    *,
    existing_refs: set[str] | None = None,
    deleting_keys: set[str] | None = None,
) -> bool:
    raw_refs = file.db.get("report_refs", [])
    if not isinstance(raw_refs, list):
        return False
    ignored = deleting_keys if deleting_keys is not None else {report.urlsafe_key}
    other_refs = [
        ref
        for ref in raw_refs
        if isinstance(ref, str) and ref and ref not in ignored
    ]
    if not other_refs:
        return False
    if existing_refs is not None:
        return any(ref in existing_refs for ref in other_refs)
    return any(
        Entities.fetch_one(reference, request=Fetch.root()) is not None
        for reference in other_refs
    )


def _select_files_to_delete(
    report: AIReport,
    *,
    existing_refs: set[str] | None = None,
    deleting_keys: set[str] | None = None,
) -> list[File]:
    return [
        file
        for file in (report.input_files or ())
        if not file.has_references
        and not _other_report_references(
            file,
            report,
            existing_refs=existing_refs,
            deleting_keys=deleting_keys,
        )
    ]


def _delete_orphaned_batch_files(
    deleted_reports: Sequence[AIReport],
    undeleted_reports: Sequence[AIReport],
    batch_post_commit: _BatchPostCommit,
) -> None:
    """Re-verify and delete unattached evidence files left unreferenced after Phase 1."""
    undeleted_file_keys = {
        file.key
        for report in undeleted_reports
        for file in (report.input_files or ())
        if getattr(file, "key", None) is not None
    }
    candidate_files: dict[Key, File] = {}
    for report in deleted_reports:
        for file in report.input_files or ():
            file_key = getattr(file, "key", None)
            if file_key is None or file.has_references or file_key in undeleted_file_keys:
                continue
            candidate_files.setdefault(file_key, file)
    if not candidate_files:
        return

    live_loaded = Entities.fetch(*candidate_files.keys(), request=Fetch.direct())
    live_files = [
        entity
        for entity in live_loaded
        if isinstance(entity, Entities.FILE)
        and not entity.has_references
        and entity.key is not None
        and entity.key not in undeleted_file_keys
    ]
    if not live_files:
        return

    candidate_refs: list[str] = []
    seen_refs: set[str] = set()
    for live_file in live_files:
        raw_refs = live_file.db.get("report_refs", [])
        if not isinstance(raw_refs, list):
            continue
        for ref in raw_refs:
            if isinstance(ref, str) and ref and ref not in seen_refs:
                seen_refs.add(ref)
                candidate_refs.append(ref)

    existing_refs: set[str] = set()
    if candidate_refs:
        loaded_refs = Entities.fetch(*candidate_refs, request=Fetch.root())
        existing_refs = {
            entity.urlsafe_key
            for entity in loaded_refs
            if entity is not None and getattr(entity, "urlsafe_key", None)
        }

    for live_file in live_files:
        file_key = live_file.key
        if file_key is None:
            continue
        raw_refs = live_file.db.get("report_refs", [])
        if not isinstance(raw_refs, list):
            continue
        if any(
            isinstance(ref, str) and ref and ref in existing_refs
            for ref in raw_refs
        ):
            continue
        expected_state = ExactEntityState(deepcopy(dict(live_file.db)))
        try:
            plan = plan_mutation(MutationOperation.DELETE, live_file)
            writes = prepare_durable_writes(plan)
            deletes = [
                effect.entity
                for effect in plan.effects
                if effect.phase is MutationPhase.DURABLE
                and effect.effect is MutationEffectType.DELETE
                and effect.entity is not None
            ]
            database_utility.save_mutations(
                [(effect.entity, effect.property_mask) for effect in writes],
                guards=[(file_key, expected_state)],
                deletes=deletes,
            )
            consume_mutation_intents(plan)
            batch_post_commit.add_plan(plan)
        except exceptions.MutationConflict:
            # A concurrent save_correction or attach_file claimed this evidence.
            continue
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "operation": "bulk-report-delete-orphan-file",
                    "file_key": live_file.urlsafe_key,
                },
            )


class _BatchPostCommit:
    """Aggregates post-commit cache, blob, job-cancel, and automation refresh work."""

    def __init__(self) -> None:
        self.non_blob_effects: list[MutationEffect] = []
        self.private_blobs: list[str] = []
        self.public_blobs: list[str] = []
        self.generation_deletes: list[dict[str, object]] = []
        self.inline_uploads: list[dict[str, object]] = []
        self.deferred_jobs: list[DeferredJob | str | dict[str, object]] = []
        self.automation_deletes: dict[str, set[str]] = {}

    def add_plan(self, plan: MutationPlan) -> None:
        for effect in plan.effects:
            if effect.phase is not MutationPhase.POST_COMMIT:
                continue
            if effect.effect is MutationEffectType.BLOB_DELETE:
                if effect.path:
                    if effect.visibility == "public":
                        self.public_blobs.append(effect.path)
                    else:
                        self.private_blobs.append(effect.path)
            else:
                self.non_blob_effects.append(effect)

    def add_manifest(self, manifest: object) -> None:
        with suppress(ValueError, TypeError, AttributeError, KeyError):
            gen_deletes, inline_records = report_uploads.extract_manifest_blob_deletes(
                manifest
            )
            self.generation_deletes.extend(gen_deletes)
            self.inline_uploads.extend(inline_records)

    def add_deferred_job(
        self, job: DeferredJob | str | dict[str, object] | None
    ) -> None:
        if job:
            self.deferred_jobs.append(job)

    def add_automation_report(self, report: AIReport) -> None:
        if getattr(report, "origin", None) != "automation":
            return
        manifest = getattr(report, "automation_manifest", None)
        automation_key = (
            manifest.get("automation_key")
            if isinstance(manifest, Mapping)
            else None
        ) or database_get.urlsafe_key(report.properties.parent.key)
        if isinstance(automation_key, str) and automation_key:
            self.automation_deletes.setdefault(automation_key, set()).add(
                report.urlsafe_key
            )

    def flush(self, *, refresh_automations: bool = True) -> None:
        if self.non_blob_effects:
            try:
                merged_plan = MutationPlan(
                    MutationOperation.DELETE,
                    effects=list(self.non_blob_effects),
                )
                execute_post_commit(merged_plan)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={"operation": "bulk-report-delete-post-commit-cache"},
                )

        if self.private_blobs or self.public_blobs or self.generation_deletes:
            try:
                database_utility.delete_blobs(
                    self.private_blobs,
                    self.public_blobs,
                    generation_deletes=self.generation_deletes,
                )
            except Exception as error:
                exceptions.capture(
                    error,
                    context={"operation": "bulk-report-delete-post-commit-blobs"},
                )

        if self.inline_uploads:
            try:
                if len(self.inline_uploads) == 1:
                    storage_assets.delete_direct_upload(self.inline_uploads[0])
                else:
                    workers = min(_INLINE_CLEANUP_WORKERS, len(self.inline_uploads))
                    with ThreadPoolExecutor(max_workers=workers) as executor:
                        list(
                            executor.map(
                                storage_assets.delete_direct_upload,
                                self.inline_uploads,
                            )
                        )
            except Exception as error:
                exceptions.capture(
                    error,
                    context={"operation": "bulk-report-delete-inline-uploads"},
                )

        for job in self.deferred_jobs:
            try:
                DeferredJobs.cancel(job)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={"operation": "bulk-report-delete-cancel-job"},
                )

        if refresh_automations and self.automation_deletes:
            _refresh_affected_automations(self.automation_deletes)


def _refresh_affected_automations(
    automation_deletes: Mapping[str, set[str]],
) -> None:
    from lagniappe.core.tools.automations import runner as automation_runner

    automation_keys = list(automation_deletes)
    if not automation_keys:
        return
    try:
        loaded = Entities.fetch(*automation_keys, request=Fetch.direct())
    except Exception as error:
        exceptions.capture(
            error,
            context={"operation": "bulk-report-delete-load-automations"},
        )
        return
    for entity in loaded:
        if not isinstance(entity, Entities.AUTOMATION):
            continue
        deleted_keys = automation_deletes.get(entity.urlsafe_key, set())
        if entity.last_report_key in deleted_keys and entity.last_status != "running":
            try:
                automation_runner.refresh_automation_summary(
                    entity, exclude_keys=deleted_keys
                )
            except Exception as error:
                exceptions.capture(
                    error,
                    context={
                        "operation": "bulk-report-delete-refresh-automation",
                        "automation_key": entity.urlsafe_key,
                    },
                )


def _delete_single_report_record(
    report: AIReport,
    *,
    existing_refs: set[str] | None = None,
    deleting_keys: set[str] | None = None,
    delete_files: bool = True,
    batch_post_commit: _BatchPostCommit | None = None,
) -> str:
    """Fence one report deletion against concurrent execution and correction links."""
    from .reporting.schema_updates import migration_pending

    if not report.available:
        snapshot = external_operations.report_snapshot(report)
        files_to_delete = (
            _select_files_to_delete(
                report, existing_refs=existing_refs, deleting_keys=deleting_keys
            )
            if delete_files
            else []
        )
        upload_manifest = report.upload_manifest
        if batch_post_commit is not None:
            outcome, plan = external_operations.commit_plan_delete_if_idle(
                report, snapshot, report, *files_to_delete
            )
            if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
                batch_post_commit.add_plan(plan)
                batch_post_commit.add_manifest(upload_manifest)
                batch_post_commit.add_automation_report(report)
            return outcome
        outcome = external_operations.delete_plan_if_idle(
            report, snapshot, report, *files_to_delete
        )
        if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
            # Obsolete payloads cannot prevent deletion of the report.
            with suppress(ValueError, TypeError, AttributeError, KeyError):
                report_uploads.cleanup_report_upload_manifest(report)
        return outcome

    if migration_pending(report):
        return agent_api_store.PLAN_OPERATION_BUSY
    if report.origin == "api" and report.deferred_job:
        return agent_api_store.PLAN_OPERATION_BUSY

    files_to_delete = (
        _select_files_to_delete(
            report, existing_refs=existing_refs, deleting_keys=deleting_keys
        )
        if delete_files
        else []
    )
    snapshot = external_operations.report_snapshot(report)
    deferred_job = report.deferred_job
    upload_manifest = report.upload_manifest
    if batch_post_commit is not None:
        outcome, plan = external_operations.commit_plan_delete_if_idle(
            report, snapshot, report, *files_to_delete
        )
        if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
            return outcome
        batch_post_commit.add_plan(plan)
        batch_post_commit.add_deferred_job(deferred_job)
        batch_post_commit.add_manifest(upload_manifest)
        batch_post_commit.add_automation_report(report)
        return agent_api_store.PLAN_OPERATION_COMMITTED

    outcome = external_operations.delete_plan_if_idle(
        report, snapshot, report, *files_to_delete
    )
    if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
        return outcome

    # Even an unlinked source can acquire its first correction concurrently.
    # Fence deletion before cleaning up evidence owned by the current report.
    DeferredJobs.cancel(deferred_job)
    report.upload_manifest = upload_manifest
    report_uploads.cleanup_report_upload_manifest(report)
    return agent_api_store.PLAN_OPERATION_COMMITTED


def delete_report_record(report: AIReport) -> str:
    """Fence every deletion against concurrent execution and correction links."""
    return _delete_single_report_record(report)


_DEFAULT_DELETE_REPORT_RECORD = delete_report_record


def delete_reports_batch(
    reports: Sequence[AIReport],
    *,
    user: User | None = None,
    refresh_automations: bool = True,
    cancel_active_jobs_first: bool = False,
) -> dict[str, list[str]]:
    """Delete a sequence of already-validated reports with batched post-commit I/O."""
    results: dict[str, list[str]] = {"deleted": [], "skipped": [], "failed": []}
    report_list = [report for report in reports if isinstance(report, Entities.REPORT)]
    if not report_list:
        return results

    use_batched = delete_report_record is _DEFAULT_DELETE_REPORT_RECORD
    if not use_batched:
        automation_deletes: dict[str, set[str]] = {}
        for report in report_list:
            key = report.urlsafe_key
            try:
                outcome = delete_report_record(report)
                if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
                    results["deleted"].append(key)
                    if refresh_automations and getattr(report, "origin", None) == "automation":
                        manifest = getattr(report, "automation_manifest", None)
                        auto_key = (
                            manifest.get("automation_key")
                            if isinstance(manifest, Mapping)
                            else None
                        ) or database_get.urlsafe_key(report.properties.parent.key)
                        if isinstance(auto_key, str) and auto_key:
                            automation_deletes.setdefault(auto_key, set()).add(key)
                else:
                    results["skipped"].append(key)
            except Exception as error:
                exceptions.capture(
                    error,
                    context={"operation": "delete_report_batch", "report_key": key},
                )
                results["failed"].append(key)
        if refresh_automations and automation_deletes:
            _refresh_affected_automations(automation_deletes)
        if user is not None and results["deleted"]:
            Entities.touch(user)
        return results

    # Phase 1: delete only report records so skipped/failed siblings never lose shared evidence.
    batch_post_commit = _BatchPostCommit()
    deleted_reports: list[AIReport] = []
    undeleted_reports: list[AIReport] = []

    for report in report_list:
        key = report.urlsafe_key
        target_report = report
        try:
            if cancel_active_jobs_first and report.available and report.deferred_job:
                DeferredJobs.cancel(report.deferred_job)
            outcome = _delete_single_report_record(
                report,
                delete_files=False,
                batch_post_commit=batch_post_commit,
            )
            if (
                cancel_active_jobs_first
                and outcome == agent_api_store.PLAN_OPERATION_STALE
            ):
                refreshed = Entities.fetch_one(report.key, request=Fetch.direct())
                if isinstance(refreshed, Entities.REPORT):
                    target_report = refreshed
                    outcome = _delete_single_report_record(
                        refreshed,
                        delete_files=False,
                        batch_post_commit=batch_post_commit,
                    )
            if outcome == agent_api_store.PLAN_OPERATION_COMMITTED:
                results["deleted"].append(key)
                deleted_reports.append(target_report)
            else:
                results["skipped"].append(key)
                undeleted_reports.append(report)
                if target_report is not report:
                    undeleted_reports.append(target_report)
        except Exception as error:
            exceptions.capture(
                error,
                context={"operation": "delete_report_batch", "report_key": key},
            )
            results["failed"].append(key)
            undeleted_reports.append(report)
            if target_report is not report:
                undeleted_reports.append(target_report)

    # Phase 2: re-verify live report_refs and delete only truly unreferenced orphan Files.
    if deleted_reports:
        _delete_orphaned_batch_files(
            deleted_reports,
            undeleted_reports,
            batch_post_commit,
        )

    if results["deleted"]:
        batch_post_commit.flush(refresh_automations=refresh_automations)
        if user is not None:
            Entities.touch(user)
    return results


def _load_reports_by_keys(keys: Sequence[str]) -> dict[str, AIReport]:
    if not keys:
        return {}
    if delete_report_record is not _DEFAULT_DELETE_REPORT_RECORD:
        loaded_map: dict[str, AIReport] = {}
        for key in keys:
            entity = Entities.fetch_one(key, request=Fetch.direct())
            if isinstance(entity, Entities.REPORT):
                loaded_map[key] = entity
        return loaded_map
    loaded = Entities.fetch(*keys, request=Fetch.direct())
    return {
        entity.urlsafe_key: entity
        for entity in loaded
        if isinstance(entity, Entities.REPORT)
    }


def delete_executed_reports(user: User, keys: Iterable[str]) -> dict[str, list[str]]:
    """Delete only the supplied, still-executed proposals owned by this user."""
    unique_keys = list(dict.fromkeys(keys))
    if not unique_keys:
        return {"deleted": [], "skipped": [], "failed": []}

    loaded_by_key = _load_reports_by_keys(unique_keys)
    eligible: list[AIReport] = []
    skipped: list[str] = []
    input_key_by_urlsafe: dict[str, str] = {}
    for key in unique_keys:
        report = loaded_by_key.get(key)
        if (
            report is None
            or not _is_owned_report(report, user)
            or not is_report_deletable_in_tab(report, "executed")
        ):
            skipped.append(key)
            continue
        input_key_by_urlsafe[report.urlsafe_key] = key
        eligible.append(report)

    batch_result = delete_reports_batch(eligible, user=user)
    # Preserve input order for skipped entries while surfacing batch skips/failures.
    skipped_set = set(skipped) | {
        input_key_by_urlsafe.get(k, k) for k in batch_result["skipped"]
    }
    deleted_set = {input_key_by_urlsafe.get(k, k) for k in batch_result["deleted"]}
    failed_set = {input_key_by_urlsafe.get(k, k) for k in batch_result["failed"]}
    return {
        "deleted": [key for key in unique_keys if key in deleted_set],
        "skipped": [key for key in unique_keys if key in skipped_set],
        "failed": [key for key in unique_keys if key in failed_set],
    }


def _scan_all_user_reports(user: User, *, include_automation_reviews: bool) -> list[AIReport]:
    from lagniappe.core.properties.home import _needs_review_automation_reports

    raw_rows = []
    cursor: str | None = None
    while True:
        page = database_get.ai_reports(
            user, start_cursor=cursor, limit=_REPORT_SCAN_BATCH_SIZE
        )
        if not page.results:
            break
        raw_rows.extend(page.results)
        cursor = page.next_cursor
        if not cursor or len(page.results) < _REPORT_SCAN_BATCH_SIZE:
            break

    loaded: list[AIReport] = []
    seen: set[str] = set()
    if raw_rows:
        for entity in Entities.fetch(*raw_rows, user, request=Fetch.direct()):
            if isinstance(entity, Entities.REPORT) and entity.urlsafe_key not in seen:
                seen.add(entity.urlsafe_key)
                loaded.append(entity)

    if include_automation_reviews:
        for entity in _needs_review_automation_reports(user):
            if isinstance(entity, Entities.REPORT) and entity.urlsafe_key not in seen:
                seen.add(entity.urlsafe_key)
                loaded.append(entity)
    return loaded


def delete_reports_for_tab(
    user: User,
    tab: str,
    *,
    before: datetime | None = None,
    visible_keys: Iterable[str] = (),
    include_connectors: bool = True,
) -> dict[str, object]:
    """Delete all eligible reports across all pages of one Plans & Reports tab."""
    if tab not in REPORT_TABS:
        raise ValueError(f"Unsupported report tab: {tab}")

    normalized_before = _normalize_timestamp(before)
    visible_set = frozenset(
        key.strip() for key in visible_keys if isinstance(key, str) and key.strip()
    )

    all_reports = _scan_all_user_reports(
        user, include_automation_reviews=(tab == "active")
    )
    eligible: list[AIReport] = []
    skipped_in_progress = 0
    for report in all_reports:
        if not _is_owned_report(report, user):
            continue
        if report_tab(report) != tab:
            continue
        if (
            tab == "executed"
            and not include_connectors
            and is_routine_quiet_connector_report(report)
        ):
            continue
        if not _within_snapshot(
            report, before=normalized_before, visible_keys=visible_set
        ):
            continue
        if is_report_in_progress(report):
            skipped_in_progress += 1
            continue
        if not is_report_deletable_in_tab(report, tab):
            skipped_in_progress += 1
            continue
        eligible.append(report)

    batch_result = delete_reports_batch(eligible, user=user)
    return {
        "deleted": batch_result["deleted"],
        "skipped": batch_result["skipped"],
        "failed": batch_result["failed"],
        "skipped_in_progress": skipped_in_progress,
    }
