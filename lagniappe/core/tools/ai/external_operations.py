"""Claimed API and atomic browser mutations for externally authored Plans."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from ...entities.ai_report import AIReport
    from ...entities.entity import Entity
    from ...entities.user import User



from contextlib import suppress
from copy import deepcopy
from typing import Never

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    MutationEffectType,
    MutationOperation,
    MutationPhase,
)
from lagniappe.core.mutations import (
    consume_mutation_intents,
    execute_post_commit,
    plan_mutation,
    prepare_durable_writes,
)
from lagniappe.core.tools.database import agent_api as agent_api_store
from .reporting.uploads import CHECKPOINT_AMBIGUOUS, CHECKPOINT_NOT_COMMITTED


class PlanWriter(Protocol):
    def __call__(self, *entities: Entity) -> None: ...



def report_snapshot(report: AIReport) -> dict[str, object]:
    """Capture the raw Report revision before an in-memory mutation begins."""
    return deepcopy(dict(report.db))


def _commit_plan_if_idle(
    report,
    expected_report,
    plan,
    *,
    active_job=None,
    run_post_commit: bool = True,
):
    writes = prepare_durable_writes(plan)
    deletes = [
        effect.entity
        for effect in plan.effects
        if effect.phase is MutationPhase.DURABLE
        and effect.effect is MutationEffectType.DELETE
    ]
    guard = {"active_job": active_job} if active_job is not None else {}
    outcome = agent_api_store.commit_plan_mutation_if_idle(
        report.key,
        expected_report=expected_report,
        writes=[(effect.entity, effect.property_mask) for effect in writes],
        deletes=deletes,
        **guard,
    )
    if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
        return outcome

    consume_mutation_intents(plan)
    if run_post_commit:
        try:
            execute_post_commit(plan)
        except Exception as error:
            # Durable state already committed. Rebuildable cache/blob effects use
            # the same failure isolation as ordinary entity mutation execution.
            exceptions.capture(
                error,
                context={
                    "agent_api": {
                        "phase": "browser_plan_mutation_post_commit",
                        "report_key": getattr(report, "urlsafe_key", None),
                    }
                },
            )
    return outcome


def save_plan_if_idle(report: AIReport, expected_report: Mapping[str, object], *entities: Entity, active_job: tuple[Key, str] | None = None) -> str:
    """Save a browser change without racing an external API Plan operation."""
    plan = plan_mutation(
        MutationOperation.SAVE,
        *(entities or (report,)),
    )
    return _commit_plan_if_idle(report, expected_report, plan, active_job=active_job)


def delete_plan_if_idle(report: AIReport, expected_report: Mapping[str, object], *entities: Entity) -> str:
    """Delete a Plan and owned files only if its reviewed revision is current."""
    plan = plan_mutation(
        MutationOperation.DELETE,
        *(entities or (report,)),
    )
    return _commit_plan_if_idle(report, expected_report, plan)


def commit_plan_delete_if_idle(
    report: AIReport, expected_report: Mapping[str, object], *entities: Entity
):
    """Commit a guarded Plan delete and return ``(outcome, plan)`` without post-commit I/O."""
    plan = plan_mutation(
        MutationOperation.DELETE,
        *(entities or (report,)),
    )
    outcome = _commit_plan_if_idle(
        report, expected_report, plan, run_post_commit=False
    )
    return outcome, plan


class ExternalPlanError(Exception):
    """A safe domain failure translated to HTTP only at the REST boundary."""

    checkpoint_disposition: str

    def __init__(self, reason: str, message: str, *, details: object = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.details = details


def raise_plan_operation_error(outcome: str) -> Never:
    """Map a transactional Plan-operation outcome to a bounded API conflict."""
    if outcome == agent_api_store.PLAN_OPERATION_PENDING:
        raise ExternalPlanError(
            "uploads_pending",
            "Finalize the current upload batch before starting another.",
        )
    if outcome == agent_api_store.PLAN_OPERATION_BUSY:
        raise ExternalPlanError(
            "plan_operation_in_progress",
            "Another request is already changing this Plan.",
        )
    if outcome == agent_api_store.PLAN_OPERATION_MISMATCH:
        raise ExternalPlanError(
            "upload_batch_mismatch",
            "This upload batch is no longer current for the Plan.",
        )
    if outcome == agent_api_store.PLAN_OPERATION_MISSING:
        raise ExternalPlanError("plan_not_found", "Plan not found.")
    raise ExternalPlanError(
        "invalid_upload_state",
        "The current upload batch state is invalid.",
    )


def release_plan_operation_claim(
    report: AIReport,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
) -> None:
    """Best-effort release; a crashed cleanup remains bounded by the lease."""
    with suppress(Exception):
        report_key = report.key
        assert report_key is not None
        agent_api_store.release_plan_operation(
            report_key,
            phase=phase,
            operation_id=operation_id,
            claim_token=claim_token,
        )


def claimed_plan_save(
    report: AIReport,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
    user: User,
    request_id: str | None,
    suppress_publication_notification: bool = False,
) -> PlanWriter:
    """Return a mutation writer fenced by one exact Plan-operation claim."""
    expected_report = deepcopy(dict(report.db))

    def save(*entities: Entity) -> None:
        nonlocal expected_report
        try:
            plan = plan_mutation(MutationOperation.SAVE, *entities)
            writes = prepare_durable_writes(plan)
        except BaseException as error:
            vars(error)["checkpoint_disposition"] = CHECKPOINT_NOT_COMMITTED
            raise
        try:
            report_key = report.key
            assert report_key is not None
            outcome = agent_api_store.commit_plan_operation(
                report_key,
                phase=phase,
                operation_id=operation_id,
                claim_token=claim_token,
                expected_report=expected_report,
                writes=[(effect.entity, effect.property_mask) for effect in writes],
                notification_user=(
                    None
                    if suppress_publication_notification
                    else (user if phase == "submit" else None)
                ),
            )
        except BaseException as error:
            vars(error)["checkpoint_disposition"] = CHECKPOINT_AMBIGUOUS
            raise
        if outcome != agent_api_store.PLAN_OPERATION_COMMITTED:
            if outcome == agent_api_store.PLAN_OPERATION_LOST:
                problem = ExternalPlanError(
                    "plan_operation_lost",
                    "This request no longer owns the Plan operation.",
                )
            elif outcome == agent_api_store.PLAN_OPERATION_STALE:
                problem = ExternalPlanError(
                    "plan_state_conflict",
                    "The Plan changed while this operation was in progress.",
                )
            else:
                try:
                    raise_plan_operation_error(outcome)
                except ExternalPlanError as error:
                    problem = error
            problem.checkpoint_disposition = CHECKPOINT_NOT_COMMITTED
            raise problem

        expected_report = deepcopy(dict(report.db))
        consume_mutation_intents(plan)
        try:
            execute_post_commit(plan)
        except Exception as error:
            exceptions.capture(
                error,
                context={
                    "agent_api": {
                        "request_id": request_id,
                        "phase": f"{phase}_post_commit",
                    }
                },
            )

    return save


__all__ = [
    "ExternalPlanError",
    "claimed_plan_save",
    "commit_plan_delete_if_idle",
    "delete_plan_if_idle",
    "raise_plan_operation_error",
    "release_plan_operation_claim",
    "report_snapshot",
    "save_plan_if_idle",
]
