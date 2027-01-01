"""Transactional credentials and Plan-operation claims for the external API."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key

from lagniappe.core.report_contracts import UPLOAD_BATCH_ID_PATTERN

from . import get as database_get
from . import notifications as database_notifications
from . import utility as database_utility
from .core import DATA, KINDS
from .filter import Filter, Query
from .transactions import retry_aborted
from .utility import create_named_key

if TYPE_CHECKING:
    from lagniappe.core.entities.entity import Entity as DomainEntity
    from lagniappe.core.entities.user import User


EXCLUDED_FIELDS = ("token_digest",)
PLAN_OPERATION_LEASE_SECONDS = 5 * 60
PLAN_OPERATION_PHASES = frozenset({"create", "finalize", "submit"})
PLAN_OPERATION_CLAIMED = "claimed"
PLAN_OPERATION_BUSY = "busy"
PLAN_OPERATION_COMMITTED = "committed"
PLAN_OPERATION_COMPLETE = "complete"
PLAN_OPERATION_INVALID = "invalid"
PLAN_OPERATION_LOST = "lost"
PLAN_OPERATION_MISMATCH = "mismatch"
PLAN_OPERATION_MISSING = "missing"
PLAN_OPERATION_PENDING = "pending"
PLAN_OPERATION_STALE = "stale"
_UPLOAD_BATCH_PATTERN = re.compile(UPLOAD_BATCH_ID_PATTERN)
_PLAN_OPERATION_TOKEN_PATTERN = re.compile(r"^[a-f0-9]{32}$")


def credential_key(identifier: str) -> Key:
    return create_named_key("agent_api_credential", identifier)


def get_credential(identifier: str) -> DatastoreEntity | None:
    return DATA.datastore.get(credential_key(identifier))


def list_credentials(user_key: Key) -> list[DatastoreEntity]:
    """Return every agent API credential record owned by ``user_key``."""
    return list(
        Query(KINDS.agent_api_credentials)
        .filter(Filter().eq("user", user_key))
        .fetch_all()
    )


def plan_operation_claim_key(report_key: Key) -> Key:
    """Return the one serialized external-operation claim beneath a report."""
    return create_named_key(
        "agent_api_plan_operation_claim",
        "operation",
        parent=report_key,
    )


def upload_file_key(report_key: Key, upload_batch_id: str, file_index: int) -> Key:
    """Return a stable File key for one server-issued upload batch record."""
    report_identity = database_get.urlsafe_key(report_key)
    if (
        not isinstance(report_identity, str)
        or not report_identity
        or not isinstance(upload_batch_id, str)
        or not _UPLOAD_BATCH_PATTERN.fullmatch(upload_batch_id)
        or isinstance(file_index, bool)
        or not isinstance(file_index, int)
        or not 0 <= file_index < 20
    ):
        raise ValueError("Invalid external upload file identity")
    digest = hashlib.sha256(
        f"{report_identity}\0{upload_batch_id}\0{file_index}".encode()
    ).hexdigest()
    return create_named_key("file", f"agent-upload-{digest}")


def _json_field(row, name, expected_type, default):
    value = row.get(name)
    if value is None:
        return default
    try:
        decoded = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return None
    return decoded if isinstance(decoded, expected_type) else None


def _report_process(row):
    process = _json_field(row, "process", dict, {})
    if process is None:
        return None
    report_process = process.get("report")
    return report_process if isinstance(report_process, dict) else None


def _report_status(row):
    report_process = _report_process(row)
    if report_process is None:
        return None
    return report_process.get("status")


def _report_operation_state(report, phase):
    """Return validated state used to decide one serialized Plan operation."""
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION

    if (
        report is None
        or report.get("type") != "report"
        or report.get("origin") != "api"
    ):
        return None

    report_process = _report_process(report)
    status = report_process.get("status") if report_process is not None else None
    if report.get("format_version") != REPORT_FORMAT_VERSION:
        return None
    if phase in {"create", "finalize"}:
        if status != "draft":
            return None
    else:
        proposal = report_process.get("proposal") if report_process else None
        is_answer = isinstance(proposal, dict) and proposal.get("actions") == []
        if status not in {"draft", "ready"} and not (status == "complete" and is_answer):
            return None

    manifest = _json_field(report, "upload_manifest", list, [])
    agent_manifest = _json_field(report, "agent_manifest", dict, {})
    deferred_job = (
        report_process.get("deferred-job", {})
        if report_process is not None
        else None
    )
    if deferred_job is None:
        deferred_job = {}
    if manifest is None or agent_manifest is None or deferred_job is None:
        return None
    current_batch_id = agent_manifest.get("upload_batch_id")
    if current_batch_id is not None and (
        not isinstance(current_batch_id, str)
        or not _UPLOAD_BATCH_PATTERN.fullmatch(current_batch_id)
    ):
        return None
    if manifest and (
        current_batch_id is None
        or any(
            not isinstance(record, dict)
            or record.get("upload_batch_id") != current_batch_id
            for record in manifest
        )
    ):
        return None
    if phase == "submit" and deferred_job:
        return None
    return {
        "status": status,
        "manifest": manifest,
        "upload_batch_id": current_batch_id,
    }


def _completed_claim_transition(claim, state):
    """Whether a prior owner already committed its report-side transition."""
    phase = claim["phase"]
    operation_id = claim["operation_id"]
    manifest = state["manifest"]
    current_batch_id = state["upload_batch_id"]
    if phase == "create":
        return bool(manifest) and current_batch_id == operation_id
    if phase == "finalize":
        return not manifest and current_batch_id == operation_id
    # A report may already be ready/complete before a replacement submission
    # starts, so status cannot prove that a particular submit owner committed.
    # Keep an active submit lease exclusive until its owner releases it (or it
    # expires); a crash after commit therefore costs at most one lease period.
    return False


def _valid_claim(row):
    if row is None:
        return None
    phase = row.get("phase")
    operation_id = row.get("operation_id")
    token = row.get("claim_token")
    expires_at = row.get("expires_at")
    if (
        phase not in PLAN_OPERATION_PHASES
        or not isinstance(operation_id, str)
        or not _UPLOAD_BATCH_PATTERN.fullmatch(operation_id)
        or not isinstance(token, str)
        or not _PLAN_OPERATION_TOKEN_PATTERN.fullmatch(token)
        or not isinstance(expires_at, datetime)
        or expires_at.tzinfo is None
    ):
        return None
    return {
        "phase": phase,
        "operation_id": operation_id,
        "claim_token": token,
        "expires_at": expires_at,
    }


_UNSET = sentinel("_UNSET")


def _validate_claim_args(
    phase: str,
    operation_id: str,
    claim_token: str,
    now: datetime | None,
    *,
    label: str,
    expected_report: object = _UNSET,
) -> datetime:
    if (
        phase not in PLAN_OPERATION_PHASES
        or not isinstance(operation_id, str)
        or not _UPLOAD_BATCH_PATTERN.fullmatch(operation_id)
        or not isinstance(claim_token, str)
        or not _PLAN_OPERATION_TOKEN_PATTERN.fullmatch(claim_token)
        or (expected_report is not _UNSET and not isinstance(expected_report, dict))
    ):
        raise ValueError(f"Invalid external Plan-operation {label}")
    now = now or datetime.now(UTC)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError(f"Plan-operation {label} time must be timezone-aware")
    return now


def _claim_matches(claim, phase: str, operation_id: str, claim_token: str) -> bool:
    return bool(
        claim
        and claim["phase"] == phase
        and claim["operation_id"] == operation_id
        and claim["claim_token"] == claim_token
    )


def _file_report_refs(row: Mapping[str, object]) -> object:
    refs = row.get("report_refs")
    return [] if refs is None else refs


def _plan_fingerprints(prepared_writes, prepared_deletes=()):
    fingerprint_entities = [
        row
        for entity, row, mask in prepared_writes
        if database_utility._advances_site_fingerprint(entity, mask)
    ]
    fingerprint_entities.extend(
        row for row in prepared_deletes if row.get("type") != "notification"
    )
    return (
        database_utility.update_site_fingerprints(*fingerprint_entities)
        if fingerprint_entities
        else []
    )


@retry_aborted
def claim_plan_operation(
    report_key: Key,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
    now: datetime | None = None,
) -> str:
    """Claim one report's create, finalize, or submit transition."""
    now = _validate_claim_args(
        phase, operation_id, claim_token, now, label="claim"
    )

    key = plan_operation_claim_key(report_key)
    with DATA.datastore.transaction() as transaction:
        report = DATA.datastore.get(report_key, transaction=transaction)
        if report is None:
            return PLAN_OPERATION_MISSING
        state = _report_operation_state(report, phase)
        if state is None:
            return PLAN_OPERATION_INVALID
        manifest = state["manifest"]
        current_batch_id = state["upload_batch_id"]

        existing_row = DATA.datastore.get(key, transaction=transaction)
        existing = _valid_claim(existing_row)
        if existing_row is not None and existing is None:
            return PLAN_OPERATION_INVALID

        if phase == "create":
            if manifest:
                return PLAN_OPERATION_PENDING
        elif phase == "finalize":
            if current_batch_id != operation_id:
                return PLAN_OPERATION_MISMATCH
            if not manifest:
                # Do not remove a claim here. A delayed retry for the prior
                # finalized batch may overlap the next creator's active claim.
                return PLAN_OPERATION_COMPLETE

        if existing:
            if _claim_matches(existing, phase, operation_id, claim_token):
                return PLAN_OPERATION_CLAIMED
            if not _completed_claim_transition(existing, state) and (
                existing["expires_at"] > now
            ):
                return PLAN_OPERATION_BUSY

        claim = DatastoreEntity(key=key)
        claim.update(
            {
                "phase": phase,
                "operation_id": operation_id,
                "claim_token": claim_token,
                "expires_at": now + timedelta(seconds=PLAN_OPERATION_LEASE_SECONDS),
            }
        )
        transaction.put(claim)
    return PLAN_OPERATION_CLAIMED


