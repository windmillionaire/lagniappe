"""Append-only data migration catalog, runner, and durable site ledger."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import TypedDict
from uuid import uuid4

from google.api_core import exceptions as google_exceptions
from google.cloud.datastore import Client
from google.cloud.datastore import Entity as DatastoreEntity

from config.data_migrations import (
    ASSET_GENERATION_MIGRATION_ID,
    LEDGER_SCHEMA_VERSION,
    migration_status_identifier,
)
from config.datastore import encode_urlsafe_key
from lagniappe import CONFIG

from . import utility
from .core import DATA, KINDS
from .filter import Query
from .get import datastore_key
from .migration_steps.base import (
    MAX_RECORDED_ERRORS,
    MAX_RECORDED_REPAIRS,
    MigrationChange,
    MigrationContext,
    MigrationDataError,
    MigrationDefinition,
    MigrationLeaseLost,
    _append_error,
    _chunks,
    _file_record_reference,
    _result,
    _save_changed,
    scan_kind,
)
from .migration_steps.v0_1_form_schema import canonicalize_form_schema_record
from .migration_steps.v0_1_messaging import canonicalize_notification_record
from .migration_steps.v2_0_file_pages import (
    migrate_canonical_restrictions,
    migrate_file_pages,
)
from .migration_steps.v2_0_permissions import (
    migrate_file_ownership,
    migrate_local_restrictions,
)
from .migration_steps.v3_0_page_links import migrate_page_links
from .migration_steps.v3_0_task_history_timestamps import (
    migrate_task_history_timestamps,
)


MIGRATION_LEASE_SECONDS = 600
MIGRATION_CONTROL_ID = "data-migrations-control"
MAX_RECORDED_ATTEMPTS = 5
MIGRATION_TRANSACTION_RETRY_DELAYS = (0.05, 0.1, 0.2)


class MigrationStatus(TypedDict):
    status: str
    current_version: str | None
    updates_available: bool
    cache_refresh_allowed: bool
    counts: dict[str, int]
    active_run_id: str | None
    migrations: list[dict[str, object]]


def _form_record_reference(entity):
    key = getattr(entity, "key", None)
    if entity.get("type") == "form_history":
        key = entity.get("form") or getattr(key, "parent", None)
    if key is None:
        return None
    try:
        identifier = encode_urlsafe_key(key)
    except (AttributeError, TypeError, ValueError):
        identifier = key if isinstance(key, str) else None
    if not identifier:
        return None
    return {
        "url": f"/forms/{identifier}",
        "link_label": "Open form",
    }


def _run_form_schema_migration(context):
    result = _result("FSM-001", "Canonical form schemas")

    def transform(row, *, snapshot=False):
        repairs = []
        changed = canonicalize_form_schema_record(
            row,
            snapshot=snapshot,
            repairs=repairs,
        )
        return MigrationChange(changed, tuple(repairs))

    scan_kind(
        result,
        context,
        KINDS.models,
        lambda row: row.get("type") == "form",
        transform,
        reference=_form_record_reference,
    )
    scan_kind(
        result,
        context,
        KINDS.history,
        lambda row: row.get("type") == "form_history",
        lambda row: transform(row, snapshot=True),
        reference=_form_record_reference,
    )
    return result


def _run_messaging_notification_migration(context):
    """Backfill ordinary discriminators and one exact aggregate per user."""
    result = _result("MSG-001", "Messaging notification aggregates")
    scan_kind(
        result,
        context,
        KINDS.activity,
        lambda row: row.get("type") == "notification",
        canonicalize_notification_record,
    )
    ordinary_counts = {}
    try:
        for row in context.query_factory(KINDS.activity).fetch_iter():
            if (
                row.get("type") == "notification"
                and row.get("notification_type", "ordinary") == "ordinary"
                and row.key.parent is not None
            ):
                ordinary_counts[row.key.parent] = ordinary_counts.get(
                    row.key.parent, 0
                ) + 1
    except Exception as error:
        _append_error(result, f"{KINDS.activity.value}:aggregate-count", error)
        return result

    for users in _chunks(context.query_factory(KINDS.users).fetch_iter()):
        aggregates = []
        for user in users:
            result["examined"] += 1
            key = context.datastore.key(
                KINDS.activity.value,
                "message-aggregate",
                parent=user.key,
            )
            aggregate = context.datastore.get(key)
            created = aggregate is None
            if created:
                aggregate = DatastoreEntity(key=key)
                aggregate.update(
                    {
                        "type": "notification",
                        "kind": "notification",
                        "notification_type": "aggregate",
                        "parent": user.key,
                        "unread_message_count": 0,
                        "aggregate_revision": 0,
                        "aggregate_generation": str(uuid4()),
                        "created": datetime.now(UTC),
                    }
                )
            desired = ordinary_counts.get(user.key, 0)
            changed = created or aggregate.get("ordinary_count") != desired
            if changed:
                aggregate["ordinary_count"] = desired
                aggregate["modified"] = datetime.now(UTC)
                aggregates.append((aggregate, ()))
            else:
                result["skipped"] += 1
        _save_changed(result, aggregates, context.writer)
        context.heartbeat()
    return result


def _run_asset_generation_migration(context):
    """Bind pre-v3 asset descriptors to their current immutable generations."""
    result = _result("AST-001", "Asset generation metadata")

    def transform(row):
        changed = False
        raw = row.get("assets")
        if raw:
            encoded = isinstance(raw, str)
            definitions = json.loads(raw) if encoded else deepcopy(raw)
            if not isinstance(definitions, dict):
                raise MigrationDataError("asset metadata must be an object")
            for definition in definitions.values():
                if not isinstance(definition, dict) or not definition.get("path"):
                    raise MigrationDataError("asset descriptor is incomplete")
                if definition.get("generation"):
                    continue
                visibility = str(definition.get("visibility") or "private")
                blob = DATA.bucket(visibility).blob(definition["path"])
                blob.reload()
                if not getattr(blob, "generation", None):
                    raise MigrationDataError("asset generation metadata is unavailable")
                definition["generation"] = str(blob.generation)
                changed = True
            if changed:
                row["assets"] = (
                    json.dumps(definitions, sort_keys=True, separators=(",", ":"))
                    if encoded
                    else definitions
                )

        if row.key is not None and row.key.kind == KINDS.site.value and row.key.id_or_name == "image":
            generations = dict(row.get("asset_generations") or {})
            for name, path in row.items():
                if (
                    name in {"version", "asset_generations"}
                    or not isinstance(path, str)
                    or not path.casefold().endswith((".png", ".ico", ".jpg", ".jpeg", ".webp"))
                    or generations.get(name)
                ):
                    continue
                blob = DATA.public_bucket.blob(path)
                blob.reload()
                if not getattr(blob, "generation", None):
                    raise MigrationDataError("site-image generation metadata is unavailable")
                generations[name] = str(blob.generation)
                changed = True
            if generations != (row.get("asset_generations") or {}):
                row["asset_generations"] = generations
        return changed

    for kind in dict.fromkeys(KINDS):
        scan_kind(
            result,
            context,
            kind,
            lambda row: bool(row.get("assets"))
            or (
                row.key is not None and row.key.kind == KINDS.site.value
                and row.key.id_or_name == "image"
            ),
            transform,
        )
    return result



MIGRATION_CATALOG = (
    MigrationDefinition(
        sequence=1,
        id="FSM-001",
        introduced_in="0.1",
        label="Canonical form schemas",
        runner=_run_form_schema_migration,
        legacy_audit_keys=("2026-07-form-schema-v1",),
    ),
    MigrationDefinition(
        sequence=2,
        id="MSG-001",
        introduced_in="0.1",
        label="Messaging notification aggregates",
        runner=_run_messaging_notification_migration,
    ),
    MigrationDefinition(
        sequence=3,
        id=ASSET_GENERATION_MIGRATION_ID,
        introduced_in="1.0",
        label="Asset generation metadata",
        runner=_run_asset_generation_migration,
    ),
    MigrationDefinition(
        sequence=4, id="FIL-001", introduced_in="2.0",
        label="Single-owner Files", runner=migrate_file_ownership,
    ),
    MigrationDefinition(
        sequence=5, id="RST-001", introduced_in="2.0",
        label="Materialized local restrictions", runner=migrate_local_restrictions,
    ),
    MigrationDefinition(
        sequence=6, id="FIL-002", introduced_in="2.0",
        label="File Page ancestry", runner=migrate_file_pages,
    ),
    MigrationDefinition(
        sequence=7, id="RST-002", introduced_in="2.0",
        label="Canonical restriction groups", runner=migrate_canonical_restrictions,
    ),
    MigrationDefinition(
        sequence=8, id="PLK-001", introduced_in="3.0",
        label="Backfill page linked_pages", runner=migrate_page_links,
    ),
    MigrationDefinition(
        sequence=9, id="THS-001", introduced_in="3.0",
        label="Backfill task history timestamps",
        runner=migrate_task_history_timestamps,
    ),
)


def _utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value):
    return _utc(value).isoformat() if isinstance(value, datetime) else str(value)


def _parse_iso(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return _utc(value)
    try:
        return _utc(datetime.fromisoformat(str(value)))
    except (TypeError, ValueError):
        return None


def _migration_key(datastore, migration_id):
    return datastore.key(KINDS.site.value, migration_status_identifier(migration_id))


def _control_key(datastore):
    return datastore.key(KINDS.site.value, MIGRATION_CONTROL_ID)


def _transaction(datastore):
    factory = getattr(datastore, "transaction", None)
    return factory() if factory else nullcontext(None)


def _transaction_get(datastore, key, transaction):
    if transaction is None:
        return datastore.get(key)
    return datastore.get(key, transaction=transaction)


def _transaction_put(datastore, transaction, entity):
    if transaction is None:
        datastore.put(entity)
    else:
        transaction.put(entity)


def _run_transaction(datastore, operation):
    """Retry a complete migration-ledger transaction after contention."""
    for attempt in range(len(MIGRATION_TRANSACTION_RETRY_DELAYS) + 1):
        try:
            with _transaction(datastore) as transaction:
                return operation(transaction)
        except google_exceptions.Aborted:
            if attempt >= len(MIGRATION_TRANSACTION_RETRY_DELAYS):
                raise
            time.sleep(MIGRATION_TRANSACTION_RETRY_DELAYS[attempt])


def _get_multi(datastore, keys):
    if not keys:
        return {}
    getter = getattr(datastore, "get_multi", None)
    if getter:
        try:
            records = getter(keys, missing=[])
        except TypeError:
            records = getter(keys)
    else:
        records = [datastore.get(key) for key in keys]
    return {record.key: record for record in records if record is not None}


def _attempts(record):
    raw = record.get("attempts", "[]") if record else "[]"
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("migration attempts must be a list of objects")
    return deepcopy(value[-MAX_RECORDED_ATTEMPTS:])


def validate_catalog(
    catalog: Sequence[MigrationDefinition] = MIGRATION_CATALOG,
) -> tuple[MigrationDefinition, ...]:
    """Reject mutable or ambiguous migration catalog definitions."""

    ids = set()
    sequences = set()
    previous = 0
    for definition in catalog:
        if not isinstance(definition, MigrationDefinition):
            raise ValueError("migration catalog entries must be MigrationDefinition values")
        if not definition.id or not definition.label or not definition.introduced_in:
            raise ValueError("migration identity, label, and introduced version are required")
        if definition.id in ids:
            raise ValueError(f"duplicate migration id {definition.id!r}")
        if definition.sequence in sequences:
            raise ValueError(f"duplicate migration sequence {definition.sequence}")
        if definition.sequence <= previous:
            raise ValueError("migration catalog sequence must be strictly increasing")
        if not callable(definition.runner):
            raise ValueError(f"migration {definition.id!r} requires a runner")
        ids.add(definition.id)
        sequences.add(definition.sequence)
        previous = definition.sequence
    return tuple(catalog)


def _migration_view(
    definition,
    *,
    state,
    source=None,
    completed_at=None,
    completed_version=None,
    completed_build_id=None,
    attempts=None,
    latest_attempt=None,
    audit_error=None,
    **extra,
):
    return {
        "id": definition.id,
        "sequence": definition.sequence,
        "introduced_in": definition.introduced_in,
        "label": definition.label,
        "state": state,
        "source": source,
        "completed_at": completed_at,
        "completed_version": completed_version,
        "completed_build_id": completed_build_id,
        "attempts": [] if attempts is None else attempts,
        "latest_attempt": latest_attempt,
        "audit_error": audit_error,
        **extra,
    }


def _audit_error_view(definition, message):
    return _migration_view(definition, state="audit-error", audit_error=message)


def _record_view(definition, record):
    if not record:
        return _migration_view(definition, state="pending")
    expected = {
        "ledger_schema": LEDGER_SCHEMA_VERSION,
        "migration_id": definition.id,
        "sequence": definition.sequence,
    }
    for field, expected_value in expected.items():
        if record.get(field) != expected_value:
            return _audit_error_view(
                definition,
                f"Stored {field} does not match the migration catalog",
            )
    state = record.get("state")
    if state not in {"running", "failed", "complete"}:
        return _audit_error_view(definition, f"Stored migration state {state!r} is invalid")
    try:
        attempts = _attempts(record)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        return _audit_error_view(definition, str(error))
    return _migration_view(
        definition,
        state=state,
        source=record.get("completion_source"),
        completed_at=record.get("completed_at"),
        completed_version=record.get("completed_version"),
        completed_build_id=record.get("completed_build_id"),
        attempts=attempts,
        latest_attempt=attempts[-1] if attempts else None,
        active_run_id=record.get("active_run_id"),
        active_started_at=record.get("active_started_at"),
    )


def _legacy_view(definition, record):
    try:
        runs = _attempts({"attempts": record.get("runs", "[]")})
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        return _audit_error_view(definition, f"Legacy audit is invalid: {error}")
    attempts = []
    for run in runs:
        result = next(
            (
                item
                for item in run.get("migrations", [])
                if item.get("id") == definition.id
            ),
            None,
        )
        if not result:
            continue
        totals = {
            key: result.get(key, 0)
            for key in ("examined", "changed", "repaired", "skipped", "failed")
        }
        attempts.append(
            {
                "run_id": run.get("run_id"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "version": run.get("version"),
                "build_id": run.get("build_id"),
                "status": "complete" if totals["failed"] == 0 else "failed",
                "totals": totals,
                "repairs": deepcopy(result.get("repairs", [])),
                "errors": deepcopy(result.get("errors", [])),
            }
        )
    attempts = attempts[-MAX_RECORDED_ATTEMPTS:]
    completed = next(
        (attempt for attempt in reversed(attempts) if attempt["status"] == "complete"),
        None,
    )
    if not attempts:
        return None
    state = "complete" if completed else "failed"
    return _migration_view(
        definition,
        state=state,
        source="legacy-audit",
        completed_at=completed.get("finished_at") if completed else None,
        completed_version=completed.get("version") if completed else None,
        completed_build_id=completed.get("build_id") if completed else None,
        attempts=attempts,
        latest_attempt=attempts[-1],
    )


def _load_views(datastore, catalog):
    status_keys = [_migration_key(datastore, definition.id) for definition in catalog]
    legacy_ids = tuple(
        dict.fromkeys(
            key
            for definition in catalog
            for key in definition.legacy_audit_keys
        )
    )
    legacy_keys = [datastore.key(KINDS.site.value, key) for key in legacy_ids]
    records = _get_multi(datastore, [*status_keys, *legacy_keys, _control_key(datastore)])
    views = []
    for definition, key in zip(catalog, status_keys, strict=True):
        record = records.get(key)
        view = _record_view(definition, record)
        if not record:
            for legacy_id in definition.legacy_audit_keys:
                legacy = records.get(
                    datastore.key(KINDS.site.value, legacy_id)
                )
                if not legacy:
                    continue
                legacy_projection = _legacy_view(definition, legacy)
                if legacy_projection:
                    view = legacy_projection
                    break
        views.append(view)
    return views, records.get(_control_key(datastore))


def _link_saved_file_failures(datastore, views):
    """Make pre-link FIL-001 failures actionable without rerunning the migration."""
    failures = []
    for view in views:
        if view["id"] != "FIL-001":
            continue
        for detail in (view.get("latest_attempt") or {}).get("errors", []):
            if detail.get("url"):
                continue
            key = datastore_key(detail.get("key"))
            if key is not None and key.kind == KINDS.files.value:
                failures.append((detail, key))
    if not failures:
        return
    records = _get_multi(datastore, list(dict.fromkeys(key for _detail, key in failures)))
    for detail, key in failures:
        row = records.get(key)
        detail.update(_file_record_reference(
            row if row is not None and row.get("type") == "file" else DatastoreEntity(key=key)
        ))


def _active_lease(control, now):
    if not control or not control.get("run_id"):
        return False
    expires_at = _parse_iso(control.get("lease_expires_at"))
    return bool(expires_at and expires_at > now)


def _status_counts(views):
    states = ("complete", "pending", "running", "failed", "interrupted", "blocked", "audit-error")
    counts = {state.replace("-", "_"): 0 for state in states}
    for view in views:
        counts[view["state"].replace("-", "_")] += 1
    counts["total"] = len(views)
    return counts


def get_migration_status(
    *,
    datastore: Client | None = None,
    catalog: Sequence[MigrationDefinition] = MIGRATION_CATALOG,
    now: Callable[[], datetime] | None = None,
) -> MigrationStatus:
    """Return catalog-wide migration status from durable ``site`` records."""

    catalog = validate_catalog(catalog)
    datastore = datastore or DATA.datastore
    now_value = _utc((now or (lambda: datetime.now(UTC)))())
    views, control = _load_views(datastore, catalog)
    _link_saved_file_failures(datastore, views)
    lease_active = control is not None and _active_lease(control, now_value)
    active_id = control.get("active_migration_id") if control is not None and lease_active else None

    for view in views:
        if view["state"] == "running":
            owns_lease = control is not None and lease_active and view.get("active_run_id") == control.get("run_id")
            if not owns_lease:
                view["state"] = "interrupted"
        if active_id == view["id"] and view["state"] == "pending":
            view["state"] = "running"

    blocker = None
    for view in views:
        if blocker and view["state"] == "pending":
            view["state"] = "blocked"
            view["blocked_by"] = blocker
        if view["state"] in {"failed", "interrupted", "audit-error"} and not blocker:
            blocker = view["id"]

    counts = _status_counts(views)
    if counts["audit_error"]:
        status = "audit-error"
    elif lease_active or counts["running"]:
        status = "running"
    elif counts["failed"] or counts["interrupted"]:
        status = "failed"
    elif counts["pending"] or counts["blocked"]:
        status = "pending"
    else:
        status = "current"
    return {
        "status": status,
        "current_version": getattr(CONFIG, "VERSION", None),
        "updates_available": status != "current",
        "cache_refresh_allowed": status == "current",
        "counts": counts,
        "active_run_id": control.get("run_id") if control is not None and lease_active else None,
        "migrations": views,
    }


def _claim_lease(datastore, run_id, now):
    key = _control_key(datastore)

    def claim(transaction):
        record = _transaction_get(datastore, key, transaction)
        if record and _active_lease(record, now) and record.get("run_id") != run_id:
            return False
        if not record:
            record = datastore.entity(key=key)
        record.update(
            {
                "ledger_schema": LEDGER_SCHEMA_VERSION,
                "run_id": run_id,
                "active_migration_id": None,
                "started_at": _iso(now),
                "heartbeat_at": _iso(now),
                "lease_expires_at": _iso(now + timedelta(seconds=MIGRATION_LEASE_SECONDS)),
            }
        )
        _transaction_put(datastore, transaction, record)
        return True

    return _run_transaction(datastore, claim)


def _renew_lease(datastore, run_id, migration_id, now):
    key = _control_key(datastore)

    def renew(transaction):
        record = _transaction_get(datastore, key, transaction)
        if not record or record.get("run_id") != run_id:
            raise MigrationLeaseLost("migration execution lease was lost")
        record.update(
            {
                "active_migration_id": migration_id,
                "heartbeat_at": _iso(now),
                "lease_expires_at": _iso(now + timedelta(seconds=MIGRATION_LEASE_SECONDS)),
            }
        )
        _transaction_put(datastore, transaction, record)

    _run_transaction(datastore, renew)


def _release_lease(datastore, run_id, now):
    key = _control_key(datastore)

    def release(transaction):
        record = _transaction_get(datastore, key, transaction)
        if not record or record.get("run_id") != run_id:
            return
        record.update(
            {
                "run_id": None,
                "active_migration_id": None,
                "heartbeat_at": _iso(now),
                "lease_expires_at": None,
            }
        )
        _transaction_put(datastore, transaction, record)

    _run_transaction(datastore, release)


def _status_entity(datastore, definition, record=None):
    if record:
        return record
    return datastore.entity(
        key=_migration_key(datastore, definition.id),
        exclude_from_indexes=("attempts",),
    )


def _set_identity(record, definition):
    record.update(
        {
            "ledger_schema": LEDGER_SCHEMA_VERSION,
            "migration_id": definition.id,
            "sequence": definition.sequence,
            "introduced_in": definition.introduced_in,
            "label": definition.label,
        }
    )


def _interrupted_attempt(record, finished_at):
    return {
        "run_id": record.get("active_run_id"),
        "started_at": record.get("active_started_at"),
        "finished_at": _iso(finished_at),
        "version": record.get("active_version"),
        "build_id": record.get("active_build_id"),
        "status": "interrupted",
        "totals": {key: 0 for key in ("examined", "changed", "repaired", "skipped", "failed")},
        "repairs": [],
        "errors": [{"key": "runner", "message": "Previous migration attempt was interrupted"}],
    }


def _start_migration(datastore, definition, run_id, started_at):
    key = _migration_key(datastore, definition.id)
    record = datastore.get(key)
    record = _status_entity(datastore, definition, record)
    attempts = _attempts(record)
    if record.get("state") == "running" and record.get("active_run_id") != run_id:
        attempts.append(_interrupted_attempt(record, started_at))
    _set_identity(record, definition)
    record.update(
        {
            "state": "running",
            "attempts": json.dumps(attempts[-MAX_RECORDED_ATTEMPTS:]),
            "active_run_id": run_id,
            "active_started_at": _iso(started_at),
            "active_version": getattr(CONFIG, "VERSION", None),
            "active_build_id": getattr(CONFIG, "BUILD_ID", None),
        }
    )
    datastore.put(record)


def _attempt(definition, result, run_id, started_at, finished_at):
    totals = _totals((result,))
    return {
        "run_id": run_id,
        "started_at": _iso(started_at),
        "finished_at": _iso(finished_at),
        "version": getattr(CONFIG, "VERSION", None),
        "build_id": getattr(CONFIG, "BUILD_ID", None),
        "status": "complete" if totals["failed"] == 0 else "failed",
        "totals": totals,
        "repairs": deepcopy(result.get("repairs", []))[:MAX_RECORDED_REPAIRS],
        "errors": deepcopy(result.get("errors", []))[:MAX_RECORDED_ERRORS],
    }


def _finish_migration(datastore, definition, attempt):
    key = _migration_key(datastore, definition.id)
    record = _status_entity(datastore, definition, datastore.get(key))
    attempts = _attempts(record)
    attempts.append(attempt)
    _set_identity(record, definition)
    complete = attempt["status"] == "complete"
    record.update(
        {
            "state": attempt["status"],
            "attempts": json.dumps(attempts[-MAX_RECORDED_ATTEMPTS:]),
            "active_run_id": None,
            "active_started_at": None,
            "active_version": None,
            "active_build_id": None,
        }
    )
    if complete:
        record.update(
            {
                "completion_source": "runner",
                "completed_at": attempt["finished_at"],
                "completed_version": attempt["version"],
                "completed_build_id": attempt["build_id"],
            }
        )
    datastore.put(record)


def _persist_projected_view(datastore, definition, view):
    key = _migration_key(datastore, definition.id)
    if datastore.get(key):
        return
    record = _status_entity(datastore, definition)
    _set_identity(record, definition)
    record.update(
        {
            "state": view["state"],
            "attempts": json.dumps(view["attempts"][-MAX_RECORDED_ATTEMPTS:]),
            "completion_source": view.get("source"),
            "completed_at": view.get("completed_at"),
            "completed_version": view.get("completed_version"),
            "completed_build_id": view.get("completed_build_id"),
        }
    )
    datastore.put(record)


def _totals(results):
    return {
        key: sum(result.get(key, 0) for result in results)
        for key in ("examined", "changed", "repaired", "skipped", "failed")
    }


def run_data_migrations(
    *,
    query_factory: Callable[[KINDS], Query] | None = None,
    writer: Callable[[Sequence[DatastoreEntity]], object] | None = None,
    datastore: Client | None = None,
    now: Callable[[], datetime] | None = None,
    run_id_factory: Callable[[], str] | None = None,
    catalog: Sequence[MigrationDefinition] = MIGRATION_CATALOG,
) -> MigrationStatus:
    """Run incomplete catalog entries in order and checkpoint each result."""

    catalog = validate_catalog(catalog)
    datastore = datastore or DATA.datastore
    now = now or (lambda: datetime.now(UTC))
    run_id_factory = run_id_factory or (lambda: str(uuid4()))
    initial = get_migration_status(datastore=datastore, catalog=catalog, now=now)
    if initial["status"] in {"current", "audit-error"}:
        return initial

    run_id = run_id_factory()
    claimed_at = _utc(now())
    if not _claim_lease(datastore, run_id, claimed_at):
        return get_migration_status(datastore=datastore, catalog=catalog, now=now)

    active_id: list[str | None] = [None]

    def heartbeat():
        _renew_lease(datastore, run_id, active_id[0], _utc(now()))

    context = MigrationContext(
        query_factory or Query,
        writer or utility.save_raw,
        datastore,
        heartbeat,
    )
    try:
        initial_by_id = {item["id"]: item for item in initial["migrations"]}
        for definition in catalog:
            view = initial_by_id[definition.id]
            if view.get("source") == "legacy-audit" and view["state"] in {"complete", "failed"}:
                _persist_projected_view(datastore, definition, view)
            if view["state"] == "complete":
                continue

            active_id[0] = definition.id
            heartbeat()
            started_at = _utc(now())
            _start_migration(datastore, definition, run_id, started_at)
            try:
                result = definition.runner(context)
                if result.get("id") != definition.id:
                    raise ValueError(
                        f"migration runner returned {result.get('id')!r}; expected {definition.id!r}"
                    )
            except MigrationLeaseLost:
                raise
            except Exception as error:
                result = _result(definition.id, definition.label)
                _append_error(result, "runner", error)
            finished_at = _utc(now())
            attempt = _attempt(definition, result, run_id, started_at, finished_at)
            _finish_migration(datastore, definition, attempt)
            if attempt["status"] == "failed":
                break
        active_id[0] = None
    except MigrationLeaseLost:
        pass
    finally:
        _release_lease(datastore, run_id, _utc(now()))
    return get_migration_status(datastore=datastore, catalog=catalog, now=now)


def initialize_fresh_install(
    fresh_install: bool,
    *,
    datastore: Client | None = None,
    catalog: Sequence[MigrationDefinition] = MIGRATION_CATALOG,
    now: Callable[[], datetime] | None = None,
) -> bool:
    """Baseline bundled migrations only when startup created a new database."""

    if not fresh_install:
        return False
    catalog = validate_catalog(catalog)
    datastore = datastore or DATA.datastore
    completed_at = _utc((now or (lambda: datetime.now(UTC)))())
    for definition in catalog:
        key = _migration_key(datastore, definition.id)

        def baseline(transaction, *, definition=definition, key=key):
            record = _transaction_get(datastore, key, transaction)
            if record:
                return
            record = _status_entity(datastore, definition)
            _set_identity(record, definition)
            record.update(
                {
                    "state": "complete",
                    "attempts": "[]",
                    "completion_source": "fresh-install",
                    "completed_at": _iso(completed_at),
                    "completed_version": getattr(CONFIG, "VERSION", None),
                    "completed_build_id": getattr(CONFIG, "BUILD_ID", None),
                }
            )
            _transaction_put(datastore, transaction, record)
        _run_transaction(datastore, baseline)
    return True


__all__ = [
    "MIGRATION_CATALOG",
    "MigrationChange",
    "MigrationContext",
    "MigrationDataError",
    "MigrationDefinition",
    "canonicalize_form_schema_record",
    "get_migration_status",
    "initialize_fresh_install",
    "run_data_migrations",
    "scan_kind",
    "validate_catalog",
]
