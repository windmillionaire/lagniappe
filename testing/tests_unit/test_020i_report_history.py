"""Report-history deletion scope, cleanup, and partial failure behavior."""

from types import SimpleNamespace

from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai import report_history
from testing.utility.ai_report_fakes import _patch_fake_keys, _test_user


def test_report_delete_preserves_referenced_files_and_fences_cleanup(monkeypatch):
    orphan = SimpleNamespace(has_references=False, db={})
    attached = SimpleNamespace(has_references=True)
    shared_evidence = SimpleNamespace(
        has_references=False,
        db={"report_refs": ["current-report", "other-report"]},
    )
    report = SimpleNamespace(
        available=True,
        origin="web",
        status="complete",
        deferred_job=None,
        input_files=[orphan, attached, shared_evidence],
        upload_manifest=[{"token": "upload"}],
        db={"status": "complete"},
        urlsafe_key="current-report",
    )
    effects = []
    monkeypatch.setattr(
        report_history.DeferredJobs, "cancel", lambda job: effects.append("cancel")
    )
    monkeypatch.setattr(
        report_history.report_uploads,
        "cleanup_report_upload_manifest",
        lambda report: effects.append("uploads"),
    )
    monkeypatch.setattr(Entities, "delete", lambda *entities: effects.append(entities))
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda reference, **_kwargs: object() if reference == "other-report" else None,
    )

    for outcome in ("busy", "stale", "missing", "committed"):
        effects.clear()

        def commit(current, snapshot, *entities, outcome=outcome):
            assert snapshot == {"status": "complete"}
            assert entities == (report, orphan)
            effects.append("fence")
            return outcome

        monkeypatch.setattr(
            report_history.external_operations, "delete_plan_if_idle", commit
        )
        assert report_history.delete_report_record(report) == outcome
        assert effects == (
            ["fence", "cancel", "uploads"] if outcome == "committed" else ["fence"]
        )

    # The first correction can link after a plain native deletion was loaded.
    # A stale source snapshot must retain both the report and its evidence.
    effects.clear()

    def concurrent_correction(current, snapshot, *entities):
        current.db["correction_children"] = ["new-correction"]
        assert snapshot == {"status": "complete"}
        assert snapshot != current.db
        effects.append("fence")
        return "stale"

    monkeypatch.setattr(
        report_history.external_operations, "delete_plan_if_idle", concurrent_correction
    )
    assert report_history.delete_report_record(report) == "stale"
    assert effects == ["fence"]

    report.origin = "api"
    report.deferred_job = {"key": "active-job"}
    effects.clear()
    assert report_history.delete_report_record(report) == "busy"
    assert effects == []


def test_bulk_delete_scopes_ownership_state_snapshot_and_partial_failures(monkeypatch):
    _patch_fake_keys(monkeypatch)
    owner, other = _test_user("history-owner"), _test_user("history-other")

    def report(tool="create", status="complete", user=owner, **extra):
        return Entities.REPORT.create(
            {"user": user, "status": status, "proposal": {"summary": "Saved", "actions": [] if tool == "ask" else [{"type": "needs_review", "data": {}}]}, **extra}
        )

    rows = {
        "web": report(),
        "email": report("organize", origin="email"),
        "ask": report("ask"),
        "foreign": report(user=other),
        "ready": report(status="ready"),
        "failed": report(status="failed"),
        "undoing": report(status="undoing"),
        "undone": report(status="undone"),
        "pending": report(pending=True),
        "busy": report(origin="api"),
        "broken": report(),
        "after-snapshot": report(),
    }
    deleted, touched, errors = [], [], []
    monkeypatch.setattr(Entities, "fetch_one", lambda key, **kwargs: rows.get(key))
    monkeypatch.setattr(Entities, "touch", lambda user: touched.append(user))
    monkeypatch.setattr(
        report_history.exceptions,
        "capture",
        lambda error, **kwargs: errors.append(error),
    )

    def delete(item):
        if item is rows["broken"]:
            raise RuntimeError("storage unavailable")
        if item is rows["busy"]:
            return "busy"
        deleted.append(item)
        return "committed"

    monkeypatch.setattr(report_history, "delete_report_record", delete)
    keys = [
        "broken",
        "web",
        "web",
        "email",
        "ask",
        "foreign",
        "ready",
        "failed",
        "undoing",
        "undone",
        "pending",
        "busy",
        "missing",
    ]
    result = report_history.delete_executed_reports(owner, keys)
    assert result == {
        "deleted": ["web", "email"],
        "skipped": [
            "ask",
            "foreign",
            "ready",
            "failed",
            "undoing",
            "undone",
            "pending",
            "busy",
            "missing",
        ],
        "failed": ["broken"],
    }
    assert deleted == [rows["web"], rows["email"]]
    assert touched == [owner]
    assert len(errors) == 1
    assert report_history.delete_executed_reports(owner, []) == {
        "deleted": [],
        "skipped": [],
        "failed": [],
    }
    assert touched == [owner]