@retry_aborted
def renew_plan_operation(
    report_key: Key,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
    now: datetime | None = None,
) -> bool:
    """Renew only the owned Plan-operation claim; reject a replacement owner."""
    now = now or datetime.now(UTC)
    key = plan_operation_claim_key(report_key)
    with DATA.datastore.transaction() as transaction:
        row = DATA.datastore.get(key, transaction=transaction)
        claim = _valid_claim(row)
        if row is None or not _claim_matches(claim, phase, operation_id, claim_token):
            return False
        row["expires_at"] = now + timedelta(seconds=PLAN_OPERATION_LEASE_SECONDS)
        transaction.put(row)
    return True


@retry_aborted
def commit_plan_operation(
    report_key: Key,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
    expected_report: Mapping[str, object],
    writes: Iterable[tuple[DomainEntity | DatastoreEntity, Iterable[str] | None]],
    notification_user: User | None = None,
    now: datetime | None = None,
) -> str:
    """Commit prepared entity writes only while the exact claim is still owned.

    Reading the claim and report and writing every checkpoint in the same
    Datastore transaction turns the claim token into a fence: a takeover writes
    the same claim entity, forcing this transaction to retry and observe that
    its token was replaced before any stale entity mutation can commit.
    """
    now = _validate_claim_args(
        phase,
        operation_id,
        claim_token,
        now,
        label="commit",
        expected_report=expected_report,
    )

    prepared = []
    report_write = None
    for entity, property_mask in writes:
        row = getattr(entity, "db", entity)
        key = getattr(row, "key", None)
        if key is None:
            continue
        row = database_utility.stored_row(entity)
        mask = None if property_mask is None else tuple(property_mask)
        prepared.append((entity, row, mask))
        if key == report_key:
            report_write = row
    if report_write is None:
        raise ValueError("Guarded Plan-operation commit must include its report")

    notification = None
    publication_manifest = None
    if phase == "submit" and notification_user is not None:
        notification, publication_manifest = _prepare_publication_notification(
            report_write, notification_user
        )
        if notification is not None:
            # Keep the caller's entity unchanged until its fenced commit succeeds.
            report_write = deepcopy(report_write)
            report_write["agent_manifest"] = json.dumps(publication_manifest)
            prepared = [
                (entity, report_write if row.key == report_key else row, mask)
                for entity, row, mask in prepared
            ]

    fingerprint_rows = _plan_fingerprints(prepared)
    key = plan_operation_claim_key(report_key)
    agg_key = (
        database_notifications.aggregate_key(notification_user)
        if notification is not None and notification_user is not None
        else None
    )

    def _commit_tx() -> str:
        with DATA.datastore.transaction() as transaction:
            loaded = database_notifications.get_multi_by_key(
                (
                    report_key,
                    key,
                    notification.key if notification is not None else None,
                    agg_key,
                ),
                transaction=transaction,
                datastore=DATA.datastore,
            )
            current_report = loaded.get(report_key)
            if current_report is None:
                return PLAN_OPERATION_MISSING
            if dict(current_report) != expected_report:
                return PLAN_OPERATION_STALE

            row = loaded.get(key)
            claim = _valid_claim(row)
            if row is None or not _claim_matches(
                claim, phase, operation_id, claim_token
            ):
                return PLAN_OPERATION_LOST

            if notification is not None and notification_user is not None:
                notification_key = notification.key
                existing = loaded.get(notification_key) if notification_key is not None else None
                if existing is None:
                    database_notifications.mutate_notification_aggregate(
                        transaction,
                        notification_user,
                        ordinary_delta=1,
                        row=loaded.get(agg_key) if agg_key is not None else None,
                    )
                    transaction.put(notification)

            row["expires_at"] = now + timedelta(seconds=PLAN_OPERATION_LEASE_SECONDS)
            transaction.put(row)
            for _entity, write_row, property_mask in prepared:
                database_utility._put_mutation(transaction, write_row, property_mask)
            for fingerprint in fingerprint_rows:
                transaction.put(fingerprint)
        return PLAN_OPERATION_COMMITTED

    outcome = database_notifications.run_with_notification_aggregate(_commit_tx)
    if outcome != PLAN_OPERATION_COMMITTED:
        return outcome
    if publication_manifest is not None:
        from lagniappe.core.entities.ai_report import AIReport

        for entity, row, _mask in prepared:
            if row.key == report_key and isinstance(entity, AIReport):
                entity.agent_manifest = publication_manifest
    return PLAN_OPERATION_COMMITTED


