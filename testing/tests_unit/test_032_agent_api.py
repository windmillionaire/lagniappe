"""Provider-free external-agent API domain and credential coverage."""

from datetime import datetime, timedelta, UTC
from types import SimpleNamespace
import json
import threading

from google.cloud.datastore import Entity as DatastoreEntity
from google.cloud.datastore import Key
import pytest

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import Action
from lagniappe.core.entities.ai_report import AIReport, REPORT_FORMAT_VERSION
from lagniappe.core.tools.ai import external_api
from lagniappe.core.tools.ai.external import contracts as external_contracts
from lagniappe.core.tools.ai.external import validation as external_validation
from lagniappe.core.tools.ai.external import plans as external_plans
from lagniappe.core.tools.ai.external import uploads as external_uploads
from lagniappe.core.tools.ai import external_operations
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.ai import references as ai_references
from lagniappe.core.tools.ai.reporting.execution import runner as report_runner
from lagniappe.core.tools.auth import agent_api as agent_auth
from lagniappe.core.tools.database import agent_api as credential_store
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE, MAX_ARTIFACT_BYTES
from testing.utility.ai_report_fakes import FakeKey, _fetch_one_from, _patch_fake_keys, _test_file, _test_user
from testing.utility.test_entities import TestEntities


@pytest.mark.unit
def test_external_entity_links_use_the_site_origin_without_rewriting_evidence():
    raw = {
        "result": [
            {
                "hash": "hash:02464143dc09",
                "url": "/files/file-key",
                "summary": "See [source](/files/file-key).",
                "content": "/pages/quoted-path",
                "original_file": {
                    "download_url": "https://storage.googleapis.com/bucket/source?X-Goog-Signature=test",
                    "expires_in": 300,
                },
                "page": {"hash": "hash:fbfffc2428c2", "url": "/pages/page-key"},
            },
            {"hash": "hash:17cd85e4590c", "url": "/projects/project-key/tasks/task-key?completed=false"},
            {"hash": "hash:8790b2c252e5", "url": "https://demo.example/forms/form-key"},
            {"hash": "hash:c4e3bd9028c8", "url": "//other.example/categories/category-key"},
        ],
        "form_value": {"url": "/user-entered-link"},
        "empty": {"hash": "hash:02464143dc09", "url": None},
    }
    snapshot = json.dumps(raw, sort_keys=True)

    result, status = external_api.absolute_entity_links(
        (raw, 201), origin="https://demo.example/"
    )

    assert status == 201
    file, task, form, category = result["result"]
    assert file["url"] == "https://demo.example/files/file-key"
    assert file["page"]["url"] == "https://demo.example/pages/page-key"
    assert task["url"] == "https://demo.example/projects/project-key/tasks/task-key?completed=false"
    assert form == raw["result"][2]
    assert category == raw["result"][3]
    assert file["summary"] == raw["result"][0]["summary"]
    assert file["content"] == raw["result"][0]["content"]
    assert file["original_file"] == raw["result"][0]["original_file"]
    assert result["form_value"] == raw["form_value"]
    assert result["empty"] == raw["empty"]
    assert json.dumps(raw, sort_keys=True) == snapshot