def test_delete_reports_for_tab_enforces_tab_snapshot_and_in_progress_guards(
    monkeypatch,
):
    from datetime import UTC, datetime, timedelta

    _patch_fake_keys(monkeypatch)
    owner, other = _test_user("tab-owner"), _test_user("tab-other")
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    before = t0 + timedelta(minutes=1)
    after = t0 + timedelta(minutes=5)

    def make_report(
        *,
        tool="create",
        status="ready",
        user=owner,
        created=t0,
        modified=t0,
        pending=False,
        available=True,
        origin="web",
        deferred_job=None,
    ):
        proposal = (
            {"summary": "Answer", "actions": []}
            if tool == "answer"
            else {"summary": "Plan", "actions": [{"type": "needs_review", "data": {}}]}
        )
        rep = Entities.REPORT.create(
            {
                "user": user,
                "status": status,
                "pending": pending,
                "origin": origin,
                "deferred_job": deferred_job,
                "proposal": proposal,
            }
        )
        rep.created = created
        rep.modified = modified
        if not available:
            monkeypatch.setattr(type(rep), "available", property(lambda self: self is not rep))
        return rep

    ready = make_report(status="ready")
    failed = make_report(status="failed")
    pending = make_report(status="pending", pending=True)
    revising = make_report(status="revising")
    running = make_report(status="running")
    undoing = make_report(status="undoing")
    api_busy = make_report(status="ready", origin="api", deferred_job={"key": "j1"})
    post_snap = make_report(status="ready", created=after, modified=after)
    visible_post = make_report(status="ready", created=after, modified=after)
    executed = make_report(status="complete")
    answer_done = make_report(tool="answer", status="complete")
    answer_pending = make_report(tool="answer", status="pending", pending=True)
    foreign = make_report(status="ready", user=other)

    all_rows = [
        ready,
        failed,
        pending,
        revising,
        running,
        undoing,
        api_busy,
        post_snap,
        visible_post,
        executed,
        answer_done,
        answer_pending,
        foreign,
    ]
    deleted_batches: list[list[object]] = []

    monkeypatch.setattr(
        report_history,
        "_scan_all_user_reports",
        lambda _user, *, include_automation_reviews: list(all_rows),
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda _report: False,
    )
    monkeypatch.setattr(
        report_history,
        "delete_reports_batch",
        lambda reports, *, user=None, **_kw: deleted_batches.append(list(reports))
        or {
            "deleted": [r.urlsafe_key for r in reports],
            "skipped": [],
            "failed": [],
        },
    )

    active_res = report_history.delete_reports_for_tab(
        owner, "active", before=before, visible_keys=[visible_post.urlsafe_key]
    )
    assert set(active_res["deleted"]) == {
        ready.urlsafe_key,
        failed.urlsafe_key,
        visible_post.urlsafe_key,
    }
    assert active_res["skipped_in_progress"] == 5  # pending, revising, running, undoing, api_busy
    assert post_snap.urlsafe_key not in active_res["deleted"]
    assert executed.urlsafe_key not in active_res["deleted"]
    assert foreign.urlsafe_key not in active_res["deleted"]

    executed_res = report_history.delete_reports_for_tab(owner, "executed", before=before)
    assert executed_res["deleted"] == [executed.urlsafe_key]
    assert executed_res["skipped_in_progress"] == 0

    answers_res = report_history.delete_reports_for_tab(owner, "answers", before=before)
    assert answers_res["deleted"] == [answer_done.urlsafe_key]
    assert answers_res["skipped_in_progress"] == 1