def _prepare_publication_notification(report, user):
    """Prepare the first publication alert; its manifest marker outlives dismissal."""
    from lagniappe.core.entities.ai_report import REPORT_FORMAT_VERSION

    if (
        report.get("origin") != "api"
        or report.get("user") != user.key
        or report.get("format_version") != REPORT_FORMAT_VERSION
        or _report_status(report) not in {"complete", "ready"}
    ):
        raise ValueError("Only the creator's published API Plan can notify them")
    manifest = _json_field(report, "agent_manifest", dict, {})
    if manifest is None:
        raise ValueError("Invalid external Plan manifest")
    if manifest.get("publication_notification"):
        return None, None
    identifier = f"plan-published-{database_get.urlsafe_key(report.key)}"
    key = database_notifications.ordinary_notification_key(user, identifier)
    notification = database_notifications.prepare_ordinary_notification(
        key, user, body="AI report is ready.", target=report.key
    )
    return notification, {
        **manifest,
        "publication_notification": database_get.urlsafe_key(key),
    }


@retry_aborted
def commit_plan_mutation_if_idle(
    report_key: Key,
    *,
    expected_report: Mapping[str, object],
    writes: Iterable[tuple[DomainEntity | DatastoreEntity, Iterable[str] | None]] = (),
    deletes: Iterable[DomainEntity | DatastoreEntity] = (),
    now: datetime | None = None,
    active_job: tuple[Key, str] | None = None,
) -> str:
    """Commit one browser mutation only when no API operation owns the Plan.

    The claim key is deleted in the same transaction even when it is absent or
    expired. That write fences a concurrent API claimant on the shared key,
    while the raw Report comparison prevents a stale browser snapshot from
    overwriting an API operation that completed and released its claim first.
    """
    if not isinstance(expected_report, dict):
        raise ValueError("Invalid idle Plan mutation snapshot")
    now = now or datetime.now(UTC)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("Idle Plan mutation time must be timezone-aware")

    prepared_writes: list[tuple[object, DatastoreEntity, tuple[str, ...] | None]] = []
    for entity, property_mask in writes:
        row = getattr(entity, "db", entity)
        key = getattr(row, "key", None)
        if key is None or not isinstance(row, DatastoreEntity):
            continue
        mask = None if property_mask is None else tuple(property_mask)
        prepared_writes.append((entity, row, mask))

    prepared_deletes: list[DatastoreEntity] = []
    for entity in deletes:
        row = getattr(entity, "db", entity)
        if getattr(row, "key", None) is not None and isinstance(row, DatastoreEntity):
            prepared_deletes.append(row)

    write_keys = {row.key for _entity, row, _mask in prepared_writes}
    delete_keys = {row.key for row in prepared_deletes}
    if write_keys & delete_keys:
        raise ValueError("Idle Plan mutation cannot write and delete one entity")
    if report_key not in write_keys | delete_keys:
        raise ValueError("Idle Plan mutation must include its report")

    fingerprint_rows = _plan_fingerprints(prepared_writes, prepared_deletes)
    guarded_file_deletes = [
        row
        for row in prepared_deletes
        if row.key != report_key and row.get("type") == "file"
    ]

    claim_key = plan_operation_claim_key(report_key)
    with DATA.datastore.transaction() as transaction:
        current_report = DATA.datastore.get(report_key, transaction=transaction)
        if current_report is None:
            return PLAN_OPERATION_MISSING
        if dict(current_report) != expected_report:
            return PLAN_OPERATION_STALE

        if active_job is not None:
            job_key, lease_token = active_job
            job = DATA.datastore.get(job_key, transaction=transaction)
            if (
                job is None
                or job.get("status") != "running"
                or job.get("lease_token") != lease_token
                or not lease_token
                or job.get("deadline_at") is None
                or job["deadline_at"] <= now
            ):
                return PLAN_OPERATION_LOST

        claim_row = DATA.datastore.get(claim_key, transaction=transaction)
        claim = _valid_claim(claim_row)
        if claim_row is not None and claim is None:
            return PLAN_OPERATION_INVALID
        if claim and claim["expires_at"] > now:
            return PLAN_OPERATION_BUSY

        for file_row in guarded_file_deletes:
            current_file = DATA.datastore.get(file_row.key, transaction=transaction)
            if current_file is None:
                continue
            if _file_report_refs(current_file) != _file_report_refs(file_row):
                return PLAN_OPERATION_STALE

        # Deleting an absent/expired claim is intentional: this transaction
        # must write the same key an API claimant creates or replaces.
        transaction.delete(claim_key)
        for _entity, row, property_mask in prepared_writes:
            database_utility._put_mutation(transaction, row, property_mask)
        for row in prepared_deletes:
            transaction.delete(row.key)
        for fingerprint in fingerprint_rows:
            transaction.put(fingerprint)
    return PLAN_OPERATION_COMMITTED


