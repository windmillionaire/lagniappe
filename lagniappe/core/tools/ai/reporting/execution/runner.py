"""Deterministic execution of stored AI report proposals."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from collections.abc import Callable
    from lagniappe.core.entities import types as models
    from lagniappe.core.tools.ai.reporting.contracts.actions import ReportAction, ReportProposal
    from lagniappe.core.tools.ai.reporting.execution.batch import ExecutionBatch
    from lagniappe.core.tools.ai.reporting.execution.ledger import ActionRecord, ReportLedger


from copy import deepcopy

from lagniappe.core import exceptions
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.entities import Entities

from ...page_document import DOC_IMAGE_PREFIX
from ..contracts.actions import DELETE_TARGETS, DOCUMENT_ACTION_TYPES
from ..proposals.validation import validate_proposal
from .actions.base import (
    ACTION_APPLIED,
    ACTION_DRIFTED,
)
from .actions.checkpoints import _record_action_result
from .actions.recovery import (
    _is_recoverable_action_error,
    _record_recoverable_action_error,
    _record_required_file_placement_error,
)
from .actions.registry import _is_required_file_placement, report_action_adapter
from .actions.results import (
    _diagnostic_entity,
)
from .failures import FailureReason, execution_failure
from .ledger import (
    REPORT_LEDGER_VERSION,
    _new_report_ledger,
    _restore_completed_action_entities,
    _restore_created_action_entity,
    _validate_report_ledger,
    proposal_fingerprint,
)


class ExecutionContext(TypedDict, total=False):
    allocation_actions: list[ReportAction]
    action_records: dict[str, ActionRecord]
    batch: ExecutionBatch
    action_record: ActionRecord


def run_report(
    report: models.AIReport,
    user: models.User,
    ensure_active: Callable[[], None] | None = None,
) -> ReportLedger:
    """Prepare actions in order and commit bounded groups with their receipts."""
    from .batch import ExecutionBatch, WorkingEntities, publish_pending_documents
    from lagniappe.core.tools.deferred_jobs.errors import (
        DeferredJobDeadlineError, DeferredJobInfrastructureError,
        DeferredJobDependencyPendingError,
    )

    ensure_active = ensure_active or (lambda: None)
    ensure_active()
    if report.db.get("superseded_by"):
        raise exceptions.ValidationError("This execution was superseded by an approved correction.")
    if not report.available:
        raise exceptions.ValidationError("this plan is no longer available")
    publish_pending_documents(report)
    # Validation normalizes references while preserving authored Markdown so
    # document actions can render against the live page's owned image assets.
    # Keep the submitted proposal unchanged so request authorization and retries
    # retain their original identity.
    proposal = validate_proposal(
        deepcopy(report.proposal),
        allow_pending_submissions=False,
        user=user,
        preserve_document_markdown=True,
    )
    fingerprint = proposal_fingerprint(proposal)
    existing = report.result if isinstance(report.result, dict) else {}
    if existing.get("ledger_version") == REPORT_LEDGER_VERSION:
        # The versioned ledger is checked against this proposal before recovery.
        result = cast("ReportLedger", existing)
        if result.get("proposal_fingerprint") != fingerprint:
            raise exceptions.ValidationError("This report proposal changed after execution started.")
        _validate_report_ledger(proposal, result)
        if result.get("status") == "complete":
            return result
    else:
        result = _new_report_ledger(report, proposal, fingerprint)

    actions = proposal.get("actions", [])
    if any(
        (
            action["type"] in {"attach_file", "summarize_file", "set_page_image"}
            or (
                action["type"] in DOCUMENT_ACTION_TYPES
                and DOC_IMAGE_PREFIX
                in str((action.get("data") or {}).get("document_markdown") or "")
            )
        )
        and not action.get("skip")
        and record.get("status") not in {"complete", "skipped"}
        for action, record in zip(actions, result["actions"], strict=False)
    ):
        attached_files = [file for file in report.input_files if file.has_references]
        if attached_files:
            Entities.fetch(*attached_files, request=Fetch.nested(because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION))

    result["status"] = "running"
    result.pop("failed_at", None)
    report.properties.process.begin_execution(result)
    ensure_active()
    Entities.save(report)

    def begin_batch():
        workspace = WorkingEntities()
        for alias, entity in _restore_completed_action_entities(result).items():
            workspace.remember(entity)
            workspace[alias] = workspace[entity.key]
        context = _build_report_run_context(proposal)
        context["action_records"] = {key: record for record in result["actions"] if (key := record.get("id"))}
        batch = ExecutionBatch(report, result, workspace, ensure_active)
        context["batch"] = batch
        return workspace, context, batch

    created, context, batch = begin_batch()
    saved_expected: dict[int, object] = {}
    index = 0
    while index < len(actions):
        ensure_active()
        action, record = actions[index], result["actions"][index]
        if record.get("status") in {"complete", "skipped"}:
            index += 1
            continue
        record.pop("failure", None)
        record.pop("error", None)
        if action.get("skip") or any(context.get("action_records", {}).get(dependency, {}).get("status") != "complete" for dependency in action.get("depends_on", [])):
            record.update(status="skipped", note=action.get("reason") or "Skipped by user or required prior action.")
            if not action.get("skip"):
                record["failure"] = {"scope": "action", "code": FailureReason.DEPENDENCY.name}
            index += 1
            continue
        adapter = report_action_adapter(action["type"])
        is_delete_action = action["type"] in DELETE_TARGETS or action["type"] == "delete_note"
        flushes_before_apply = is_delete_action or (
            action["type"] == "update_form_schema" and bool(action.get("_schema_change"))
        )
        if flushes_before_apply and batch.indices:
            try:
                batch.commit()
                saved_expected.clear()
            except (DeferredJobInfrastructureError, DeferredJobDeadlineError):
                raise
            except Exception as error:
                return _fail_batch(report, result, batch, error, saved_expected=saved_expected)
        try:
            # An existing ambiguous action can still be reconciled. New ordinary
            # writes publish their complete receipts with the whole batch.
            if (record.get("status") == "applying" or (record.get("status") == "failed" and record.get("expected"))) and not record.get("migration_id"):
                state = adapter.inspect_applied(action, report, user, record)
                if state == ACTION_APPLIED:
                    expected = record.get("expected") or {}
                    record["status"] = "complete"
                    if is_delete_action:
                        is_partial_unlink = (
                            action["type"] == "delete_page" and "categories" in expected
                        )
                        record.setdefault("deleted", not is_partial_unlink)
                        record.setdefault(
                            "note",
                            "Removed page from editable categories; retained in other categories."
                            if is_partial_unlink
                            else f"Deleted {DELETE_TARGETS.get(action['type'], 'note')}.",
                        )
                        record.pop("expected", None)
                    _restore_created_action_entity(created, record)
                    index += 1
                    continue
                if state == ACTION_DRIFTED:
                    raise exceptions.ValidationError("Recorded action state changed; reconcile it before retrying.")
            if not record.get("prepared"):
                adapter.prepare(action, report, user, created, context, record)
                record["prepared"] = True
            record["attempts"] = int(record.get("attempts") or 0) + 1
            context["action_record"] = record
            ensure_active()
            entity, writes, metadata = adapter.apply(action, report, user, created, context)
            ensure_active()
            _record_action_result(record, action, entity, writes, metadata, created, context)
            if entity is not None and action["type"].startswith("create_") and metadata.get("created") is not False:
                created.new_keys.add(entity.key)
            record["status"] = "complete"
            popped_expected = record.pop("expected", None)
            if is_delete_action and popped_expected is not None:
                saved_expected[index] = popped_expected
            batch.stage(index, None if metadata.get("deleted") is True else entity, writes)
        except DeferredJobDependencyPendingError:
            # The migration handler flushes staged work before starting its job.
            record["status"] = "waiting"
            result["status"] = "waiting"
            report.result = cast("dict[str, object]", result)
            Entities.save(report)
            raise
        except (DeferredJobInfrastructureError, DeferredJobDeadlineError):
            batch.discard()
            raise
        except Exception as error:
            restart = min(batch.indices or [index])
            batch.discard()
            record = result["actions"][index]
            record["failure"] = execution_failure(error, scope="action")
            if _is_recoverable_action_error(action, error):
                if _is_required_file_placement(action):
                    _record_required_file_placement_error(record, error)
                    exceptions.capture(error, context={"ai_report_runner": {"operation": "required_file_placement_failed", "report": _diagnostic_entity(report), "action": {"id": action.get("id"), "type": action["type"]}, "error": str(error)}})
                    # Retain the visible failure while processing independent work.
                    record["batch_skipped"] = True
                else:
                    _record_recoverable_action_error(record, error)
                created, context, batch = begin_batch()
                saved_expected.clear()
                index = restart
                if record.get("batch_skipped"):
                    record["status"] = "skipped"
                continue
            record.update(status="failed", error=str(error))
            if not (is_delete_action and record.get("expected")):
                record.pop("expected", None)
            result.update(status="failed", failed_at=index + 1)
            report.properties.process.fail(str(error), result=result)
            Entities.save(report)
            return result

        immediate_mutation = is_delete_action or (
            action["type"] == "update_form_schema" and not writes
        )
        index += 1
        if (batch.full or immediate_mutation) and index < len(actions):
            try:
                batch.commit()
                saved_expected.clear()
            except (DeferredJobInfrastructureError, DeferredJobDeadlineError):
                raise
            except Exception as error:
                return _fail_batch(report, result, batch, error, saved_expected=saved_expected)
            if immediate_mutation:
                created, context, batch = begin_batch()

    failures = [i for i, record in enumerate(result["actions"]) if record.pop("batch_skipped", False)]
    if failures:
        for i in failures:
            result["actions"][i]["status"] = "failed"
        result.update(status="failed", failed_at=failures[0] + 1)
        report.properties.process.fail("One or more files could not be attached. Review the failed placements and retry.", result=result)
    else:
        result["status"] = "complete"
        report.properties.process.complete_execution(result)
    try:
        batch.commit()
        saved_expected.clear()
    except (DeferredJobInfrastructureError, DeferredJobDeadlineError):
        raise
    except Exception as error:
        return _fail_batch(report, result, batch, error, saved_expected=saved_expected)
    return result


def _fail_batch(report, result, batch, error, *, saved_expected=None):
    indices = list(batch.indices)
    batch.discard()
    index = min(indices or [0])
    if result["actions"]:
        record = result["actions"][index]
        action_type = record.get("type")
        is_delete_action = action_type in DELETE_TARGETS or action_type == "delete_note"
        if is_delete_action and saved_expected and index in saved_expected and not record.get("expected"):
            record["expected"] = saved_expected[index]
        record.update(status="failed", error=str(error), failure=execution_failure(error, scope="batch"))
        if not (is_delete_action and record.get("expected")):
            record.pop("expected", None)
    result.update(status="failed", failed_at=index + 1)
    report.properties.process.fail(str(error), result=result)
    Entities.save(report)
    return result


def _build_report_run_context(proposal: ReportProposal) -> ExecutionContext:
    return {"allocation_actions": proposal.get("actions", []), "action_records": {}}