def test_delete_reports_batch_aggregates_refs_blobs_post_commit_and_automation_refresh(
    monkeypatch,
):
    from lagniappe.core.definitions import (
        MutationEffect,
        MutationEffectType,
        MutationOperation,
        MutationPhase,
        MutationPlan,
    )
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.database.utility import ExactEntityState

    _patch_fake_keys(monkeypatch)
    owner = _test_user("batch-owner")
    auto_key = "auto-key-1"

    rep1 = Entities.REPORT.create(
        {
            "user": owner,
            "status": "ready",
            "origin": "automation",
            "automation_manifest": {"automation_key": auto_key},
            "proposal": {"summary": "R1", "actions": [{"type": "needs_review", "data": {}}]},
        }
    )
    rep2 = Entities.REPORT.create(
        {
            "user": owner,
            "status": "ready",
            "origin": "automation",
            "automation_manifest": {"automation_key": auto_key},
            "proposal": {"summary": "R2", "actions": [{"type": "needs_review", "data": {}}]},
        }
    )
    shared_in_batch = Entities.FILE(testing=True)
    shared_in_batch._key = "file-shared-batch"
    shared_in_batch.db.update({"type": "file", "report_refs": [rep1.urlsafe_key, rep2.urlsafe_key]})
    shared_outside = Entities.FILE(testing=True)
    shared_outside._key = "file-shared-outside"
    shared_outside.db.update({"type": "file", "report_refs": [rep1.urlsafe_key, "survivor-report"]})
    rep1.properties.input_files._value = [shared_in_batch, shared_outside]
    rep2.properties.input_files._value = [shared_in_batch]
    rep1.upload_manifest = [
        {"token": "signed-u1", "path": "temp/u1.png", "generation": 7}
    ]
    monkeypatch.setattr(
        report_history.storage_assets,
        "load_direct_upload_token",
        lambda token, **_kw: {"path": "temp/u1.png", "visibility": "private"}
        if token == "signed-u1"
        else None,
    )

    automation = Entities.AUTOMATION(testing=True)
    automation._key = auto_key
    automation.last_report_key = rep1.urlsafe_key
    automation.last_status = "needs_review"

    fetch_calls: list[tuple[object, ...]] = []
    commit_entities: list[tuple[object, ...]] = []
    orphan_deletes: list[tuple[list[object], list[tuple[object, object]]]] = []
    post_commit_plans: list[MutationPlan] = []
    blob_calls: list[tuple[list[str], list[str], list[dict[str, object]]]] = []
    refreshed: list[tuple[object, set[str]]] = []

    live_files = {
        shared_in_batch.key: shared_in_batch,
        shared_outside.key: shared_outside,
    }

    def fake_fetch(*keys, **_kw):
        fetch_calls.append(keys)
        results = []
        for k in keys:
            if k in live_files:
                results.append(live_files[k])
            elif k == "survivor-report":
                results.append(SimpleNamespace(urlsafe_key="survivor-report"))
            elif k == auto_key:
                results.append(automation)
        return results

    def fake_commit(current, _snapshot, *entities):
        commit_entities.append(entities)
        plan = MutationPlan(
            MutationOperation.DELETE,
            effects=[
                MutationEffect(
                    MutationEffectType.CACHE_DELETE,
                    MutationPhase.POST_COMMIT,
                    entity=current,
                ),
                MutationEffect(
                    MutationEffectType.BLOB_DELETE,
                    MutationPhase.POST_COMMIT,
                    path=f"files/{current.urlsafe_key}.bin",
                    visibility="private",
                ),
            ],
        )
        return "committed", plan

    def fake_plan_mutation(operation, *entities):
        assert operation is MutationOperation.DELETE
        return MutationPlan(
            MutationOperation.DELETE,
            effects=[
                MutationEffect(
                    MutationEffectType.DELETE,
                    MutationPhase.DURABLE,
                    entity=entities[0],
                ),
                MutationEffect(
                    MutationEffectType.BLOB_DELETE,
                    MutationPhase.POST_COMMIT,
                    path=f"files/{entities[0].key}.bin",
                    visibility="private",
                ),
            ],
        )

    def fake_save_mutations(_writes, *, guards=None, deletes=()):
        orphan_deletes.append((list(deletes), list(guards or ())))

    monkeypatch.setattr(Entities, "fetch", fake_fetch)
    monkeypatch.setattr(Entities, "touch", lambda _u: None)
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda _r: False,
    )
    monkeypatch.setattr(
        report_history.external_operations, "commit_plan_delete_if_idle", fake_commit
    )
    monkeypatch.setattr(report_history, "plan_mutation", fake_plan_mutation)
    monkeypatch.setattr(report_history, "prepare_durable_writes", lambda _plan: [])
    monkeypatch.setattr(report_history, "consume_mutation_intents", lambda _plan: None)
    monkeypatch.setattr(
        report_history.database_utility, "save_mutations", fake_save_mutations
    )
    monkeypatch.setattr(
        report_history,
        "execute_post_commit",
        lambda plan: post_commit_plans.append(plan),
    )
    monkeypatch.setattr(
        report_history.database_utility,
        "delete_blobs",
        lambda priv, pub, *, generation_deletes=(): blob_calls.append(
            (list(priv), list(pub), list(generation_deletes))
        ),
    )
    monkeypatch.setattr(
        automation_runner,
        "refresh_automation_summary",
        lambda auto, *, exclude_keys=(): refreshed.append((auto, set(exclude_keys))),
    )

    result = report_history.delete_reports_batch([rep1, rep2], user=owner)

    assert result == {"deleted": [rep1.urlsafe_key, rep2.urlsafe_key], "skipped": [], "failed": []}
    # Phase 1 deletes reports only without touching shared evidence files.
    assert commit_entities == [(rep1,), (rep2,)]
    # Phase 2 fetches deduplicated candidate files once, verifies live report_refs once, then automations once.
    assert fetch_calls == [
        (shared_in_batch.key, shared_outside.key),
        (rep1.urlsafe_key, rep2.urlsafe_key, "survivor-report"),
        (auto_key,),
    ]
    # shared_in_batch is deleted once with an ExactEntityState guard; shared_outside is preserved.
    assert len(orphan_deletes) == 1
    deleted_files, guards = orphan_deletes[0]
    assert deleted_files == [shared_in_batch]
    assert len(guards) == 1
    assert guards[0][0] == shared_in_batch.key
    assert isinstance(guards[0][1], ExactEntityState)
    assert guards[0][1]["report_refs"] == [rep1.urlsafe_key, rep2.urlsafe_key]
    # Post-commit non-blob effects and blob deletes are each flushed once without duplicate orphan blob deletes.
    assert len(post_commit_plans) == 1
    assert len(post_commit_plans[0].effects) == 2
    assert len(blob_calls) == 1
    priv, pub, gens = blob_calls[0]
    assert set(priv) == {
        f"files/{rep1.urlsafe_key}.bin",
        f"files/{rep2.urlsafe_key}.bin",
        f"files/{shared_in_batch.key}.bin",
    }
    assert len(priv) == 3
    assert pub == []
    assert gens == [{"path": "temp/u1.png", "visibility": "private", "generation": 7}]
    # Affected parent Automation summary refreshed once with both deleted keys excluded.
    assert refreshed == [(automation, {rep1.urlsafe_key, rep2.urlsafe_key})]