@retry_aborted
def release_plan_operation(
    report_key: Key,
    *,
    phase: str,
    operation_id: str,
    claim_token: str,
) -> bool:
    """Delete a Plan-operation claim only for its exact current owner."""
    key = plan_operation_claim_key(report_key)
    with DATA.datastore.transaction() as transaction:
        row = DATA.datastore.get(key, transaction=transaction)
        claim = _valid_claim(row)
        if row is None or not _claim_matches(claim, phase, operation_id, claim_token):
            return False
        transaction.delete(key)
    return True


@retry_aborted
def rotate_credential(
    identifier: str,
    user_key: Key,
    *,
    token_digest: str,
    display_prefix: str,
    issued_at: datetime,
    expires_at: datetime,
) -> DatastoreEntity:
    """Replace the user's sole credential and return its public metadata."""
    key = credential_key(identifier)
    with DATA.datastore.transaction() as transaction:
        current = DATA.datastore.get(key, transaction=transaction)
        generation = int((current or {}).get("generation") or 0) + 1
        row = DatastoreEntity(key=key, exclude_from_indexes=EXCLUDED_FIELDS)
        row.update(
            {
                "user": user_key,
                "credential_id": identifier,
                "generation": generation,
                "token_digest": token_digest,
                "display_prefix": display_prefix,
                "issued_at": issued_at,
                "expires_at": expires_at,
                "active": True,
            }
        )
        transaction.put(row)
    return row