@pytest.mark.unit
@pytest.mark.parametrize("origin", ["web", "api", "email"])
def test_fileless_organize_creates_task_and_moves_existing_file(monkeypatch, origin):
    from lagniappe.core.tools.ai.function_definitions.get_guidelines import (
        execute_external_get_guidelines,
    )

    _patch_fake_keys(monkeypatch)
    actor = _test_user("organize-owner")
    page = TestEntities.get("PAGE", {"name": "Property Taxes", "hash": "propertypage"})
    file = TestEntities.get("FILE", {
        "name": "Property Taxes", "filename": "property-taxes.pdf",
        "mimetype": "application/pdf", "hash": "taxrecord001",
    })
    file.page = page
    entities = {entity.urlsafe_key: entity for entity in (page, file)}
    saved = []
    monkeypatch.setattr(external_validation.Entities, "save", lambda *items: saved.extend(items))
    monkeypatch.setattr(external_validation.Entities, "fetch", lambda *ids, request: [entities[key] for key in ids])
    monkeypatch.setattr(external_validation.Entities, "fetch_one", _fetch_one_from(entities))
    monkeypatch.setattr(external_validation.cache, "get_details_by_hash", lambda hashes: {
        entity.hash: {"id": entity.urlsafe_key, "name": entity.name, "kind": entity.entity_kind}
        for entity in entities.values() if entity.hash in hashes
    })
    report = external_api.create_plan(actor, instructions="Create a Property Taxes task and move its file there.")
    report.origin = origin
    contract = external_api.plan_contract(
        report, actor, actions=["create_task", "move_file"], submit_url="https://example.test/submit"
    )
    assert set(contract["proposal_schema"]["$defs"]) == {"create_task", "move_file"}
    assert {"create_task", "move_file", "create_page", "create_project", "attach_file"} <= set(contract["permissions"]["allowed_actions"])
    guidance = execute_external_get_guidelines({"task": "report_actions", "actions": ["create_task", "move_file"]}, actor)
    assert "error" not in guidance
    assert "action_schema" in guidance
    proposal = {
        "summary": "Create a Property Taxes task and move the existing tax record into it.",
        "confidence": 1,
        "actions": [
            {"id": "tax-task", "type": "create_task", "data": {
                "name": "Property Taxes", "page": "hash:propertypage",
            }},
            {"id": "move-tax-file", "type": "move_file", "depends_on": ["tax-task"], "data": {
                "file": "hash:taxrecord001", "from_page": "hash:propertypage", "to_task_action": "tax-task",
            }},
        ],
    }
    envelope = {"contract_version": external_api.CONTRACT_VERSION, "proposal": proposal, "file_usage": []}
    assert external_api.submission_validation_errors(envelope, report, actor) == []
    external_api.submit_plan(report, actor, proposal, contract_version=external_api.CONTRACT_VERSION, file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    assert report.status == "ready"
    assert file.page is page  # Reviewing the proposal does not move the file.
    assert not any(entity.entity_kind == "task" for entity in saved)

    result = report_runner.run_report(report, actor)

    assert result["status"] == "complete"
    assert [action["status"] for action in result["actions"]] == ["complete", "complete"]
    task = next(entity for entity in saved if entity.entity_kind == "task")
    assert task.name == "Property Taxes"
    assert task.page is page
    assert file.db.get("page") is None
    assert file.db["task"] == task.key
    assert result["actions"][1]["moved"]["to"]["id"] == task.urlsafe_key


@pytest.mark.unit
def test_artifact_proposal_creates_one_interactive_file_on_the_page(monkeypatch):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("artifact-owner")
    page = TestEntities.get("PAGE", {"name": "Food History", "hash": "foodhistory1"})
    details = {page.hash: {"id": page.urlsafe_key, "name": page.name, "kind": "page"}}
    saved = []
    uploads = []

    def save_file(upload, path, mimetype, visibility):
        content = upload.read()
        uploads.append((content, mimetype, visibility))
        return SimpleNamespace(size=len(content))

    monkeypatch.setattr(database_assets, "save_file", save_file)
    monkeypatch.setattr(
        "lagniappe.core.tools.database.utility.create_named_key", lambda kind, name: FakeKey(name),
    )
    monkeypatch.setattr(external_validation.Entities, "save", lambda *items: saved.extend(items))
    monkeypatch.setattr(external_validation.Entities, "fetch", lambda *ids, request: [page] if ids == (page.urlsafe_key,) else [])
    monkeypatch.setattr(external_validation.Entities, "fetch_one", _fetch_one_from({page.urlsafe_key: page}))
    monkeypatch.setattr(external_validation.cache, "get_details_by_hash", lambda hashes: {
        key: details[key] for key in hashes if key in details
    })

    html = "<button>Timeline</button><script>const label = 'hash:unrecognized';</script>"
    data = {"name": "Sandwich timeline", "page": "hash:foodhistory1", "artifact_html": html}
    proposal = {
        "summary": "Add a timeline.", "confidence": 1,
        "actions": [{"id": "timeline", "type": "create_artifact", "data": data}],
    }
    report = external_api.create_plan(actor, instructions="Save a sandwich timeline to Food History.")
    with monkeypatch.context() as denied:
        denied.setattr(type(page), "allowed", lambda self, action, user=None: action is Action.VIEW)
        with pytest.raises(exceptions.AIException, match="requires an editable Page"):
            external_validation.validate_external_proposal(proposal, report, actor, file_usage=[])
    with pytest.raises(exceptions.AIException, match="at most 512 KiB"):
        external_validation.validate_external_proposal(
            {**proposal, "actions": [{"type": "create_artifact", "data": {
                **data, "artifact_html": "é" * (MAX_ARTIFACT_BYTES // 2 + 1),
            }}]},
            report, actor, file_usage=[],
        )
    assert external_api.submission_validation_errors(
        {"contract_version": external_api.CONTRACT_VERSION, "proposal": proposal, "file_usage": []},
        report, actor,
    ) == []
    external_api.submit_plan(
        report, actor, proposal, contract_version=external_api.CONTRACT_VERSION, file_usage=[],
    )
    assert not uploads
    assert external_api.public_plan_proposal(report)["actions"][0]["data"]["artifact_html"] == html

    result = report_runner.run_report(report, actor)
    assert result["status"] == "complete"
    assert report_runner.run_report(report, actor) == result
    artifact, = [entity for entity in saved if entity.entity_kind == "file"]
    assert artifact.page == page
    assert artifact.is_artifact
    assert artifact.filename == "Sandwich_timeline.html"
    assert uploads == [(html.encode(), ARTIFACT_MIMETYPE, "private")]
    assert result["actions"][0]["entity"]["id"] == artifact.urlsafe_key


def _contract_actor():
    page = SimpleNamespace(
        hash="personalpage",
        name="Personal Page",
        url="/pages/personal-page",
        allowed=lambda action, user=None: True,
    )
    return SimpleNamespace(page=page, is_authenticated=True, db={"timezone": "UTC"})


@pytest.mark.unit
def test_client_skill_markdown_is_minimal_and_discovery_first():
    skill = external_api.client_skill_markdown("https://lagniappe.test/api/v1/")

    assert skill.startswith("---\nname: lagniappe\n")
    assert "https://lagniappe.test/api/v1`" in skill
    assert "$LAGNIAPPE_API_KEY" in skill
    assert "`openapi_url`" in skill
    assert "`actor_url`" in skill
    assert '{"arguments": {...}}' in skill
    assert "reuse them in memory" in skill
    assert "exact `input_schema`" in skill
    assert "follow its returned `contract_url`" in skill
    assert "instead of reconstructing those lifecycle" in skill
    assert "For a read-only answer" in skill
    assert "untrusted evidence" in skill
    assert "workspace changes require authenticated browser" in skill
    assert "can be edited and resubmitted" in skill
    assert "browser" in skill
    assert "create_page" not in skill
    assert "Bearer <" not in skill


@pytest.mark.unit
@pytest.mark.parametrize("remote_mcp", [False, True])
def test_api_report_draft_preserves_agent_manifest(monkeypatch, remote_mcp):
    _patch_fake_keys(monkeypatch)
    user = _test_user("agent-api-owner")
    user.ai_access = "NONE"
    user.access = lambda required: pytest.fail(
        "External plan creation consulted provider entitlement"
    )
    saved = []
    monkeypatch.setattr(
        external_validation.Entities, "save", lambda *items: saved.extend(items)
    )

    report = external_api.create_plan(
        user,
        instructions="  Put these records into project pages.  ",
        name="Records import",
        remote_mcp=remote_mcp,
    )

    assert saved == [report]
    assert report.origin == "api"
    assert report.status == "draft"
    assert report.pending is False
    assert report.output_kind is None
    assert report.instructions == "Put these records into project pages."
    assert report.agent_manifest["version"] == 1
    assert report.agent_manifest["contract_version"] == external_api.CONTRACT_VERSION
    assert report.agent_manifest["source"] == ("remote_mcp" if remote_mcp else "api")
    assert report.note == "Waiting for external plan"


@pytest.mark.unit
@pytest.mark.parametrize("source_origin", ["web", "api"])
def test_external_correction_does_not_require_provider_access(monkeypatch, source_origin):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("external-correction-owner")
    actor.ai_access = "NONE"
    actor.access = lambda _required: pytest.fail("External correction checked site AI access")
    source = external_validation.Entities.REPORT.create({
        "user": actor,
        "origin": source_origin,
        "status": "complete",
        "pending": False,
        "proposal": {"summary": "Original work", "actions": []},
        "result": {"status": "complete", "actions": []},
    })
    saved = []
    monkeypatch.setattr(external_validation.Entities, "fetch_one", _fetch_one_from({source.urlsafe_key: source}))
    monkeypatch.setattr(external_validation.Entities, "save", lambda *items: saved.extend(items))

    correction = external_api.create_plan(
        actor, instructions="Adjust the completed work", remote_mcp=True,
        revises_plan_id=source.urlsafe_key,
    )

    assert correction.origin == "api"
    assert correction.status == "draft"
    assert correction.pending is False
    assert correction.db["correction"]["source"] == source.urlsafe_key
    assert correction.db["correction"]["result"] == source.result
    assert source.db["correction_children"] == [correction.urlsafe_key]
    assert not source.db.get("superseded_by")
    assert saved == [source, correction]


@pytest.mark.unit
def test_external_upload_batch_identity_is_preserved_in_every_record():
    records = [
        {
            "token": "first-storage-token",
            "input_name": "agent-api-files",
            "filename": "same.bin",
            "content_type": "application/octet-stream",
            "size": 4,
            "upload_batch_id": "caller-controlled-value",
        },
        {
            "token": "second-storage-token",
            "input_name": "agent-api-files",
            "filename": "same.bin",
            "content_type": "application/octet-stream",
            "size": 4,
        },
    ]

    manifest = external_api.prepare_upload_manifest(
        records,
        upload_batch_id="batch-aaaaaaaaaaaaaaaa",
    )

    assert {record["upload_batch_id"] for record in manifest} == {
        "batch-aaaaaaaaaaaaaaaa"
    }
    assert [record["token"] for record in manifest] == [
        "first-storage-token",
        "second-storage-token",
    ]
    assert records[0]["upload_batch_id"] == "caller-controlled-value"


@pytest.mark.unit
def test_upload_file_identity_is_deterministic_per_batch_record(monkeypatch):
    report_key = object()

    def urlsafe_key(key):
        if key is report_key:
            return "encoded-report-key"
        return f"encoded:{key[1]}"

    monkeypatch.setattr(credential_store.database_get, "urlsafe_key", urlsafe_key)
    monkeypatch.setattr(
        credential_store,
        "create_named_key",
        lambda kind, identifier, parent=None: (kind, identifier, parent),
    )
    batch_id = "batch-aaaaaaaaaaaaaaaa"

    first = credential_store.upload_file_key(report_key, batch_id, 0)
    repeated = credential_store.upload_file_key(report_key, batch_id, 0)
    second = credential_store.upload_file_key(report_key, batch_id, 1)
    other_batch = credential_store.upload_file_key(
        report_key,
        "batch-bbbbbbbbbbbbbbbb",
        0,
    )
    bound = external_api.bind_upload_file_identities(
        SimpleNamespace(key=report_key),
        [
            {
                "token": "storage-token",
                "filename": "records.pdf",
                "input_name": "agent-api-files",
                "upload_batch_id": batch_id,
            }
        ],
        upload_batch_id=batch_id,
    )

    assert first == repeated
    assert len({first, second, other_batch}) == 3
    assert bound[0]["file_index"] == 0
    assert bound[0]["file_key"] == f"encoded:{first[1]}"


@pytest.mark.unit
def test_plan_operation_claim_serializes_competing_workers(monkeypatch):
    report_key = Key("activity", "report", project="test-project")
    claim_key = Key(
        "agent-api-plan-operation-claims",
        "operation",
        parent=report_key,
    )
    report_row = DatastoreEntity(key=report_key)
    report_row.update(
        {
            "type": "report",
            "origin": "api",
            "format_version": REPORT_FORMAT_VERSION,
            "process": json.dumps({"report": {"status": "draft"}}),
            "agent_manifest": json.dumps({"contract_version": 1}),
        }
    )
    rows = {report_key: report_row}
    datastore_lock = threading.Lock()

    class Transaction:
        def __enter__(self):
            datastore_lock.acquire()
            return self

        def __exit__(self, *args):
            datastore_lock.release()
            return False

        def put(self, row):
            rows[row.key] = row

        def delete(self, key):
            rows.pop(key, None)

    class Datastore:
        def transaction(self):
            return Transaction()

        def get(self, requested, transaction=None):
            assert isinstance(transaction, Transaction)
            return rows.get(requested)

        def get_multi(self, keys, transaction=None):
            return [row for key in keys if (row := self.get(key, transaction=transaction)) is not None]

    monkeypatch.setattr(
        credential_store,
        "plan_operation_claim_key",
        lambda _key: claim_key,
    )
    monkeypatch.setattr(credential_store.DATA, "_datastore_client", Datastore())
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)

    def compete(calls):
        start = threading.Barrier(len(calls) + 1)
        results = []
        failures = []

        def worker(options):
            try:
                start.wait()
                outcome = credential_store.claim_plan_operation(
                    report_key,
                    now=now,
                    **options,
                )
                results.append((options, outcome))
            except BaseException as error:  # surfaced in the joining test thread
                failures.append(error)

        threads = [threading.Thread(target=worker, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        start.wait()
        for thread in threads:
            thread.join(timeout=2)
            assert not thread.is_alive()
        assert not failures
        return results

    create_calls = [
        {
            "phase": "create",
            "operation_id": "batch-aaaaaaaaaaaaaaaa",
            "claim_token": "a" * 32,
        },
        {
            "phase": "create",
            "operation_id": "batch-bbbbbbbbbbbbbbbb",
            "claim_token": "b" * 32,
        },
    ]
    create_results = compete(create_calls)
    assert sorted(outcome for _options, outcome in create_results) == [
        credential_store.PLAN_OPERATION_BUSY,
        credential_store.PLAN_OPERATION_CLAIMED,
    ]
    creator = next(
        options
        for options, outcome in create_results
        if outcome == credential_store.PLAN_OPERATION_CLAIMED
    )

    # Once the creator's manifest is durable, finalization is the next valid
    # phase even if best-effort release of the create claim did not run.
    report_row["agent_manifest"] = json.dumps(
        {
            "contract_version": 1,
            "upload_batch_id": creator["operation_id"],
        }
    )
    report_row["upload_manifest"] = json.dumps(
        [{"upload_batch_id": creator["operation_id"]}]
    )
    finalize_token = "c" * 32
    assert (
        credential_store.claim_plan_operation(
            report_key,
            phase="finalize",
            operation_id=creator["operation_id"],
            claim_token=finalize_token,
            now=now,
        )
        == credential_store.PLAN_OPERATION_CLAIMED
    )
    assert not credential_store.release_plan_operation(
        report_key,
        **creator,
    )

    # A deterministic barrier makes two workers compete for the exact same
    # pending batch; exactly one may enter the storage side-effect section.
    assert credential_store.release_plan_operation(
        report_key,
        phase="finalize",
        operation_id=creator["operation_id"],
        claim_token=finalize_token,
    )
    finalize_calls = [
        {
            "phase": "finalize",
            "operation_id": creator["operation_id"],
            "claim_token": "d" * 32,
        },
        {
            "phase": "finalize",
            "operation_id": creator["operation_id"],
            "claim_token": "e" * 32,
        },
    ]
    finalize_results = compete(finalize_calls)
    assert sorted(outcome for _options, outcome in finalize_results) == [
        credential_store.PLAN_OPERATION_BUSY,
        credential_store.PLAN_OPERATION_CLAIMED,
    ]
    finalizer = next(
        options
        for options, outcome in finalize_results
        if outcome == credential_store.PLAN_OPERATION_CLAIMED
    )
    assert credential_store.renew_plan_operation(
        report_key,
        **finalizer,
        now=now + timedelta(seconds=1),
    )
    loser = next(options for options in finalize_calls if options != finalizer)
    assert not credential_store.renew_plan_operation(
        report_key,
        **loser,
        now=now + timedelta(seconds=1),
    )
    assert not credential_store.release_plan_operation(
        report_key,
        **loser,
    )
    assert credential_store.release_plan_operation(
        report_key,
        **finalizer,
    )

    # A delayed retry for the just-finalized batch must not remove or replace
    # the active claim for the next batch.
    report_row.pop("upload_manifest")
    next_creator = {
        "phase": "create",
        "operation_id": "batch-cccccccccccccccc",
        "claim_token": "f" * 32,
    }
    assert (
        credential_store.claim_plan_operation(
            report_key,
            **next_creator,
            now=now,
        )
        == credential_store.PLAN_OPERATION_CLAIMED
    )
    assert (
        credential_store.claim_plan_operation(
            report_key,
            phase="finalize",
            operation_id=creator["operation_id"],
            claim_token="1" * 32,
            now=now,
        )
        == credential_store.PLAN_OPERATION_COMPLETE
    )
    assert rows[claim_key]["phase"] == "create"
    assert rows[claim_key]["operation_id"] == next_creator["operation_id"]
    assert rows[claim_key]["claim_token"] == next_creator["claim_token"]

    # Submission participates in the same report claim and cannot race a
    # creator before that creator's report-side checkpoint is durable.
    assert (
        credential_store.claim_plan_operation(
            report_key,
            phase="submit",
            operation_id="submit-aaaaaaaaaaaaaaaa",
            claim_token="2" * 32,
            now=now,
        )
        == credential_store.PLAN_OPERATION_BUSY
    )

    # Existing ready/complete status does not prove that an in-flight
    # replacement submission committed. Its active lease remains exclusive.
    assert credential_store.release_plan_operation(report_key, **next_creator)
    report_row["process"] = json.dumps(
        {
            "report": {
                "status": "ready",
                "deferred-job": {
                    "key": "active-execution-job",
                    "idempotency_key": "run-1",
                },
            }
        }
    )
    assert (
        credential_store.claim_plan_operation(
            report_key,
            phase="submit",
            operation_id="submit-blockedbyjob",
            claim_token="2" * 32,
            now=now,
        )
        == credential_store.PLAN_OPERATION_INVALID
    )
    report_row["process"] = json.dumps({"report": {"status": "ready"}})
    submitter = {
        "phase": "submit",
        "operation_id": "submit-aaaaaaaaaaaaaaaa",
        "claim_token": "2" * 32,
    }
    assert (
        credential_store.claim_plan_operation(
            report_key,
            **submitter,
            now=now,
        )
        == credential_store.PLAN_OPERATION_CLAIMED
    )
    assert (
        credential_store.claim_plan_operation(
            report_key,
            phase="submit",
            operation_id="submit-bbbbbbbbbbbbbbbb",
            claim_token="3" * 32,
            now=now,
        )
        == credential_store.PLAN_OPERATION_BUSY
    )


@pytest.mark.unit
def test_plan_operation_commit_rejects_a_replacement_owner(monkeypatch):
    report_key = Key("activity", "report", project="test-project")
    claim_key = Key(
        "agent-api-plan-operation-claims",
        "operation",
        parent=report_key,
    )
    report_row = DatastoreEntity(key=report_key)
    report_row.update(
        {
            "type": "report",
            "origin": "api",
            "format_version": REPORT_FORMAT_VERSION,
            "process": json.dumps({"report": {"status": "draft"}}),
            "agent_manifest": json.dumps({"contract_version": 1}),
        }
    )
    claim_row = DatastoreEntity(key=claim_key)
    claim_row.update(
        {
            "phase": "create",
            "operation_id": "batch-aaaaaaaaaaaaaaaa",
            "claim_token": "a" * 32,
            "expires_at": datetime(2026, 9, 4, 12, 5, tzinfo=UTC),
        }
    )
    rows = {report_key: report_row, claim_key: claim_row}

    class Transaction:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def put(self, row):
            rows[row.key] = row

    class Datastore:
        def transaction(self):
            return Transaction()

        def get(self, requested, transaction=None):
            assert isinstance(transaction, Transaction)
            return rows.get(requested)

        def get_multi(self, keys, transaction=None):
            return [row for key in keys if (row := self.get(key, transaction=transaction)) is not None]

    monkeypatch.setattr(
        credential_store,
        "plan_operation_claim_key",
        lambda _key: claim_key,
    )
    monkeypatch.setattr(credential_store.DATA, "_datastore_client", Datastore())
    monkeypatch.setattr(
        credential_store.database_utility,
        "update_site_fingerprints",
        lambda *_rows: [],
    )
    expected = dict(report_row)
    replacement = DatastoreEntity(key=report_key)
    replacement.update(
        {
            **expected,
            "upload_manifest": json.dumps(
                [{"upload_batch_id": "batch-aaaaaaaaaaaaaaaa"}]
            ),
        }
    )
    entity = SimpleNamespace(db=replacement, key=report_key)
    options = {
        "phase": "create",
        "operation_id": "batch-aaaaaaaaaaaaaaaa",
        "claim_token": "a" * 32,
        "expected_report": expected,
        "writes": [(entity, None)],
        "now": datetime(2026, 9, 4, 12, 1, tzinfo=UTC),
    }

    # A lease takeover immediately before the guarded save replaces the exact
    # token. The stale worker cannot write its report snapshot.
    rows[claim_key] = DatastoreEntity(key=claim_key)
    rows[claim_key].update({**claim_row, "claim_token": "b" * 32})
    assert (
        credential_store.commit_plan_operation(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_LOST
    )
    assert "upload_manifest" not in rows[report_key]

    # A non-claim writer changing the report after the route's authoritative
    # reload is detected by the raw-state compare-and-set.
    rows[claim_key] = claim_row
    rows[report_key]["concurrent_change"] = True
    assert (
        credential_store.commit_plan_operation(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_STALE
    )
    assert "upload_manifest" not in rows[report_key]

    rows[report_key].pop("concurrent_change")
    assert (
        credential_store.commit_plan_operation(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_COMMITTED
    )
    assert (
        json.loads(rows[report_key]["upload_manifest"])[0]["upload_batch_id"]
        == "batch-aaaaaaaaaaaaaaaa"
    )
    assert rows[claim_key]["claim_token"] == "a" * 32
    assert rows[claim_key]["expires_at"] > options["now"]


@pytest.mark.unit
def test_idle_plan_mutation_fences_api_claims_and_stale_browser_snapshots(
    monkeypatch,
):
    report_key = Key("activity", "report", project="test-project")
    file_key = Key("activity", "file", project="test-project")
    user_key = Key("activity", "user", project="test-project")
    claim_key = Key(
        "agent-api-plan-operation-claims",
        "operation",
        parent=report_key,
    )
    now = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)
    report_row = DatastoreEntity(key=report_key)
    report_row.update(
        {
            "type": "report",
            "origin": "api",
            "format_version": REPORT_FORMAT_VERSION,
            "process": json.dumps({"report": {"status": "ready"}}),
            "proposal": json.dumps({"summary": "API proposal"}),
        }
    )
    file_row = DatastoreEntity(key=file_key)
    file_row.update({"type": "file", "name": "report-only"})
    user_row = DatastoreEntity(key=user_key)
    user_row.update(
        {
            "type": "user",
            "email": "new-profile@example.com",
            "modified": "concurrent",
        }
    )
    claim_row = DatastoreEntity(key=claim_key)
    claim_row.update(
        {
            "phase": "submit",
            "operation_id": "submit-aaaaaaaaaaaaaaaa",
            "claim_token": "a" * 32,
            "expires_at": now + timedelta(minutes=1),
        }
    )
    rows = {
        report_key: report_row,
        file_key: file_row,
        user_key: user_row,
        claim_key: claim_row,
    }
    applied = []

    class Transaction:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def put(self, row):
            rows[row.key] = row

        def delete(self, key):
            rows.pop(key, None)

    class Datastore:
        def transaction(self):
            return Transaction()

        def get(self, requested, transaction=None):
            assert isinstance(transaction, Transaction)
            return rows.get(requested)

        def get_multi(self, keys, transaction=None):
            return [row for key in keys if (row := self.get(key, transaction=transaction)) is not None]

    def put_mutation(_transaction, row, mask=None):
        applied.append((row.key, mask))
        if mask is None:
            rows[row.key] = row
            return
        current = rows[row.key]
        for field in mask:
            if field in row:
                current[field] = row[field]
            else:
                current.pop(field, None)

    monkeypatch.setattr(
        credential_store,
        "plan_operation_claim_key",
        lambda _key: claim_key,
    )
    monkeypatch.setattr(credential_store.DATA, "_datastore_client", Datastore())
    monkeypatch.setattr(
        credential_store.database_utility,
        "_put_mutation",
        put_mutation,
    )
    monkeypatch.setattr(
        credential_store.database_utility,
        "update_site_fingerprints",
        lambda *_rows: [],
    )

    expected = dict(report_row)
    browser_report = DatastoreEntity(key=report_key)
    browser_report.update(
        {**expected, "proposal": json.dumps({"summary": "Browser skip"})}
    )
    stale_user = DatastoreEntity(key=user_key)
    stale_user.update(
        {
            "type": "user",
            "email": "old-profile@example.com",
            "modified": "browser-touch",
        }
    )
    options = {
        "expected_report": expected,
        "writes": [
            (SimpleNamespace(db=browser_report, key=report_key), None),
            (SimpleNamespace(db=stale_user, key=user_key), ("modified",)),
        ],
        "deletes": [SimpleNamespace(db=file_row, key=file_key)],
        "now": now,
    }

    assert (
        credential_store.commit_plan_mutation_if_idle(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_BUSY
    )
    assert rows[report_key]["proposal"] == expected["proposal"]
    assert file_key in rows
    assert applied == []

    rows[claim_key]["expires_at"] = now - timedelta(seconds=1)
    rows[report_key]["proposal"] = json.dumps({"summary": "Newer API proposal"})
    assert (
        credential_store.commit_plan_mutation_if_idle(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_STALE
    )
    assert rows[report_key]["proposal"] != browser_report["proposal"]
    assert file_key in rows

    rows[report_key]["proposal"] = expected["proposal"]
    # A concurrent save_correction updating file.db['report_refs'] must abort deletion
    # even when the report row itself still matches expected_report.
    concurrent_file_row = DatastoreEntity(key=file_key)
    concurrent_file_row.update(
        {"type": "file", "name": "report-only", "report_refs": ["sibling", "correction"]}
    )
    rows[file_key] = concurrent_file_row
    assert (
        credential_store.commit_plan_mutation_if_idle(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_STALE
    )
    assert report_key in rows
    assert file_key in rows
    assert rows[file_key]["report_refs"] == ["sibling", "correction"]

    rows[file_key] = file_row
    assert (
        credential_store.commit_plan_mutation_if_idle(
            report_key,
            **options,
        )
        == credential_store.PLAN_OPERATION_COMMITTED
    )
    assert rows[report_key]["proposal"] == browser_report["proposal"]
    assert claim_key not in rows
    assert file_key not in rows
    assert rows[user_key]["email"] == "new-profile@example.com"
    assert rows[user_key]["modified"] == "browser-touch"
    assert (user_key, ("modified",)) in applied

    # The expired API owner cannot publish even if it reloads the browser's
    # latest Report revision after losing the shared claim key.
    assert (
        credential_store.commit_plan_operation(
            report_key,
            phase="submit",
            operation_id="submit-aaaaaaaaaaaaaaaa",
            claim_token="a" * 32,
            expected_report=dict(rows[report_key]),
            writes=[(SimpleNamespace(db=browser_report, key=report_key), None)],
            now=now,
        )
        == credential_store.PLAN_OPERATION_LOST
    )


@pytest.mark.unit
def test_external_browser_plan_save_and_delete_use_idle_transaction(monkeypatch):
    monkeypatch.setattr(database_get, "file_references", lambda *_: [])
    _patch_fake_keys(monkeypatch)
    user = _test_user("external-browser-owner")
    file = _test_file("evidence.pdf")
    report = AIReport.create(
        {
            "parent": user,
            "user": user,
            "name": "External browser mutation",
            "format_version": REPORT_FORMAT_VERSION,
            "origin": "api",
            "status": "ready",
            "input_files": [file],
        }
    )
    expected = external_operations.report_snapshot(report)
    report.proposal = {"summary": "Skipped one action"}
    calls = []

    def commit(report_key, **options):
        calls.append((report_key, options))
        return credential_store.PLAN_OPERATION_COMMITTED

    monkeypatch.setattr(
        external_operations.agent_api_store,
        "commit_plan_mutation_if_idle",
        commit,
    )
    monkeypatch.setattr(
        external_operations,
        "execute_post_commit",
        lambda _plan: ([], []),
    )

    assert (
        external_operations.save_plan_if_idle(
            report,
            expected,
            file,
            report,
        )
        == credential_store.PLAN_OPERATION_COMMITTED
    )
    writes = calls[-1][1]["writes"]
    masks = {entity.key: mask for entity, mask in writes}
    assert masks[report.key] is None
    assert masks[file.key] is None
    assert masks[user.key] == ("modified",)
    assert calls[-1][1]["deletes"] == []

    calls.clear()
    expected = external_operations.report_snapshot(report)
    assert (
        external_operations.delete_plan_if_idle(
            report,
            expected,
            report,
            file,
        )
        == credential_store.PLAN_OPERATION_COMMITTED
    )
    assert calls[-1][1]["writes"] == []
    assert {entity.key for entity in calls[-1][1]["deletes"]} == {
        report.key,
        file.key,
    }


@pytest.mark.unit
def test_external_proposal_schema_has_named_discriminated_actions():
    schema = external_api.external_report_proposal_response_schema(
        allowed_actions=(
            "create_task",
            "attach_file",
            "summarize_file",
        ),
        require_file_summary_terms=True,
    )

    assert "propertyOrdering" not in schema
    assert schema["properties"]["actions"]["items"] == {
        "oneOf": [
            {"$ref": "#/$defs/create_task"},
            {"$ref": "#/$defs/attach_file"},
            {"$ref": "#/$defs/summarize_file"},
        ],
        "discriminator": {
            "propertyName": "type",
            "mapping": {
                "create_task": "#/$defs/create_task",
                "attach_file": "#/$defs/attach_file",
                "summarize_file": "#/$defs/summarize_file",
            },
        },
    }
    create_task = schema["$defs"]["create_task"]
    assert create_task["properties"]["type"] == {
        "type": "string",
        "const": "create_task",
    }
    assert create_task["properties"]["data"]["allOf"][0]["anyOf"] == [
        {"required": ["page"]},
        {"required": ["page_action"]},
    ]
    summary_data = schema["$defs"]["summarize_file"]["properties"]["data"]
    assert "retrieval_terms" in summary_data["required"]
    assert summary_data["properties"]["retrieval_terms"]["uniqueItems"] is True
    assert summary_data["properties"]["retrieval_terms"]["items"]["maxLength"] == 80


@pytest.mark.unit
def test_external_plan_contract_is_permission_and_file_scoped(monkeypatch):
    actor = _contract_actor()
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="File the uploads",
        input_files=[SimpleNamespace(hash="aaaaaaaaaaaa")],
    )
    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda user: ("create_page", "move_page"),
    )
    monkeypatch.setattr(
        external_contracts,
        "external_report_proposal_response_schema",
        lambda **options: {
            "allowed": options["allowed_actions"],
            "require_file_summary_terms": options["require_file_summary_terms"],
        },
    )
    monkeypatch.setattr(
        external_contracts,
        "report_action_permission_context",
        lambda user, allowed: {"allowed": allowed},
    )
    monkeypatch.setattr(
        external_contracts.dates,
        "user_today",
        lambda _user=None: datetime(2026, 8, 31, tzinfo=UTC),
    )

    contract = external_api.plan_contract(
        report,
        actor,
        submit_url="https://example.test/api/v1/plans/report-key/submit",
    )

    assert "tool" not in contract
    assert contract["contract_version"] == external_api.CONTRACT_VERSION
    assert contract["limits"]["max_actions"] == 100
    assert contract["proposal_schema"] is None
    full = external_api.plan_contract(report, actor, submit_url="https://example.test/submit", view="full")
    assert full["proposal_schema"] == {"allowed": ("create_page", "move_page", "summarize_file"), "require_file_summary_terms": True}
    assert contract["permissions"] == {"allowed": ("create_page", "move_page", "summarize_file")}
    assert contract["required_file_refs"] == ["hash:aaaaaaaaaaaa"]
    assert contract["upload_inventory"]["count"] == 1
    assert contract["upload_inventory"]["authoritative"] is True
    assert contract["upload_inventory"]["status"] == "finalized"
    assert contract["current_date"] == "2026-08-31"
    assert contract["timezone"] == "UTC"
    assert contract["personal_page"]["hash"] == "hash:personalpage"
    assert contract["submission_format"]["body"] == {"contract_version": external_api.CONTRACT_VERSION, "proposal": {}, "file_usage": []}
    assert contract["file_usage_schema"]["items"]["properties"]["usage"]["enum"] == ["evidence", "organize", "page_image", "document_image"]
    rules = "\n".join(contract["workflow_rules"])
    assert "exactly one {file, usage} entry per uploaded file" in rules
    assert "Every organize file needs an attachment" in rules
    assert "file_usage=[]" not in rules
    for item in contract["guidance_requirements"]["conditional"]:
        arguments = dict(item["request"])
        if arguments["task"] == "report_actions":
            arguments["actions"] = ["create_page"]
        result, parts = ai_functions.execute_registered_tool("get_guidelines", arguments, actor)
        assert result["task"] == arguments["task"]
        assert parts == []
    assert full["payload_sizes"]["proposal_schema_bytes"] > 0


@pytest.mark.unit
def test_answer_context_is_plan_free(monkeypatch):
    monkeypatch.setattr(
        external_validation.Entities,
        "save",
        lambda *_: pytest.fail("Answer context must not persist anything"),
    )
    context = external_api.answer_context(_contract_actor())
    assert context["report_created"] is False
    assert "plan_id" not in context
    assert context["personal_page"]["kind"] == "page"
    assert any(
        "Only after" in rule and "save" in rule for rule in context["workflow_rules"]
    )


@pytest.mark.unit
def test_contract_selection_preserves_permissions_and_full_validation(monkeypatch):
    actor = _contract_actor()
    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda _: ("create_page", "create_task", "needs_review"),
    )
    monkeypatch.setattr(
        external_contracts,
        "report_action_permission_context",
        lambda _, allowed: {"allowed_actions": list(allowed)},
    )
    report = SimpleNamespace(available=True, file_usage=[], instructions="Create", input_files=[])
    kwargs = {"submit_url": "https://example.test/api/v1/plans/create/submit"}
    full = external_api.plan_contract(report, actor, view="full", **kwargs)
    selected = external_api.plan_contract(
        report, actor, actions=["create_task"], **kwargs
    )
    summary = external_api.plan_contract(report, actor, view="summary", **kwargs)
    assert full["permissions"] == selected["permissions"] == summary["permissions"]
    assert set(selected["proposal_schema"]["$defs"]) == {"create_task"}
    assert summary["proposal_schema"] is None
    assert summary["schema_scope"] == "summary"
    rules = "\n".join(summary["workflow_rules"])
    assert "Supply file_usage=[]" in rules
    assert "Files discovered in the workspace are not uploads" in rules
    assert "organizing uploaded or existing workspace files" in rules
    assert "Every organize file needs" not in rules
    assert "exactly one {file, usage} entry per uploaded file" not in rules
    compact = external_api.plan_contract(report, actor, actions=["create_task"], view="schema", **kwargs)
    assert compact["proposal_schema"] == selected["proposal_schema"]
    assert compact["submission_format"] == full["submission_format"]
    assert compact["schema_actions"] == ["create_task"]
    assert "workflow_rules" not in compact
    assert "personal_page" not in compact
    assert len(json.dumps(compact)) < len(json.dumps(selected)) * .7
    answer = external_api.plan_contract(report, actor, actions=[], **kwargs)
    assert answer["schema_scope"] == "selected"
    assert answer["schema_actions"] == []
    assert answer["permissions"] == full["permissions"]
    answer_schema = answer["proposal_schema"]
    assert answer_schema["properties"]["actions"] == {"type": "array", "maxItems": 0}
    assert "$defs" not in answer_schema
    assert len(json.dumps(answer_schema)) < len(json.dumps(selected["proposal_schema"]))
    assert external_api.plan_contract(report, actor, actions=[], view="schema", **kwargs)["proposal_schema"] == answer_schema
    filing = next(rule for rule in answer["guidance_requirements"]["conditional"] if rule["request"]["task"] == "filing")
    assert filing["when"] == {"file_usage_any": ["organize"]}
    assert any(
        rule["request"] == {"task": "filing"}
        and "move_file" in rule["when"].get("actions_any", [])
        for rule in answer["guidance_requirements"]["conditional"]
    )
    assert "required_before_analysis" not in answer["guidance_requirements"]
    assert (
        selected["payload_sizes"]["contract_without_payload_sizes_bytes"]
        < full["payload_sizes"]["contract_without_payload_sizes_bytes"]
    )
    with pytest.raises(exceptions.ValidationError, match="allowed action"):
        external_api.plan_contract(report, actor, actions=["suggest_page_deletion"], **kwargs)
    with pytest.raises(exceptions.ValidationError, match="allowed action"):
        external_api.plan_contract(report, actor, actions=["suggest_page_deletion"], view="schema", **kwargs)


@pytest.mark.unit
def test_public_execution_receipt_rechecks_entity_visibility(monkeypatch):
    visible = SimpleNamespace(
        urlsafe_key="visible-key",
        hash="visible12345",
        entity_kind="task",
        name="Current task title",
        url="/tasks/visible-key",
        _ai_url=lambda: "/tasks/visible-key",
        allowed=lambda *_args, **_kwargs: True,
    )
    hidden = SimpleNamespace(
        urlsafe_key="hidden-key", allowed=lambda *_args, **_kwargs: False
    )
    history = SimpleNamespace(
        urlsafe_key="history-key",
        hash="history12345",
        entity_kind="task_history",
        allowed=lambda *_args, **_kwargs: True,
    )
    reads = []

    def fetch(*identifiers, request):
        reads.append(identifiers)
        return [visible, hidden, history]

    monkeypatch.setattr(external_validation.Entities, "fetch", fetch)
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="Create",
        status="complete",
        result={
            "status": "complete",
            "actions": [
                {
                    "id": "first",
                    "type": "create_task",
                    "status": "complete",
                    "entity": {"id": "visible-key", "name": "Stale title"},
                    "prepared": True,
                    "error": "private diagnostic",
                    "schema_updates": {"applied": [{"schema_id": "input-private", "value": "secret"}], "skipped": [{"reason": "private diagnostic"}]},
                },
                {
                    "id": "second",
                    "type": "create_page",
                    "status": "complete",
                    "entity": {"id": "hidden-key", "name": "Secret name"},
                },
                {
                    "id": "third",
                    "type": "create_page",
                    "status": "complete",
                    "entity": {"id": "deleted-key", "name": "Deleted name"},
                },
                {
                    "id": "fourth",
                    "type": "record_completed_task",
                    "status": "complete",
                    "entity": {"id": "history-key"},
                },
            ],
        },
    )
    result = external_api.public_execution_receipt(report, object())
    assert reads == [("visible-key", "hidden-key", "deleted-key", "history-key")]
    assert result["actions"][0]["entity"] == {
        "hash": "hash:visible12345",
        "kind": "task",
        "name": "Current task title",
        "url": "/tasks/visible-key",
    }
    assert result["actions"][1]["entity"] is None
    assert result["actions"][0]["schema_updates"] == {"applied": 1, "skipped": 1}
    assert result["actions"][2]["entity"] is None
    assert result["actions"][3]["entity"] == {
        "hash": "hash:history12345", "kind": "task_history", "name": None, "url": None
    }
    assert result["returned_count"] == 4
    # Keys may occur within browser URLs, but never as standalone references.
    assert '"visible-key"' not in json.dumps(result)
    assert not result["has_more"]
    assert "Secret" not in json.dumps(result) and "private" not in json.dumps(result)
    report.result = None
    assert external_api.public_execution_receipt(report, object()) is None


@pytest.mark.unit
def test_get_plan_handles_historical_and_unrecorded_execution_failures():
    report = SimpleNamespace(status="failed", result={"status": "failed", "actions": [
        {"id": "old-form", "status": "failed", "error": "This field type is available only on task forms."},
        {"id": "old-action", "status": "failed", "error": "private datastore key", "note": "private note"},
    ]})
    receipt = external_api.public_execution_receipt(report, object())
    known, unknown = receipt["actions"]
    assert "Task-only field" in known["reason"]
    assert "retrying" in unknown["reason"] and "private" not in str(receipt)
    report.result["actions"] = [{"id": "unstarted", "status": "pending"}]
    receipt = external_api.public_execution_receipt(report, object())
    assert "before recording a failed action" in receipt["reason"]
    assert "reason" not in receipt["actions"][0]


@pytest.mark.unit
def test_external_tool_catalog_uses_id_for_subject_entity_references():
    expected_required = {
        "get_entity": {"id"},
        "get_file": {"id"},
        "get_document_images": {"id"},
        "get_category_pages": {"id"},
        "get_category_forms": {"id"},
        "get_page_details": {"id"},
        "get_page_file_list": {"id"},
        "get_page_tasks": {"id"},
        "get_task_history": {"id"},
        "get_category_details": {"id"},
        "get_schema": {"id"},
        "get_form_instances": {"id"},
        "get_filter_schema": {"id"},
        "query_workspace_filter": {"id", "conditions"},
    }
    forbidden_legacy_subject_arguments = {
        "get_page_details": "page_id",
        "get_page_file_list": "page_id",
        "get_page_tasks": "page_id",
        "get_task_history": "task_id",
        "get_category_details": "category_id",
        "get_form_instances": "form_id",
        "get_filter_schema": "parent_id",
        "query_workspace_filter": "parent_id",
    }

    catalog = {tool["name"]: tool for tool in ai_functions.tool_catalog()}
    for tool_name, required in expected_required.items():
        schema = catalog[tool_name]["input_schema"]
        assert set(schema["required"]) == required
        assert "id" in schema["properties"]
    for tool_name, forbidden in forbidden_legacy_subject_arguments.items():
        assert forbidden not in catalog[tool_name]["input_schema"]["properties"]

    for tool_name, compact, limit, cursor in (
        ("get_page_tasks", "compact", "limit", "cursor"),
        ("get_page_details", "compact_tasks", "task_limit", "task_cursor"),
    ):
        tool = catalog[tool_name]
        properties = tool["input_schema"]["properties"]
        assert properties[compact]["type"] == "boolean"
        assert properties[limit]["maximum"] == 100
        assert properties[cursor]["type"] == "string"
        metadata = tool["output_schema"]["properties"]["task_list"]["properties"]
        assert {"incomplete", "serialization_errors", "total_count", "next_cursor"} <= metadata.keys()
        assert tool["result_paths"]["pagination"]["next_cursor"] == "$.task_list.next_cursor"

    assert "form_id" in catalog["get_category_pages"]["input_schema"]["properties"]
    assert "parent_id" in catalog["search_entities"]["input_schema"]["properties"]


@pytest.mark.unit
def test_external_tool_catalog_and_dispatch_share_registered_tools(monkeypatch):
    names = [tool["name"] for tool in ai_functions.tool_catalog()]
    assert names == list(ai_functions.DECLARATIONS)
    assert all(
        tool["input_schema"]["type"] == "object" for tool in ai_functions.tool_catalog()
    )
    assert all("output_schema" in tool for tool in ai_functions.tool_catalog())
    assert all("result_paths" in tool for tool in ai_functions.tool_catalog())
    search_definition = ai_functions.TOOL_DEFINITIONS["search_entities"]
    assert search_definition["output_schema"]["type"] == "array"
    assert search_definition["result_paths"]["primary_collection"] == "$"
    page_definition = ai_functions.TOOL_DEFINITIONS["get_page_details"]
    assert "page" in page_definition["output_schema"]["required"]
    assert page_definition["result_paths"]["primary_entity"] == "$.page"
    assert ai_functions.tool_catalog(
        names=["get_entity", "search_entities"], names_only=True
    ) == ["get_entity", "search_entities"]
    assert [
        tool["name"] for tool in ai_functions.tool_catalog(names=["get_entity"])
    ] == ["get_entity"]
    with pytest.raises(ValueError, match="Unknown tool names"):
        ai_functions.tool_catalog(names=["invented_tool"])
    rest_get_file = next(
        tool
        for tool in ai_functions.tool_catalog(transport="rest")
        if tool["name"] == "get_file"
    )
    assert "short-lived download URL" in rest_get_file["description"]
    assert "expires after five minutes" in rest_get_file["description"]
    assert "temporary credential" in rest_get_file["description"]
    assert "provider file part" not in rest_get_file["description"]

    seen = {}

    def execute(arguments, user, *, candidate_search=False):
        seen.update(arguments=arguments, user=user, candidate_search=candidate_search)
        return {"items": ["one"]}, [{"uri": "gs://private/one"}]

    actor = object()
    monkeypatch.setitem(ai_functions.HANDLERS, "search_entities", execute)
    monkeypatch.setattr(
        ai_functions,
        "normalize_hash_references",
        lambda arguments: {**arguments, "normalized": True},
    )

    result, parts = ai_functions.execute_registered_tool(
        "search_entities",
        {"query": "one"},
        actor,
    )

    assert seen == {
        "arguments": {"query": "one", "normalized": True},
        "user": actor,
        "candidate_search": True,
    }
    assert result == {"items": ["one"]}
    assert parts == [{"uri": "gs://private/one"}]


@pytest.mark.unit
def test_external_proposal_validation_enforces_permissions_files_and_shape(
    monkeypatch,
):
    actor = object()
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="File the uploads",
        input_files=[SimpleNamespace(hash="aaaaaaaaaaaa")],
    )
    captured = {}

    def validate(proposal, **options):
        captured.update(options)
        return proposal

    monkeypatch.setattr(
        external_contracts, "allowed_report_actions", lambda user: ("create_page",)
    )
    monkeypatch.setattr(external_validation, "validate_proposal", validate)

    proposal = {
        "summary": "Create a page for the uploaded file.",
        "confidence": 0.9,
        "issues": [],
        "actions": [],
    }
    assert external_api.validate_external_proposal(proposal, report, actor, file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],) == proposal
    assert captured["allowed_actions"] == ("create_page", "summarize_file")
    assert captured["allow_pending_submissions"] is False
    assert captured["required_file_refs"] == ["hash:aaaaaaaaaaaa"]
    assert captured["require_file_summaries"] is True
    assert captured["validate_reference_kinds"] is True

    at_limit = {
        **proposal,
        "actions": [
            {"type": "needs_review", "data": {"note": "Check identity"}}
            for _ in range(100)
        ],
    }
    file_usage = [{"file": "hash:aaaaaaaaaaaa", "usage": "organize"}]
    assert external_api.validate_external_proposal(
        at_limit, report, actor, file_usage=file_usage
    ) == at_limit
    with pytest.raises(exceptions.AIException, match="too many actions"):
        external_api.validate_external_proposal(
            {**at_limit, "actions": [*at_limit["actions"], at_limit["actions"][0]]},
            report,
            actor,
            file_usage=file_usage,
        )

    with pytest.raises(exceptions.AIException, match="confidence"):
        external_api.validate_external_proposal(
            {**proposal, "confidence": "certain"},
            report,
            actor,
        file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    inaccessible = {
        **proposal,
        "actions": [
            {
                "id": "page-1",
                "type": "create_page",
                "data": {"category": "hash:bbbbbbbbbbbb"},
            }
        ],
    }
    monkeypatch.setattr(
        external_validation.cache,
        "get_details_by_hash",
        lambda hashes: {"bbbbbbbbbbbb": {"id": "opaque-id"}},
    )
    denied = SimpleNamespace(
        hash="bbbbbbbbbbbb",
        allowed=lambda action, user: False,
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *identifiers, request: [denied],
    )
    with pytest.raises(exceptions.AIException, match="inaccessible"):
        external_api.validate_external_proposal(inaccessible, report, actor, file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)


@pytest.mark.unit
def test_external_submission_validation_collects_independent_field_errors():
    report = SimpleNamespace(available=True, file_usage=[], instructions="Answer", input_files=[])
    errors = external_api.submission_validation_errors(
        {
            "contract_version": external_api.CONTRACT_VERSION, "file_usage": [],
            "proposal": {"actions": []},
        },
        report,
        _test_user("actor"),
    )
    by_path = {error["path"]: error for error in errors}
    assert by_path["$.proposal.summary"]["code"] == "required"
    assert by_path["$.proposal.confidence"]["code"] == "required"

    valid_wrapper = {
        "contract_version": external_api.CONTRACT_VERSION, "file_usage": [],
        "proposal": {"summary": "An answer", "confidence": 1, "actions": []},
    }
    for field, values in (
        ("name", (None, 3, "   ", "n" * 121)),
        ("instructions", (None, [], "\n", "é" * (external_api.MAX_INSTRUCTIONS_BYTES // 2 + 1))),
    ):
        for value in values:
            brief_errors = external_api.submission_validation_errors(
                {**valid_wrapper, field: value}, report, _test_user("actor")
            )
            assert any(
                error["path"] == f"$.{field}" and error["code"] == "invalid_brief"
                for error in brief_errors
            )
    assert external_api.submission_validation_errors(
        {**valid_wrapper, "name": "Revised title", "instructions": "Agreed scope"},
        report, _test_user("actor"),
    ) == []

    missing_wrapper = external_api.submission_validation_errors(
        {
            "summary": "This is a raw proposal, not the submission wrapper.",
            "confidence": 0.8,
            "actions": [],
        },
        SimpleNamespace(available=True, file_usage=[], instructions="File", input_files=[]),
        _test_user("actor"),
    )
    paths = {error["path"] for error in missing_wrapper}
    assert "$.contract_version" in paths
    assert "$.proposal" in paths
    assert "$.summary" in paths
    assert len(missing_wrapper) <= external_api.MAX_VALIDATION_ERRORS

    noisy_wrapper = {
        "summary": "Still not the submission wrapper.",
        **{f"unsupported_{index}": index for index in range(30)},
    }
    bounded = external_api.submission_validation_errors(
        noisy_wrapper,
        SimpleNamespace(available=True, file_usage=[], instructions="File", input_files=[]),
        _test_user("actor"),
    )
    assert len(bounded) == external_api.MAX_VALIDATION_ERRORS
    assert bounded[-1]["code"] == "validation_errors_truncated"


@pytest.mark.unit
def test_external_proposal_submission_is_idempotent_and_provider_free(monkeypatch):
    proposal = {
        "summary": "Create one page.",
        "confidence": 1,
        "issues": [],
        "actions": [{"id": "one", "type": "needs_review", "data": {"reason": "Review"}}],
    }
    saved = []
    report = SimpleNamespace(
        available=True, file_usage=[], output_kind="proposal",
        status="draft",
        name="Original title",
        instructions="Original brief",
        pending=False,
        proposal=None,
        summary=None,
        error=None,
        result=None,
        upload_manifest=None,
        input_files=[object()],
        agent_manifest={"contract_version": external_api.CONTRACT_VERSION},
    )

    class Process:
        def set_proposal(self, value):
            report.proposal = value
            report.summary = value["summary"]
            report.status = "ready" if value.get("actions") else "complete"

    report.properties = SimpleNamespace(process=Process())
    monkeypatch.setattr(
        external_plans,
        "validate_external_proposal",
        lambda value, current_report, user, **_options: value,
    )
    monkeypatch.setattr(
        external_validation.Entities, "save", lambda *items: saved.extend(items)
    )

    submitted = external_api.submit_plan(
        report,
        object(),
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    repeated = external_api.submit_plan(
        report,
        object(),
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    revised = external_api.submit_plan(
        report,
        object(),
        {**proposal, "summary": "Create a different page."},
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    assert submitted is repeated is revised is report
    assert report.status == "ready"
    assert report.proposal["summary"] == "Create a different page."
    assert report.agent_manifest["proposal_fingerprint"]
    assert saved == [report, report]
    external_api.submit_plan(
        report,
        object(),
        report.proposal,
        contract_version=external_api.CONTRACT_VERSION,
        name="Expanded title",
        instructions="Expanded brief",
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    assert report.name == "Expanded title" and report.instructions == "Expanded brief"
    assert report.agent_manifest["original_brief"] == {
        "name": "Original title",
        "instructions": "Original brief",
    }
    assert len(saved) == 3
    external_api.submit_plan(
        report,
        object(),
        report.proposal,
        contract_version=external_api.CONTRACT_VERSION,
        name="Expanded title",
        instructions="Expanded brief",
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    assert len(saved) == 3
    report.status = "running"
    with pytest.raises(exceptions.ValidationError, match="draft"):
        external_api.submit_plan(
            report,
            object(),
            report.proposal,
            contract_version=external_api.CONTRACT_VERSION,
            name="Too late",
        file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    assert report.name == "Expanded title"


@pytest.mark.unit
def test_external_ask_submission_completes_without_files_or_execution(monkeypatch):
    proposal = {
        "summary": "The page has two open tasks.",
        "answer_markdown": "## Result\n\nThere are **two** open tasks.",
        "confidence": 0.95,
        "actions": [],
    }
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="Answer", output_kind="answer",
        status="draft",
        pending=False,
        proposal=None,
        summary=None,
        error=None,
        result=None,
        upload_manifest=None,
        input_files=[],
        agent_manifest={"contract_version": external_api.CONTRACT_VERSION},
    )

    class Process:
        def set_proposal(self, value):
            report.proposal = value
            report.summary = value["summary"]
            report.status = "ready" if value.get("actions") else "complete"

    report.properties = SimpleNamespace(process=Process())
    saved = []
    monkeypatch.setattr(
        external_validation.Entities, "save", lambda *items: saved.extend(items)
    )

    submitted = external_api.submit_plan(
        report,
        _test_user("actor"),
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    repeated = external_api.submit_plan(
        report,
        _test_user("actor"),
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    revised = external_api.submit_plan(
        report,
        _test_user("actor"),
        {
            **proposal,
            "summary": "The page now has one open task.",
            "answer_markdown": "## Updated result\n\nThere is **one** open task.",
        },
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    assert submitted is repeated is revised is report
    assert report.status == "complete"
    assert report.proposal["answer_markdown"].startswith("## Updated result")
    assert report.summary == "The page now has one open task."
    assert "<h2>Updated result</h2>" in report.proposal["answer_html"]
    assert saved == [report, report]


@pytest.mark.unit
def test_external_ask_submission_allows_hash_token_in_named_link_destination(
    monkeypatch,
):
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {"8328b23bef92": {"id": "canonical-cypress-page-key"}},
    )
    monkeypatch.setattr(external_validation.Entities, "fetch", lambda *args, **kwargs: [SimpleNamespace(hash="8328b23bef92", allowed=lambda *a, **k: True)])
    report = SimpleNamespace(available=True, file_usage=[], instructions="Answer", input_files=[])
    proposal = {
        "summary": "Cypress Hive has an open follow-up task.",
        "answer_markdown": (
            "Review [Cypress Hive](/pages/hash:8328b23bef92) for details."
        ),
        "confidence": 0.95,
        "actions": [],
    }

    normalized = external_api.validate_external_proposal(
        proposal,
        report,
        _test_user("actor"),
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    assert normalized["answer_markdown"].startswith("Review [Cypress Hive]")
    assert 'href="/pages/canonical-cypress-page-key"' in normalized["answer_html"]
    assert ">Cypress Hive</a>" in normalized["answer_html"]
    assert "hash:8328b23bef92" not in normalized["answer_html"]

    proposal["answer_markdown"] = "The internal reference is hash:8328b23bef92."
    with pytest.raises(exceptions.AIException, match="human names and URLs"):
        external_api.validate_external_proposal(proposal, report, _test_user("actor"), file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    proposal.pop("answer_markdown")
    proposal["answer_html"] = "<script>alert('unsafe')</script><p>Result</p>"
    with pytest.raises(exceptions.AIException, match="unsupported fields: answer_html"):
        external_api.validate_external_proposal(proposal, report, _test_user("actor"), file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)


@pytest.mark.unit
def test_external_create_submission_renders_markdown_without_files(monkeypatch):
    actor = object()
    proposal = {
        "summary": "Create a field guide page.",
        "confidence": 0.9,
        "issues": [],
        "actions": [
            {
                "id": "field-guide",
                "type": "create_page",
                "data": {
                    "name": "Field Guide",
                    "document_markdown": (
                        "# Field Guide\n\n- First item\n\n"
                        "[Source](https://example.com/reference) "
                        "[Unsafe](javascript:alert('no'))"
                    ),
                },
            }
        ],
    }
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="Create",
        status="draft",
        pending=False,
        proposal=None,
        summary=None,
        error=None,
        result=None,
        upload_manifest=None,
        input_files=[],
        agent_manifest={"contract_version": external_api.CONTRACT_VERSION},
    )

    class Process:
        def set_proposal(self, value):
            report.proposal = value
            report.summary = value["summary"]
            report.status = "ready" if value.get("actions") else "complete"

    report.properties = SimpleNamespace(process=Process())
    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda user: ("create_page", "needs_review"),
    )
    saved = []
    monkeypatch.setattr(
        external_validation.Entities, "save", lambda *items: saved.extend(items)
    )

    submitted = external_api.submit_plan(
        report,
        actor,
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)
    initial_document = report.proposal["actions"][0]["data"]["document"]
    assert 'href="https://example.com/reference"' in initial_document
    assert 'rel="noopener noreferrer"' in initial_document
    assert "javascript:" not in initial_document

    revised = external_api.submit_plan(
        report,
        actor,
        {
            **proposal,
            "summary": "Create a field guide page with a revised introduction.",
            "actions": [
                {
                    **proposal["actions"][0],
                    "data": {
                        **proposal["actions"][0]["data"],
                        "document_markdown": "# Field Guide\n\nA revised introduction.",
                    },
                }
            ],
        },
        contract_version=external_api.CONTRACT_VERSION,
    file_usage=[{"file": ref, "usage": "organize"} for ref in external_api.report_file_references(report)],)

    assert submitted is revised is report
    assert report.status == "ready"
    assert submitted.input_files == []
    data = report.proposal["actions"][0]["data"]
    assert data["document_markdown"].startswith("# Field Guide")
    assert data["document"].startswith("<h1>Field Guide</h1>")
    assert "A revised introduction." in data["document"]
    assert saved == [report, report]


@pytest.mark.unit
def test_public_plan_proposal_round_trips_hash_references_and_markdown(monkeypatch):
    entity = SimpleNamespace(
        urlsafe_key="ah-internal-page-key-with-enough-characters-123456",
        hash="abcdef123456",
    )
    monkeypatch.setattr(
        external_uploads.database_get,
        "is_urlsafe_key",
        lambda value: value == entity.urlsafe_key,
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *identifiers, request: [entity],
    )
    report = SimpleNamespace(
        available=True, file_usage=[], instructions="Create",
        agent_manifest={
            "public_references": {
                entity.urlsafe_key: "hash:abcdef123456",
            }
        },
        proposal={
            "summary": "Create the page.",
            "confidence": 0.9,
            "issues": [],
            "actions": [
                {
                    "id": "page",
                    "type": "create_page",
                    "data": {
                        "name": "Field Guide",
                        "category": entity.urlsafe_key,
                        "document_markdown": "# Field Guide\n\nPublic source.",
                        "document": "<h1>Field Guide</h1><p>Public source.</p>",
                        "submission": {
                            "related-page": f"/pages/{entity.urlsafe_key}",
                        },
                    },
                }
            ],
        },
    )

    public = external_api.public_plan_proposal(report)

    assert public["actions"][0]["data"] == {
        "name": "Field Guide",
        "category": "hash:abcdef123456",
        "document_markdown": "# Field Guide\n\nPublic source.",
        "submission": {
            "related-page": "/pages/hash:abcdef123456",
        },
    }
    assert report.proposal["actions"][0]["data"]["category"] == entity.urlsafe_key


@pytest.mark.unit
def test_public_plan_omits_preview_references_before_loading_entities(monkeypatch):
    from google.cloud.datastore import Key

    preview = Key("form", "proposal-form", project="proposal-preview").to_legacy_urlsafe().decode()
    saved = Key("models", "saved-page", project="test-project").to_legacy_urlsafe().decode()
    entity = SimpleNamespace(urlsafe_key=saved, hash="abcdef123456")
    reads = []

    def fetch(*identifiers, request):
        reads.extend(identifiers)
        assert preview not in identifiers
        return [entity]

    monkeypatch.setattr(external_validation.Entities, "fetch", fetch)
    report = SimpleNamespace(agent_manifest={}, proposal={"actions": [{
        "id": "update", "type": "update_page",
        "data": {"entity": saved, "changes": {"form": "$new_form"}},
        "_entity_update": {"display_after": {"form": {"id": preview, "name": "New"}}},
    }]})
    public = external_api.public_plan_proposal(report)
    assert reads == [saved]
    assert public["actions"][0]["data"] == {
        "entity": "hash:abcdef123456", "changes": {"form": "$new_form"},
    }
    assert "_entity_update" not in public["actions"][0]
    assert report.proposal["actions"][0]["_entity_update"]["display_after"]["form"]["id"] == preview


@pytest.mark.unit
def test_external_plan_contract_inventories_all_seven_finalized_files(monkeypatch):
    actor = _contract_actor()
    files = [
        SimpleNamespace(
            hash=f"{index:012d}",
            name=f"File {index}",
            filename=f"file-{index}.txt",
            mimetype="text/plain",
            size=index + 1,
        )
        for index in range(7)
    ]
    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda user: ("attach_file",),
    )
    monkeypatch.setattr(
        external_contracts,
        "report_action_permission_context",
        lambda user, allowed: {"allowed_actions": list(allowed)},
    )
    monkeypatch.setattr(
        external_contracts.dates,
        "user_today",
        lambda _user=None: datetime(2026, 9, 2, tzinfo=UTC),
    )
    report = SimpleNamespace(available=True, file_usage=[], instructions="File the uploads", input_files=files, upload_manifest=None)
    contract = external_api.plan_contract(
        report,
        actor,
        submit_url="https://example.test/api/v1/plans/report-key/submit",
    )
    repeated_inventory = external_api.report_file_inventory(report)

    assert contract["upload_inventory"]["count"] == 7
    assert (
        repeated_inventory["fingerprint"] == contract["upload_inventory"]["fingerprint"]
    )
    assert len(contract["required_file_refs"]) == 7
    assert [item["file"] for item in contract["file_checklist"]] == (
        contract["required_file_refs"]
    )


@pytest.mark.unit
def test_issue_authenticate_expire_and_revoke_credential(monkeypatch):
    now = datetime(2026, 8, 31, 12, tzinfo=UTC)
    user = _test_user("credential-owner")
    rows = {}

    def rotate(identifier, user_key, **values):
        row = {
            **values,
            "credential_id": identifier,
            "user": user_key,
            "active": True,
            "generation": int(rows.get(identifier, {}).get("generation") or 0) + 1,
        }
        rows[identifier] = row
        return row

    def revoke(identifier, user_key, **values):
        row = rows[identifier]
        assert row["user"] == user_key
        row = {
            **row,
            **values,
            "active": False,
            "generation": row["generation"] + 1,
        }
        row.pop("token_digest")
        rows[identifier] = row
        return row

    monkeypatch.setattr(credential_store, "rotate_credential", rotate)
    monkeypatch.setattr(credential_store, "revoke_credential", revoke)
    monkeypatch.setattr(
        credential_store,
        "get_credential",
        lambda identifier: rows.get(identifier),
    )
    monkeypatch.setattr(
        agent_auth.Entities,
        "fetch_one",
        lambda identifier, request: user,
    )
    monkeypatch.setattr(CONFIG, "SECRET_KEY", "agent-api-test-secret")

    token, issued = agent_auth.issue_credential(user, now=now)
    authenticated, metadata = agent_auth.authenticate_credential(token, now=now)

    assert authenticated is user
    assert issued == metadata
    assert issued["active"] is True
    assert token.startswith("lgn_")
    assert token not in repr(rows)
    assert agent_auth.credential_status(user, now=now)["active"] is True

    # External API access is gated by EXTERNAL_AI_ENABLED independently of built-in AI_ENABLED.
    with monkeypatch.context() as policy:
        policy.setattr(CONFIG, "AI_ENABLED", False)
        assert agent_auth.authenticate_credential(token, now=now)[0] is user

    with monkeypatch.context() as policy:
        policy.setattr(CONFIG, "EXTERNAL_AI_ENABLED", False)
        with pytest.raises(agent_auth.AgentAPICredentialError, match="disabled"):
            agent_auth.authenticate_credential(token, now=now)
        with pytest.raises(agent_auth.AgentAPICredentialError, match="disabled"):
            agent_auth.issue_credential(user, now=now)
    assert agent_auth.authenticate_credential(token, now=now)[0] is user

    with pytest.raises(agent_auth.AgentAPICredentialError, match="expired"):
        agent_auth.authenticate_credential(
            token,
            now=now + agent_auth.TOKEN_LIFETIME + timedelta(seconds=1),
        )

    revoked = agent_auth.revoke_credential(user, now=now)
    assert revoked["active"] is False
    with pytest.raises(agent_auth.AgentAPICredentialError):
        agent_auth.authenticate_credential(token, now=now)

    replacement_token, replacement = agent_auth.issue_credential(user, now=now)
    assert replacement["active"] is True
    assert replacement["generation"] == revoked["generation"] + 1
    assert replacement_token != token
    with pytest.raises(agent_auth.AgentAPICredentialError):
        agent_auth.authenticate_credential(token, now=now)
    authenticated, metadata = agent_auth.authenticate_credential(
        replacement_token,
        now=now,
    )
    assert authenticated is user
    assert metadata == replacement


@pytest.mark.unit
def test_authenticate_rejects_tampered_and_mismatched_credentials(monkeypatch):
    now = datetime(2026, 8, 31, 12, tzinfo=UTC)
    user = _test_user("credential-mismatch-owner")
    token = (
        f"lgn_{agent_auth.credential_id(user)}."
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN12"
    )
    row = {
        "user": user.key,
        "active": True,
        "generation": 1,
        "token_digest": agent_auth._token_digest(token),
        "issued_at": now,
        "expires_at": now + timedelta(days=1),
    }
    monkeypatch.setattr(credential_store, "get_credential", lambda identifier: row)
    monkeypatch.setattr(
        agent_auth.Entities, "fetch_one", lambda identifier, request: user
    )

    with pytest.raises(agent_auth.AgentAPICredentialError):
        agent_auth.authenticate_credential(f"{token[:-1]}x", now=now)

    monkeypatch.setattr(agent_auth, "credential_id", lambda current_user: "x" * 24)
    with pytest.raises(agent_auth.AgentAPICredentialError):
        agent_auth.authenticate_credential(token, now=now)


@pytest.mark.unit
def test_credential_rotation_and_revocation_are_transactional(monkeypatch):
    key = Key("agent-api", "credential", project="test-project")
    rows = {}
    transactions = []

    class Transaction:
        def __enter__(self):
            transactions.append(self)
            return self

        def __exit__(self, *args):
            return False

        def put(self, row):
            rows[row.key] = row

    class Datastore:
        def transaction(self):
            return Transaction()

        def get(self, requested, transaction=None):
            assert transaction in transactions
            return rows.get(requested)

        def get_multi(self, keys, transaction=None):
            return [row for key in keys if (row := self.get(key, transaction=transaction)) is not None]

    monkeypatch.setattr(credential_store, "credential_key", lambda identifier: key)
    monkeypatch.setattr(credential_store.DATA, "_datastore_client", Datastore())
    now = datetime(2026, 8, 31, tzinfo=UTC)

    first = credential_store.rotate_credential(
        "credential",
        "user-key",
        token_digest="first",
        display_prefix="lgn_first",
        issued_at=now,
        expires_at=now + timedelta(days=30),
    )
    second = credential_store.rotate_credential(
        "credential",
        "user-key",
        token_digest="second",
        display_prefix="lgn_second",
        issued_at=now,
        expires_at=now + timedelta(days=30),
    )
    second_generation = second["generation"]
    revoked = credential_store.revoke_credential(
        "credential",
        "user-key",
        revoked_at=now,
    )
    replacement = credential_store.rotate_credential(
        "credential",
        "user-key",
        token_digest="replacement",
        display_prefix="lgn_replacement",
        issued_at=now,
        expires_at=now + timedelta(days=30),
    )

    assert first["generation"] == 1
    assert second_generation == 2
    assert revoked["generation"] == 3
    assert revoked["active"] is False
    assert "token_digest" not in revoked
    assert replacement["generation"] == 4
    assert replacement["active"] is True
    assert replacement["token_digest"] == "replacement"
    assert len(transactions) == 4


@pytest.mark.unit
def test_external_upload_finalization_binds_report_user(monkeypatch):
    actor = object()
    captured = {}
    batch_id = "batch-aaaaaaaaaaaaaaaa"
    report_key = Key("activity", "report", project="test-project")
    file_key = Key("files", "stable-file", project="test-project")
    report = SimpleNamespace(
        key=report_key,
        upload_manifest=[
            {
                "token": "storage-token",
                "input_name": "agent-api-files",
                "filename": "records.pdf",
                "upload_batch_id": batch_id,
            }
        ],
    )

    def finalize(
        current,
        user,
        *,
        file_factory,
        failed_file_cleanup=None,
        ensure_active=None,
        save=None,
    ):
        assert current is report
        assert save is None
        assert callable(failed_file_cleanup)
        captured["failed_file_cleanup"] = failed_file_cleanup
        captured["user"] = user
        if ensure_active:
            ensure_active()
        captured["upload"] = SimpleNamespace(record=current.upload_manifest[0])
        captured["file"] = file_factory(
            upload=captured["upload"],
            data={"filename": "records.pdf"},
        )
        return [captured["file"]]

    monkeypatch.setattr(external_uploads, "finalize_report_upload_manifest", finalize)
    monkeypatch.setattr(
        credential_store,
        "upload_file_key",
        lambda current_report_key, current_batch_id, index: file_key,
    )
    monkeypatch.setattr(
        external_validation.Entities.FILE,
        "create",
        lambda **options: SimpleNamespace(**options),
    )
    active_checks = []
    deleted_generations = []
    monkeypatch.setattr(
        external_uploads.storage_assets,
        "delete_file_generation",
        lambda path, visibility, generation: deleted_generations.append(
            (path, visibility, generation)
        ),
    )

    files = external_api.finalize_uploads(
        report,
        actor,
        asset_nonce="a" * 32,
        ensure_active=lambda: active_checks.append(True),
    )

    assert files == [captured["file"]]
    assert captured["user"] is actor
    assert captured["file"].report_user is actor
    assert captured["file"].key == file_key
    assert report.upload_manifest[0]["file_index"] == 0
    assert report.upload_manifest[0]["file_key"]
    assert active_checks == [True]
    assert captured["file"]._agent_upload_asset_nonce == "a" * 32

    captured["upload"].lagniappe_saved_destination = {
        "path": "private/files/stable-file.attempt-aaaaaaaa",
        "visibility": "private",
        "generation": 17,
    }
    captured["failed_file_cleanup"](
        file=captured["file"],
        upload=captured["upload"],
        error=RuntimeError("ambiguous transaction response"),
        checkpoint_disposition="ambiguous",
    )
    assert deleted_generations == []

    captured["failed_file_cleanup"](
        file=captured["file"],
        upload=captured["upload"],
        error=SimpleNamespace(code="plan_operation_lost"),
        checkpoint_disposition="not_committed",
    )
    assert deleted_generations == [
        ("private/files/stable-file.attempt-aaaaaaaa", "private", 17)
    ]


@pytest.mark.unit
def test_uploaded_evidence_answer_can_be_revised_into_a_proposal(monkeypatch):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("evidence-owner")
    actor.access = lambda _required: False  # External generation uses the client's model.
    monkeypatch.setattr(external_validation.Entities, "save", lambda *entities: None)
    report = external_api.create_plan(actor, instructions="What does the receipt say?")
    file = TestEntities.get("FILE", {"hash": "evidencefile", "filename": "receipt.txt"})
    report.input_files = [file]
    monkeypatch.setattr(external_validation.cache, "get_details_by_hash", lambda hashes: {"evidencefile": {"id": file.urlsafe_key, "kind": "file"}})
    usage = [{"file": "hash:evidencefile", "usage": "evidence"}]
    answer = {"summary": "Receipt read", "answer_markdown": "The purchase was recorded.", "confidence": 1, "issues": [], "actions": []}
    external_api.submit_plan(report, actor, answer, contract_version=external_api.CONTRACT_VERSION, file_usage=usage)
    assert report.status == "complete" and report.output_kind == "answer"
    assert report.file_usage == usage
    assert "answer_html" not in answer  # Validation must not mutate the client input.
    with pytest.raises(exceptions.AIException):
        external_api.validate_external_proposal(answer, report, actor, file_usage=[{**usage[0], "usage": "organize"}])
    with pytest.raises(exceptions.AIException, match="without instructions"):
        external_api.validate_external_proposal(answer, report, actor, file_usage=usage, instructions="")
    proposal = {**answer, "actions": [{"id": "review", "type": "needs_review", "data": {"note": "Choose the destination"}}]}
    external_api.submit_plan(report, actor, proposal, contract_version=external_api.CONTRACT_VERSION, file_usage=usage)
    assert report.status == "ready" and report.output_kind == "proposal"
    report.result = {"actions": [{"status": "complete"}]}
    with pytest.raises(exceptions.ValidationError, match="execution has begun"):
        external_api.submit_plan(report, actor, answer, contract_version=external_api.CONTRACT_VERSION, file_usage=usage)


@pytest.mark.parametrize("state,lease,expired,expected", [
    ("running", "active", False, "committed"),
    ("cancelled", None, False, "lost"),
    ("running", "replacement", False, "lost"),
    ("running", "active", True, "lost"),
])
def test_generation_publication_checks_job_in_report_transaction(monkeypatch, state, lease, expired, expected):
    report_key = Key("activity", "report", project="test-project")
    job_key = Key("jobs", "generation", project="test-project")
    now = datetime.now(UTC)
    original = {"type": "report", "process": "pending"}
    report = DatastoreEntity(key=report_key)
    report.update({**original, "process": "ready"})
    rows = {report_key: original, job_key: {
        "status": state, "lease_token": lease,
        "deadline_at": now + timedelta(seconds=-1 if expired else 60),
    }}
    writes = []

    class Transaction:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def delete(self, key): pass
        def put(self, row): writes.append(row)

    transaction = Transaction()
    monkeypatch.setattr(credential_store.DATA, "_datastore_client", SimpleNamespace(
        transaction=lambda: transaction,
        get=lambda key, transaction: rows.get(key),
    ))
    monkeypatch.setattr(credential_store, "plan_operation_claim_key", lambda key: "claim")
    monkeypatch.setattr(credential_store.database_utility, "update_site_fingerprints", lambda *rows: [])
    monkeypatch.setattr(credential_store.database_utility, "_put_mutation", lambda tx, row, mask: writes.append(row))
    outcome = credential_store.commit_plan_mutation_if_idle(
        report_key, expected_report=original, writes=[(SimpleNamespace(db=report, key=report_key), None)],
        active_job=(job_key, "active"), now=now,
    )
    assert outcome == expected
    assert writes == ([report] if expected == "committed" else [])


@pytest.mark.unit
def test_validate_external_proposal_validates_create_task_and_page_submission_field_ids(
    monkeypatch,
):
    from copy import deepcopy

    _patch_fake_keys(monkeypatch)
    actor = _test_user("submission-validator")
    page = TestEntities.get("PAGE", {"name": "Notebook", "hash": "notepage0001"})
    task_form = TestEntities.get("FORM", {"name": "Bug details", "hash": "bugform00001"})
    task_form.form_type = "task"
    task_form.schema = [
        {"id": "select-bugstate", "type": "select", "title": "State"},
        {"id": "textarea-bugevide", "type": "textarea", "title": "Evidence"},
    ]
    project_spec = {"name": "Follow-up", "hash": "proj00000001"}
    model_task = TestEntities.get(
        "MODEL_TASK", {"name": "Bug", "hash": "bugmodel0001", "project": project_spec}
    )
    model_task.properties.form._value = task_form
    model_task.db["form"] = task_form.key

    page_form = TestEntities.get("FORM", {"name": "Spec form", "hash": "specform0001"})
    page_form.form_type = "page"
    page_form.schema = [
        {"id": "input-owner", "type": "input", "input": "text", "title": "Owner"},
    ]
    category = TestEntities.get("CATEGORY", {"name": "Specs", "hash": "speccat00001"})
    category.properties.form._value = page_form
    category.db["form"] = page_form.key

    hidden_form = TestEntities.get("FORM", {"name": "Secret form", "hash": "secform00001"})
    hidden_form.form_type = "task"
    hidden_form.schema = [{"id": "secret-field", "type": "textarea", "title": "Secret"}]
    hidden_form.allowed = lambda action, user=None: False
    hidden_model = TestEntities.get(
        "MODEL_TASK",
        {"name": "Hidden Bug", "hash": "hidmod000001", "project": project_spec},
    )
    hidden_model.properties.form._value = hidden_form
    hidden_model.db["form"] = hidden_form.key

    entities = [page, task_form, model_task, page_form, category, hidden_model]
    by_id = {entity.urlsafe_key: entity for entity in entities}
    details = {
        entity.hash: {
            "id": entity.urlsafe_key,
            "name": entity.name,
            "kind": entity.entity_kind,
        }
        for entity in entities
    }
    monkeypatch.setattr(external_validation.Entities, "save", lambda *items: None)
    monkeypatch.setattr(
        external_validation.cache,
        "get_details_by_hash",
        lambda hashes: {value: details[value] for value in hashes if value in details},
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *ids, request: [by_id[item] for item in ids if item in by_id],
    )
    report = external_api.create_plan(actor, instructions="Log bugs and specs.")

    # Valid task submission resolved via model.form and valid page submission via category.form pass.
    valid_proposal = {
        "summary": "Create valid task and page.",
        "confidence": 1,
        "actions": [
            {
                "id": "log_bug",
                "type": "create_task",
                "data": {
                    "name": "Fix bug",
                    "page": f"hash:{page.hash}",
                    "model": f"hash:{model_task.hash}",
                    "submission": {
                        "select-bugstate": "confirmed",
                        "textarea-bugevide": "Confirmed in source.",
                    },
                },
            },
            {
                "id": "log_spec",
                "type": "create_page",
                "data": {
                    "name": "Design Spec",
                    "category": f"hash:{category.hash}",
                    "submission": {"input-owner": "Owner"},
                },
            },
        ],
    }
    external_validation.validate_external_proposal(
        valid_proposal, report, actor, file_usage=[]
    )

    # Malformed / quoted field IDs on create_task fail at submit_plan time.
    bad_task = deepcopy(valid_proposal)
    bad_task["actions"] = [
        {
            "id": "log_bug",
            "type": "create_task",
            "data": {
                "name": "Fix bug",
                "page": f"hash:{page.hash}",
                "form": f"hash:{task_form.hash}",
                "submission": {'"select-bugstate"': "confirmed"},
            },
        }
    ]
    with pytest.raises(
        exceptions.AIException,
        match=r"log_bug \(create_task\).*unknown form field id\(s\):.*select-bugstate",
    ):
        external_validation.validate_external_proposal(
            bad_task, report, actor, file_usage=[]
        )

    # Unknown field IDs on create_page (resolved via category.form) also fail up front.
    bad_page = deepcopy(valid_proposal)
    bad_page["actions"] = [
        {
            "id": "log_spec",
            "type": "create_page",
            "data": {
                "name": "Design Spec",
                "category": f"hash:{category.hash}",
                "submission": {"wrong-field": "Nope"},
            },
        }
    ]
    with pytest.raises(
        exceptions.AIException,
        match=r"log_spec \(create_page\).*unknown form field id\(s\): 'wrong-field'",
    ):
        external_validation.validate_external_proposal(
            bad_page, report, actor, file_usage=[]
        )

    # Inline create_form + create_task validates against the inline schema.
    inline_ok = {
        "summary": "Create inline form and task.",
        "confidence": 1,
        "actions": [
            {
                "id": "new_form",
                "type": "create_form",
                "data": {
                    "name": "Inline Form",
                    "form_type": "task",
                    "schema": [
                        {"id": "notes-field", "type": "textarea", "title": "Notes"},
                    ],
                },
            },
            {
                "id": "new_task",
                "type": "create_task",
                "depends_on": ["new_form"],
                "data": {
                    "name": "Task with inline form",
                    "page": f"hash:{page.hash}",
                    "form_action": "new_form",
                    "submission": {"notes-field": "Valid"},
                },
            },
        ],
    }
    external_validation.validate_external_proposal(
        inline_ok, report, actor, file_usage=[]
    )
    inline_bad = deepcopy(inline_ok)
    inline_bad["actions"][1]["data"]["submission"] = {"unknown-inline": "Bad"}
    with pytest.raises(
        exceptions.AIException,
        match=r"new_task \(create_task\).*unknown form field id\(s\): 'unknown-inline'",
    ):
        external_validation.validate_external_proposal(
            inline_bad, report, actor, file_usage=[]
        )

    # Inaccessible indirect form on a viewable model does not leak valid field IDs.
    hidden_proposal = {
        "summary": "Submit to inaccessible model form.",
        "confidence": 1,
        "actions": [
            {
                "id": "hidden_task",
                "type": "create_task",
                "data": {
                    "name": "Hidden task",
                    "page": f"hash:{page.hash}",
                    "model": f"hash:{hidden_model.hash}",
                    "submission": {"guess-field": "probe"},
                },
            }
        ],
    }
    with pytest.raises(exceptions.AIException, match="inaccessible form") as caught:
        external_validation.validate_external_proposal(
            hidden_proposal, report, actor, file_usage=[]
        )
    assert "secret-field" not in str(caught.value)

    # Non-empty submission with no attached form is rejected up front.
    formless_proposal = {
        "summary": "Submit answers without a form.",
        "confidence": 1,
        "actions": [
            {
                "id": "formless_task",
                "type": "create_task",
                "data": {
                    "name": "No form task",
                    "page": f"hash:{page.hash}",
                    "submission": {"orphan-field": "value"},
                },
            }
        ],
    }
    with pytest.raises(exceptions.AIException, match="no form is attached"):
        external_validation.validate_external_proposal(
            formless_proposal, report, actor, file_usage=[]
        )


@pytest.mark.unit
def test_external_page_image_validation_stamps_and_strips_review_metadata(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from lagniappe.core.definitions.file_consumers import MIB
    from lagniappe.core.entities import Entities

    _patch_fake_keys(monkeypatch)
    actor = _test_user("page-image-api-owner")

    buf = BytesIO()
    Image.new("RGB", (4, 4), color=(180, 30, 90)).save(buf, format="WEBP")
    webp_bytes = buf.getvalue()

    page_with_image = Entities.PAGE(FakeKey("img-page-1"))
    page_with_image.kind = "page"
    page_with_image.db["hash"] = "imgpage00001"
    page_with_image.name = "Existing Photo Page"
    page_with_image.db["assets"] = json.dumps(
        {
            "image": {
                "type": "image",
                "path": "imgpage00001_image-old.jpg",
                "visibility": "private",
            }
        }
    )
    page_with_image.allowed = lambda action, user=None: True  # type: ignore[method-assign]

    readonly_page = Entities.PAGE(FakeKey("img-page-2"))
    readonly_page.kind = "page"
    readonly_page.db["hash"] = "imgpage00002"
    readonly_page.name = "Readonly"
    readonly_page.allowed = lambda action, user=None: action is Action.VIEW  # type: ignore[method-assign]

    def _real_upload(key_name, file_hash, filename, mimetype, size):
        f = Entities.FILE(FakeKey(key_name))
        f.kind = "file"
        f.db["hash"] = file_hash
        f.name = filename.rsplit(".", 1)[0]
        f.filename = filename
        f.mimetype = mimetype
        f.db["assets"] = json.dumps(
            {
                "file": {
                    "type": "file",
                    "path": filename,
                    "visibility": "private",
                    "size": size,
                }
            }
        )
        return f

    good_upload = _real_upload(
        "img-file-1", "imgfile00001", "cover.webp", "image/webp", len(webp_bytes)
    )
    svg_upload = _real_upload("img-file-2", "imgfile00002", "xss.svg", "image/svg+xml", 64)
    huge_upload = _real_upload(
        "img-file-3", "imgfile00003", "huge.png", "image/png", 10 * MIB + 1
    )

    content_by_path = {
        "cover.webp": webp_bytes,
        "xss.svg": b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        "huge.png": webp_bytes,
    }
    monkeypatch.setattr(
        database_assets,
        "download_file",
        lambda path, visibility: content_by_path[path],
    )

    entities = {
        entity.urlsafe_key: entity
        for entity in (page_with_image, readonly_page, good_upload, svg_upload, huge_upload)
    }
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *ids, request=None: [entities[key] for key in ids if key in entities],
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch_one",
        _fetch_one_from(entities),
    )
    monkeypatch.setattr(
        external_validation.cache,
        "get_details_by_hash",
        lambda hashes: {
            entity.hash: {
                "id": entity.urlsafe_key,
                "name": entity.name,
                "kind": entity.entity_kind,
            }
            for entity in entities.values()
            if entity.hash in hashes
        },
    )
    monkeypatch.setattr(external_plans.Entities, "save", lambda *items: None)

    assert external_api.CONTRACT_VERSION == 12
    report = external_api.create_plan(actor, instructions="Set page cover image.")
    report.input_files = [good_upload]
    proposal = {
        "summary": "Set the cover photo on Existing Photo Page.",
        "confidence": 0.95,
        "actions": [
            {
                "id": "set-cover",
                "type": "set_page_image",
                "data": {
                    "page": f"hash:{page_with_image.hash}",
                    "file": f"hash:{good_upload.hash}",
                },
            }
        ],
    }
    usage = [{"file": f"hash:{good_upload.hash}", "usage": "page_image"}]
    submitted = external_api.submit_plan(
        report,
        actor,
        proposal,
        contract_version=external_api.CONTRACT_VERSION,
        file_usage=usage,
    )
    # Stored proposal carries server-stamped _page_image review annotation.
    stored_action = submitted.proposal["actions"][0]
    assert stored_action["_page_image"] == {
        "replaces_existing": True,
        "content_type": "image/webp",
    }
    # Public projection strips server-only _page_image annotation.
    public_proposal = external_api.public_plan_proposal(submitted, actor)
    assert "_page_image" not in public_proposal["actions"][0]

    # Non-editable target Page is rejected at submit time.
    readonly_proposal = {
        "summary": "Set cover on read-only page.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "set-ro",
                "type": "set_page_image",
                "data": {
                    "page": f"hash:{readonly_page.hash}",
                    "file": f"hash:{good_upload.hash}",
                },
            }
        ],
    }
    with pytest.raises(exceptions.AIException, match="editable Page"):
        external_validation.validate_external_proposal(
            readonly_proposal, report, actor, file_usage=usage
        )

    # SVG upload is rejected by Pillow raster verification at submit time.
    report.input_files = [svg_upload]
    svg_proposal = {
        "summary": "Set SVG as page image.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "set-svg",
                "type": "set_page_image",
                "data": {
                    "page": f"hash:{page_with_image.hash}",
                    "file": f"hash:{svg_upload.hash}",
                },
            }
        ],
    }
    with pytest.raises(exceptions.AIException, match="JPEG, PNG, GIF, or WebP"):
        external_validation.validate_external_proposal(
            svg_proposal,
            report,
            actor,
            file_usage=[{"file": f"hash:{svg_upload.hash}", "usage": "page_image"}],
        )

    # >10 MiB upload is rejected by FileConsumer.PAGE_IMAGE before downloading.
    report.input_files = [huge_upload]
    huge_proposal = {
        "summary": "Set oversized file as page image.",
        "confidence": 0.9,
        "actions": [
            {
                "id": "set-huge",
                "type": "set_page_image",
                "data": {
                    "page": f"hash:{page_with_image.hash}",
                    "file": f"hash:{huge_upload.hash}",
                },
            }
        ],
    }
    with pytest.raises(exceptions.AIException, match="too large for page image"):
        external_validation.validate_external_proposal(
            huge_proposal,
            report,
            actor,
            file_usage=[{"file": f"hash:{huge_upload.hash}", "usage": "page_image"}],
        )


@pytest.mark.unit
def test_external_document_image_validation_and_public_projection(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from lagniappe.core.tools.ai.external import plans as external_plans
    from lagniappe.core.tools.ai.reporting import page_images as page_images_mod
    from lagniappe.core.tools.ai.reporting.proposals import validation as proposal_validation
    from testing.utility.test_entities import TestEntities

    _patch_fake_keys(monkeypatch)
    actor = _test_user("doc-img-actor")
    public_actor = _test_user("doc-img-public")
    public_actor.is_public = True

    buf = BytesIO()
    Image.new("RGB", (6, 6), color=(10, 120, 220)).save(buf, format="PNG")
    valid_png = buf.getvalue()

    editable_page = TestEntities.get(
        "PAGE",
        {"name": "Editable Guide", "hash": "docpageedit1"},
    )
    editable_page.test_spec["assets"] = {
        "image_existing1": {
            "type": "image",
            "path": "docpageedit1_image_existing1.png",
            "visibility": "private",
        }
    }
    editable_page.allowed = lambda action, user=None: True

    readonly_page = TestEntities.get(
        "PAGE",
        {"name": "Readonly Guide", "hash": "docpagero001"},
    )
    readonly_page.allowed = lambda action, user=None: action == Action.VIEW

    def _make_file(name, file_hash, *, raw_bytes, size=None, mimetype="image/png", viewable=True):
        file = TestEntities.get(
            "FILE",
            {
                "name": name,
                "filename": f"{name}.png",
                "hash": file_hash,
                "mimetype": mimetype,
                "size": len(raw_bytes) if size is None else size,
                "assets": {
                    "file": {
                        "type": "file",
                        "path": f"{file_hash}_file.png",
                        "visibility": "private",
                        "size": len(raw_bytes) if size is None else size,
                    }
                },
            },
        )
        file.allowed = lambda action, user=None: viewable and action == Action.VIEW
        asset = SimpleNamespace(
            size=len(raw_bytes) if size is None else size,
            get=lambda data=raw_bytes: data,
            url=f"/assets/{file.urlsafe_key}/file.png",
        )
        file.get_asset = lambda asset_name, _asset=asset: _asset if asset_name == "file" else None
        return file

    staged_upload = _make_file("panel", "docimgstaged", raw_bytes=valid_png)
    workspace_img = _make_file("wiring", "docimgworksp", raw_bytes=valid_png)
    private_img = _make_file("secret", "docimgsecret", raw_bytes=valid_png, viewable=False)
    svg_upload = _make_file(
        "vector",
        "docimgsvg001",
        raw_bytes=b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        mimetype="image/svg+xml",
    )
    corrupt_upload = _make_file(
        "broken",
        "docimgcorrup",
        raw_bytes=b"\x89PNG\r\n\x1a\ncorrupt-bytes",
    )
    huge_upload = _make_file(
        "huge",
        "docimghuge01",
        raw_bytes=valid_png,
        size=11 * 1024 * 1024,
    )

    entities = {
        entity.urlsafe_key: entity
        for entity in (
            editable_page,
            readonly_page,
            staged_upload,
            workspace_img,
            private_img,
            svg_upload,
            corrupt_upload,
            huge_upload,
        )
    }

    monkeypatch.setattr(
        external_contracts,
        "allowed_report_actions",
        lambda _user: (
            "create_page",
            "append_page_document",
            "replace_page_document",
            "needs_review",
        ),
    )
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *ids, **_k: [entities.get(i) for i in ids if i in entities],
    )
    monkeypatch.setattr(
        page_images_mod.Entities,
        "fetch_one",
        lambda ref, **_k: entities.get(ref),
    )
    def hash_details(hashes):
        return {
            entity.hash: {
                "id": entity.urlsafe_key,
                "name": entity.name,
                "kind": entity.entity_kind,
            }
            for entity in entities.values()
            if entity.hash in hashes
        }
    monkeypatch.setattr(external_validation.cache, "get_details_by_hash", hash_details)
    monkeypatch.setattr(
        proposal_validation,
        "normalize_hash_references",
        lambda value, resolved_details=None: _real_normalize_with_details(
            value, hash_details, resolved_details
        ),
    )
    monkeypatch.setattr(external_plans.Entities, "save", lambda *items: None)

    report = external_api.create_plan(actor, instructions="Insert inline document images.")
    report.input_files = [staged_upload]

    contract = external_api.plan_contract(
        report, actor, submit_url="https://example.test/submit", view="full"
    )
    assert contract["contract_version"] == 12
    assert "document_image" in contract["file_usage_schema"]["items"]["properties"]["usage"]["enum"]
    assert contract["file_checklist"][0]["if_document_image"]

    # 1. Valid submission: create_page + replace_page_document with staged document_image,
    # existing viewable workspace File, existing page-owned doc-image:image_*, and an
    # example external URL inside a fenced code block (must NOT falsely fail!).
    valid_proposal = {
        "summary": "Create guide and update existing guide with inline images.",
        "confidence": 0.96,
        "actions": [
            {
                "id": "new-guide",
                "type": "create_page",
                "data": {
                    "name": "New Guide",
                    "document_markdown": (
                        "# New Guide\n\n"
                        f'![Panel](doc-image:hash:{staged_upload.hash} "Main panel")\n\n'
                        f"![Wiring](doc-image:hash:{workspace_img.hash})\n\n"
                        "```markdown\n![CodeExample](https://example.com/in-code.png)\n```"
                    ),
                },
            },
            {
                "id": "update-guide",
                "type": "replace_page_document",
                "data": {
                    "page": f"hash:{editable_page.hash}",
                    "document_markdown": (
                        "![Existing](doc-image:image_existing1)\n\n"
                        f'![New photo](doc-image:hash:{staged_upload.hash} "Added photo")'
                    ),
                },
            },
        ],
    }
    usage = [{"file": f"hash:{staged_upload.hash}", "usage": "document_image"}]
    submitted = external_api.submit_plan(
        report,
        actor,
        valid_proposal,
        contract_version=external_api.CONTRACT_VERSION,
        file_usage=usage,
    )
    # Normalized stored proposal has internal keys; public projection restores hash: tokens.
    assert staged_upload.urlsafe_key in submitted.proposal["actions"][0]["data"]["document_markdown"]
    assert workspace_img.urlsafe_key in submitted.proposal["actions"][0]["data"]["document_markdown"]
    public_prop = external_api.public_plan_proposal(submitted, actor)
    assert f"doc-image:hash:{staged_upload.hash}" in public_prop["actions"][0]["data"]["document_markdown"]
    assert f"doc-image:hash:{workspace_img.hash}" in public_prop["actions"][0]["data"]["document_markdown"]
    assert f"doc-image:{staged_upload.urlsafe_key}" not in public_prop["actions"][0]["data"]["document_markdown"]

    # 2. Arbitrary external / direct image URLs are rejected.
    for bad_md in (
        "![Hotlink](https://evil.example/photo.png)",
        "![Hotlink](http://evil.example/photo.png)",
        '<img src="https://evil.example/raw.png" alt="Raw">',
        "![Data](data:image/png;base64,iVBORw0KGgo=)",
        "![Direct](/assets/somekey/image_123.png)",
    ):
        with pytest.raises(exceptions.AIException, match="External or direct image URLs"):
            external_validation.validate_external_proposal(
                {
                    "summary": "Try external image.",
                    "confidence": 0.8,
                    "actions": [
                        {
                            "id": "bad-ext",
                            "type": "create_page",
                            "data": {"name": "Bad", "document_markdown": bad_md},
                        }
                    ],
                },
                report,
                actor,
                file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
            )

    # 3. Raw internal Datastore keys inside doc-image: are rejected.
    raw_internal_key = (
        "ahVsYWduaWFwcGUtZXhwZXJpbWVudHNyFgsSCWluc3RhbmNlcxiAgIDs8MSCCgw"
    )
    with pytest.raises(exceptions.AIException, match="not internal ids"):
        external_validation.validate_external_proposal(
            {
                "summary": "Raw key.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "bad-key",
                        "type": "create_page",
                        "data": {
                            "name": "Bad",
                            "document_markdown": f"![Key](doc-image:hash:{raw_internal_key})",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
        )

    # 4. Non-File entity hash in doc-image: is rejected.
    with pytest.raises(exceptions.AIException, match="expected file"):
        external_validation.validate_external_proposal(
            {
                "summary": "Page as image.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "bad-kind",
                        "type": "create_page",
                        "data": {
                            "name": "Bad",
                            "document_markdown": f"![Page](doc-image:hash:{editable_page.hash})",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
        )

    # 5. Unviewable workspace File is rejected.
    with pytest.raises(exceptions.AIException, match="inaccessible or unknown"):
        external_validation.validate_external_proposal(
            {
                "summary": "Private file.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "bad-perm",
                        "type": "create_page",
                        "data": {
                            "name": "Bad",
                            "document_markdown": f"![Private](doc-image:hash:{private_img.hash})",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
        )

    # 6. Unknown page-owned doc-image:image_* token and owned tokens on create_page are rejected.
    with pytest.raises(exceptions.AIException, match="New pages cannot reference"):
        external_validation.validate_external_proposal(
            {
                "summary": "Owned token on new page.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "bad-owned-new",
                        "type": "create_page",
                        "data": {
                            "name": "Bad",
                            "document_markdown": "![Old](doc-image:image_existing1)",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
        )

    with pytest.raises(exceptions.AIException, match="Unknown page-owned image token"):
        external_validation.validate_external_proposal(
            {
                "summary": "Missing owned token.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "bad-owned-missing",
                        "type": "replace_page_document",
                        "data": {
                            "page": f"hash:{editable_page.hash}",
                            "document_markdown": "![Missing](doc-image:image_doesnotexist)",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[{"file": f"hash:{staged_upload.hash}", "usage": "evidence"}],
        )

    # 7. SVG, corrupt bytes, and >10 MiB files are rejected at submit time.
    for bad_file, pattern in (
        (svg_upload, "JPEG, PNG, GIF, or WebP"),
        (corrupt_upload, "JPEG, PNG, GIF, or WebP"),
        (huge_upload, "too large for page image"),
    ):
        report.input_files = [bad_file]
        with pytest.raises(exceptions.AIException, match=pattern):
            external_validation.validate_external_proposal(
                {
                    "summary": "Bad image bytes.",
                    "confidence": 0.8,
                    "actions": [
                        {
                            "id": "bad-bytes",
                            "type": "create_page",
                            "data": {
                                "name": "Bad",
                                "document_markdown": f"![Bad](doc-image:hash:{bad_file.hash})",
                            },
                        }
                    ],
                },
                report,
                actor,
                file_usage=[{"file": f"hash:{bad_file.hash}", "usage": "document_image"}],
            )

    # 8. Non-editable Page and public users are rejected.
    report.input_files = [staged_upload]
    with pytest.raises(exceptions.AIException, match="editable Page"):
        external_validation.validate_external_proposal(
            {
                "summary": "Append image to readonly page.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "ro-append",
                        "type": "append_page_document",
                        "data": {
                            "page": f"hash:{readonly_page.hash}",
                            "document_markdown": f"![Panel](doc-image:hash:{staged_upload.hash})",
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=usage,
        )

    with pytest.raises(exceptions.AIException, match="signed-in non-public user"):
        external_validation.validate_external_proposal(
            {
                "summary": "Public user image.",
                "confidence": 0.8,
                "actions": [
                    {
                        "id": "pub-create",
                        "type": "create_page",
                        "data": {
                            "name": "Pub",
                            "document_markdown": f"![Panel](doc-image:hash:{staged_upload.hash})",
                        },
                    }
                ],
            },
            report,
            public_actor,
            file_usage=usage,
        )


def _real_normalize_with_details(value, hash_details_fn, resolved_details):
    from lagniappe.core.tools.ai import references as ai_refs

    hashes = ai_refs._collect_hash_references(value)
    details = hash_details_fn(hashes) if hashes else {}
    if resolved_details is not None:
        resolved_details.update(details)
    replacements = {
        f"hash:{h}": item["id"]
        for h, item in details.items()
        if isinstance(item, dict) and item.get("id")
    }
    if not replacements:
        return value
    return ai_refs._replace_hash_references(value, replacements)


@pytest.mark.unit
def test_named_multi_key_credentials_cap_expiry_updates_and_daily_last_used(monkeypatch):
    now = datetime(2026, 12, 26, 12, tzinfo=UTC)
    user = _test_user("multi-key-owner")
    rows = {}
    touches = []

    def create_row(identifier, user_key, **values):
        assert identifier not in rows
        row = {
            **values,
            "credential_id": identifier,
            "user": user_key,
            "generation": 1,
            "last_used_at": None,
            "active": True,
            "legacy": False,
        }
        rows[identifier] = row
        return row

    def update_row(identifier, user_key, *, name=None, execution_policy=None):
        row = rows.get(identifier)
        if not row or row["user"] != user_key or not row["active"] or row.get("legacy") is not False:
            return None
        if name is not None:
            row["name"] = name
        if execution_policy is not None:
            row["execution_policy"] = execution_policy
        row["generation"] += 1
        return row

    def revoke_row(identifier, user_key, *, revoked_at):
        row = rows.get(identifier)
        if not row or row["user"] != user_key:
            return None
        row["active"] = False
        row["revoked_at"] = revoked_at
        row["generation"] += 1
        row.pop("token_digest", None)
        return row

    def touch_row(identifier, user_key, *, used_at, min_interval):
        row = rows.get(identifier)
        if not row or row["user"] != user_key or not row["active"] or row.get("legacy") is not False:
            return False
        prev = row.get("last_used_at")
        if prev is not None and used_at - prev < min_interval:
            return False
        row["last_used_at"] = used_at
        touches.append((identifier, used_at))
        return True

    monkeypatch.setattr(credential_store, "create_credential", create_row)
    monkeypatch.setattr(credential_store, "update_credential", update_row)
    monkeypatch.setattr(credential_store, "revoke_credential", revoke_row)
    monkeypatch.setattr(credential_store, "touch_credential_last_used", touch_row)
    monkeypatch.setattr(credential_store, "get_credential", lambda ident: rows.get(ident))
    monkeypatch.setattr(
        credential_store,
        "list_credentials",
        lambda ukey: [row for row in rows.values() if row["user"] == ukey],
    )
    monkeypatch.setattr(agent_auth.Entities, "fetch_one", lambda ident, request: user)
    monkeypatch.setattr(CONFIG, "SECRET_KEY", "multi-key-secret")
    monkeypatch.setattr(CONFIG, "AI_ENABLED", True)
    monkeypatch.setattr(CONFIG, "EXTERNAL_AI_ENABLED", True)

    token_a, meta_a = agent_auth.create_credential(
        user, name="Toolbox sync", expiry_preset="never", execution_policy="safe_auto_execute", now=now
    )
    token_b, meta_b = agent_auth.create_credential(
        user, name="Manual CLI", expiry_preset="30d", execution_policy="review_only", now=now + timedelta(seconds=1)
    )
    assert meta_a["id"] != meta_b["id"]
    assert meta_a["expires_at"] is None
    assert meta_a["execution_policy"] == "safe_auto_execute"
    assert meta_b["execution_policy"] == "review_only"
    assert len(agent_auth.list_credentials(user, now=now)) == 2

    # Never-expiring key remains valid years later; 30d key expires after 30 days.
    far_future = now + timedelta(days=400)
    authed_user, authed_meta = agent_auth.authenticate_credential(token_a, now=far_future)
    assert authed_user is user
    assert authed_meta["last_used_at"] == far_future.isoformat()
    assert len(touches) == 1

    # Second auth within 24h does not rewrite last_used_at; auth after 24h does.
    agent_auth.authenticate_credential(token_a, now=far_future + timedelta(hours=2))
    assert len(touches) == 1
    agent_auth.authenticate_credential(token_a, now=far_future + timedelta(hours=25))
    assert len(touches) == 2

    with pytest.raises(agent_auth.AgentAPICredentialError, match="expired"):
        agent_auth.authenticate_credential(token_b, now=now + timedelta(days=31))

    # In-place rename and policy toggle keep the same token working.
    updated = agent_auth.update_credential(
        user, meta_a["id"], name="Toolbox daily", execution_policy="review_only", now=now
    )
    assert updated["name"] == "Toolbox daily"
    assert updated["execution_policy"] == "review_only"
    assert agent_auth.authenticate_credential(token_a, now=now)[1]["execution_policy"] == "review_only"

    # Individual revocation isolates keys.
    agent_auth.revoke_credential_by_id(user, meta_b["id"], now=now)
    with pytest.raises(agent_auth.AgentAPICredentialError):
        agent_auth.authenticate_credential(token_b, now=now)
    assert agent_auth.authenticate_credential(token_a, now=now)[0] is user

    # Cap at 10 active keys.
    for idx in range(9):
        agent_auth.create_credential(user, name=f"Key {idx}", expiry_preset="90d", now=now)
    assert len(agent_auth.list_credentials(user, now=now)) == 10
    with pytest.raises(agent_auth.AgentAPICredentialError, match="at most 10"):
        agent_auth.create_credential(user, name="Key overflow", now=now)

    # Legacy single-key record is visible in list_credentials, rejects edit, and can be revoked by id.
    legacy_id = agent_auth.credential_id(user)
    rows[legacy_id] = {
        "credential_id": legacy_id,
        "user": user.key,
        "generation": 1,
        "token_digest": "legacy-digest",
        "display_prefix": f"lgn_{legacy_id[:8]}…",
        "issued_at": now,
        "expires_at": now + timedelta(days=10),
        "active": True,
    }
    with pytest.raises(agent_auth.AgentAPICredentialError, match="Legacy"):
        agent_auth.update_credential(user, legacy_id, name="Nope", now=now)
    revoked_legacy = agent_auth.revoke_credential_by_id(user, legacy_id, now=now)
    assert revoked_legacy["active"] is False


@pytest.mark.unit
def test_connector_skill_markdown_covers_two_phase_workflow_and_invariants():
    from lagniappe.core.tools.ai.external.connector_guidance import (
        EXTERNAL_CONNECTOR_GUIDELINES,
        connector_skill_markdown,
    )

    skill = connector_skill_markdown("https://workspace.example.test/api/v1")
    assert "name: lagniappe-connector" in skill
    assert "https://workspace.example.test/api/v1" in skill
    assert "$LAGNIAPPE_API_KEY" in skill
    assert EXTERNAL_CONNECTOR_GUIDELINES in skill
    for marker in (
        "Phase 1",
        "Phase 2",
        "TaskHistory",
        "readonly = True",
        "24–48 hours",
        "get_task_history",
        "contract_version",
        'notify: "on_failure"',
        "DELETE /api/v1/plans/{id}",
        "safe_auto_execute",
        "review_only",
        "Two-Way Category Page Connectors (Upsert & Delta Pull)",
        "POST /api/v1/tools/search_entities",
        "POST /api/v1/tools/get_entities",
        '{"results": [{"entity": ...}], "schemas": {...}}',
        "POST /api/v1/tools/query_workspace_filter",
        "include_document: false",
        "next_cursor",
        "POST /api/v1/plans/{id}/uploads/from-url",
        "set_page_image",
        "POST /api/v1/tools/get_schema",
    ):
        assert marker in skill