def test_delete_reports_batch_preserves_shared_evidence_on_skip_failure_and_race(
    monkeypatch,
):
    from lagniappe.core import exceptions
    from lagniappe.core.definitions import (
        MutationEffect,
        MutationEffectType,
        MutationOperation,
        MutationPhase,
        MutationPlan,
    )

    _patch_fake_keys(monkeypatch)
    owner = _test_user("safe-owner")

    def make_report(name):
        return Entities.REPORT.create(
            {
                "user": owner,
                "name": name,
                "status": "complete",
                "proposal": {"summary": name, "actions": [{"type": "needs_review", "data": {}}]},
            }
        )

    rep1 = make_report("R1")
    rep2 = make_report("R2")
    shared = Entities.FILE(testing=True)
    shared._key = "file-shared-guarded"
    shared.db.update({"type": "file", "report_refs": [rep1.urlsafe_key, rep2.urlsafe_key]})
    rep1.properties.input_files._value = [shared]
    rep2.properties.input_files._value = [shared]

    deleted_orphans = []
    blob_calls = []
    monkeypatch.setattr(Entities, "touch", lambda _u: None)
    monkeypatch.setattr(report_history, "execute_post_commit", lambda _plan: None)
    monkeypatch.setattr(
        report_history.database_utility,
        "delete_blobs",
        lambda priv, pub, *, generation_deletes=(): blob_calls.append(list(priv)),
    )
    monkeypatch.setattr(
        report_history.external_operations,
        "commit_plan_delete_if_idle",
        lambda current, _snap, *_entities: (
            "committed",
            MutationPlan(MutationOperation.DELETE, effects=[]),
        ),
    )
    monkeypatch.setattr(
        report_history,
        "plan_mutation",
        lambda _op, entity: MutationPlan(
            MutationOperation.DELETE,
            effects=[
                MutationEffect(MutationEffectType.DELETE, MutationPhase.DURABLE, entity=entity),
                MutationEffect(
                    MutationEffectType.BLOB_DELETE,
                    MutationPhase.POST_COMMIT,
                    path=f"files/{entity.key}.bin",
                    visibility="private",
                ),
            ],
        ),
    )
    monkeypatch.setattr(report_history, "prepare_durable_writes", lambda _plan: [])
    monkeypatch.setattr(report_history, "consume_mutation_intents", lambda _plan: None)
    monkeypatch.setattr(
        report_history.database_utility,
        "save_mutations",
        lambda _writes, *, guards=None, deletes=(): deleted_orphans.extend(deletes),
    )

    # Case 1: migration_pending sibling is skipped by Phase 1 and by delete_executed_reports.
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda r: r is rep2,
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, **_kw: [
            item
            for item in (shared, rep2)
            if item.key in keys or getattr(item, "urlsafe_key", None) in keys
        ],
    )
    res_skip = report_history.delete_reports_batch([rep1, rep2], user=owner)
    assert res_skip == {"deleted": [rep1.urlsafe_key], "skipped": [rep2.urlsafe_key], "failed": []}
    assert deleted_orphans == []
    assert blob_calls == []

    # delete_executed_reports excludes migration-pending siblings before calling delete_reports_batch.
    captured_eligible = []
    monkeypatch.setattr(
        report_history,
        "_load_reports_by_keys",
        lambda _keys: {rep1.urlsafe_key: rep1, rep2.urlsafe_key: rep2},
    )
    orig_batch = report_history.delete_reports_batch
    monkeypatch.setattr(
        report_history,
        "delete_reports_batch",
        lambda reports, **_kw: captured_eligible.extend(reports)
        or {"deleted": [r.urlsafe_key for r in reports], "skipped": [], "failed": []},
    )
    exec_res = report_history.delete_executed_reports(owner, [rep1.urlsafe_key, rep2.urlsafe_key])
    assert captured_eligible == [rep1]
    assert exec_res == {"deleted": [rep1.urlsafe_key], "skipped": [rep2.urlsafe_key], "failed": []}
    monkeypatch.setattr(report_history, "delete_reports_batch", orig_batch)

    # Case 2: sibling raises exception -> shared evidence file stays untouched.
    monkeypatch.setattr(
        "lagniappe.core.tools.ai.reporting.schema_updates.migration_pending",
        lambda _r: False,
    )
    monkeypatch.setattr(
        report_history.exceptions, "capture", lambda _err, **_kw: None
    )

    def fail_on_rep2(current, _snap, *_entities):
        if current is rep2:
            raise RuntimeError("transient datastore error")
        return "committed", MutationPlan(MutationOperation.DELETE, effects=[])

    monkeypatch.setattr(
        report_history.external_operations, "commit_plan_delete_if_idle", fail_on_rep2
    )
    res_fail = report_history.delete_reports_batch([rep1, rep2], user=owner)
    assert res_fail == {"deleted": [rep1.urlsafe_key], "skipped": [], "failed": [rep2.urlsafe_key]}
    assert deleted_orphans == []

    # Case 3: concurrent save_correction triggers MutationConflict during Phase 2 -> orphan file preserved.
    monkeypatch.setattr(
        report_history.external_operations,
        "commit_plan_delete_if_idle",
        lambda current, _snap, *_entities: (
            "committed",
            MutationPlan(MutationOperation.DELETE, effects=[]),
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *keys, **_kw: [shared] if shared.key in keys else [],
    )
    monkeypatch.setattr(
        report_history.database_utility,
        "save_mutations",
        lambda _writes, *, guards=None, deletes=(): (_ for _ in ()).throw(
            exceptions.MutationConflict("report_refs changed")
        ),
    )
    res_race = report_history.delete_reports_batch([rep1, rep2], user=owner)
    assert res_race == {"deleted": [rep1.urlsafe_key, rep2.urlsafe_key], "skipped": [], "failed": []}
    assert deleted_orphans == []
    assert blob_calls == []


def test_prune_quiet_connector_reports_keeps_latest_n_per_key_and_preserves_failed_or_paused(
    monkeypatch,
):
    _patch_fake_keys(monkeypatch)
    owner = _test_user("connector-prune-owner")

    def make_report(status, *, cred_id="key-a", notify="on_failure", origin="api"):
        return Entities.REPORT.create(
            {
                "user": owner,
                "origin": origin,
                "status": status,
                "pending": False,
                "proposal": {
                    "summary": "Sync",
                    "actions": [{"id": "a1", "type": "create_task", "data": {}}],
                },
                "agent_manifest": {
                    "credential_id": cred_id,
                    "credential_name": "Toolbox sync",
                    "notify": notify,
                },
            }
        )

    # 25 succeeded quiet reports for key-a, plus failed, ready/paused, always-notify, and key-b.
    key_a_succeeded = [make_report("complete", cred_id="key-a") for _ in range(25)]
    key_a_failed = make_report("failed", cred_id="key-a")
    key_a_paused = make_report("ready", cred_id="key-a")
    key_a_noisy = make_report("complete", cred_id="key-a", notify="always")
    key_b_succeeded = [make_report("complete", cred_id="key-b") for _ in range(3)]
    all_reports = [
        *key_a_succeeded[:5],
        key_a_failed,
        key_a_paused,
        key_a_noisy,
        *key_b_succeeded,
        *key_a_succeeded[5:],
    ]

    monkeypatch.setattr(
        report_history.database_get,
        "ai_reports",
        lambda user, *, start_cursor=None, limit=100: SimpleNamespace(
            results=all_reports, next_cursor=None
        ),
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *items, request=None: [item for item in items if isinstance(item, Entities.REPORT)],
    )
    deleted = []
    touched = []
    monkeypatch.setattr(
        report_history,
        "delete_report_record",
        lambda rep: deleted.append(rep) or report_history.agent_api_store.PLAN_OPERATION_COMMITTED,
    )
    monkeypatch.setattr(Entities, "touch", lambda user: touched.append(user))

    pruned = report_history.prune_quiet_connector_reports(owner, "key-a", keep=20)
    assert pruned == 5
    assert deleted == key_a_succeeded[20:]
    assert key_a_failed not in deleted
    assert key_a_paused not in deleted
    assert key_a_noisy not in deleted
    assert all(rep not in deleted for rep in key_b_succeeded)
    assert touched == [owner]