@retry_aborted
def revoke_credential(
    identifier: str, user_key: Key, *, revoked_at: datetime
) -> DatastoreEntity | None:
    """Invalidate the user's credential without deleting its audit metadata."""
    key = credential_key(identifier)
    with DATA.datastore.transaction() as transaction:
        current = DATA.datastore.get(key, transaction=transaction)
        if current is None or current.get("user") != user_key:
            return None
        current["generation"] = int(current.get("generation") or 0) + 1
        current["active"] = False
        current["revoked_at"] = revoked_at
        current.pop("token_digest", None)
        transaction.put(current)
    return current


@retry_aborted
def create_credential(
    identifier: str,
    user_key: Key,
    *,
    token_digest: str,
    display_prefix: str,
    name: str,
    execution_policy: str,
    expiry_preset: str,
    issued_at: datetime,
    expires_at: datetime | None,
) -> DatastoreEntity:
    """Create one named API credential with a fresh random identifier."""
    key = credential_key(identifier)
    with DATA.datastore.transaction() as transaction:
        if DATA.datastore.get(key, transaction=transaction) is not None:
            raise ValueError("API credential identifier collision.")
        row = DatastoreEntity(key=key, exclude_from_indexes=EXCLUDED_FIELDS)
        row.update(
            {
                "user": user_key,
                "credential_id": identifier,
                "generation": 1,
                "token_digest": token_digest,
                "display_prefix": display_prefix,
                "name": name,
                "execution_policy": execution_policy,
                "expiry_preset": expiry_preset,
                "issued_at": issued_at,
                "expires_at": expires_at,
                "last_used_at": None,
                "active": True,
                "legacy": False,
            }
        )
        transaction.put(row)
    return row


@retry_aborted
def update_credential(
    identifier: str,
    user_key: Key,
    *,
    name: str | None = None,
    execution_policy: str | None = None,
) -> DatastoreEntity | None:
    """Update mutable settings on an active named credential owned by ``user_key``."""
    key = credential_key(identifier)
    with DATA.datastore.transaction() as transaction:
        current = DATA.datastore.get(key, transaction=transaction)
        if (
            current is None
            or current.get("user") != user_key
            or current.get("active") is not True
            or current.get("legacy") is not False
        ):
            return None
        if name is not None:
            current["name"] = name
        if execution_policy is not None:
            current["execution_policy"] = execution_policy
        current["generation"] = int(current.get("generation") or 0) + 1
        transaction.put(current)
    return current


@retry_aborted
def touch_credential_last_used(
    identifier: str,
    user_key: Key,
    *,
    used_at: datetime,
    min_interval: timedelta,
) -> bool:
    """Record coarse last-used time at most once per ``min_interval``."""
    key = credential_key(identifier)
    with DATA.datastore.transaction() as transaction:
        current = DATA.datastore.get(key, transaction=transaction)
        if (
            current is None
            or current.get("user") != user_key
            or current.get("active") is not True
            or current.get("legacy") is not False
        ):
            return False
        previous = current.get("last_used_at")
        if isinstance(previous, datetime):
            prev_utc = (
                previous.replace(tzinfo=UTC)
                if previous.tzinfo is None
                else previous.astimezone(UTC)
            )
            if used_at - prev_utc < min_interval:
                return False
        current["last_used_at"] = used_at
        transaction.put(current)
    return True
