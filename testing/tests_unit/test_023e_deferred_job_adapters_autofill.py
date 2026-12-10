"""Focused deferred-job behavior tests."""

from types import SimpleNamespace

import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    DeferredJobPhase,
    FetchReason,
)
from lagniappe.core.mixins.submitter import SubmitterMixin
from lagniappe.core.properties.deferred_job_request import RequestFingerprint
from lagniappe.core.tools.deferred_jobs.adapters import autofill as autofill_adapters

pytestmark = pytest.mark.unit


def test_autofill_lifetime_uses_four_minute_total_budget():
    assert autofill_adapters.AutofillAdapter.max_lifetime_seconds == 4 * 60


def test_snapshot_checkpoint_needs_proposal_but_not_file_attachment():
    adapter = autofill_adapters.AutofillAdapter()
    context = SimpleNamespace(
        parameters={"snapshot": {"version": 1}, "upload_record": {"token": "signed"}},
        checkpoint={"submission": {"subject": "draft"}, "proposal": {"values": {"subject": "AI"}}},
    )
    assert adapter.checkpoint_ready(context)
    context.checkpoint.pop("proposal")
    assert not adapter.checkpoint_ready(context)


def test_autofill_revision_tracks_only_form_apply_state():
    class Target(SubmitterMixin):
        pass

    target = Target()
    target.form = SimpleNamespace(
        urlsafe_key="form-key",
        version="form-version-one",
        schema=[{"id": "field-one"}, {"id": "name"}],
    )
    target.db = {
        "schema_version": "schema-one",
        "default_submission": {"field-one": "default"},
    }
    target.name = "Original name"
    target.description = "Unmirrored description"
    target.properties = SimpleNamespace(
        submission=SimpleNamespace(value={"field-one": "answer"})
    )

    original = target.autofill_revision
    target.unrelated_task_setting = "changed"
    target.description = "Still unmirrored"
    assert target.autofill_revision == original

    target.properties.submission.value = {"field-one": "new answer"}
    submission_revision = target.autofill_revision
    assert submission_revision != original

    target.name = "Renamed"
    assert target.autofill_revision != submission_revision

    target.name = "Original name"
    target.form.version = "form-version-two"
    assert target.autofill_revision != original


def test_autofill_status_is_visible_to_target_editor(monkeypatch):
    actor = SimpleNamespace(urlsafe_key="editor-key")
    checked = []
    fetches = []

    class Target:
        def allowed(self, action, *, user):
            checked.append((action, user))
            return True

    target = Target()
    monkeypatch.setattr(autofill_adapters.Entities, "PAGE", Target)
    monkeypatch.setattr(autofill_adapters.Entities, "TASK", type(None))

    def fetch_one(key, request):
        fetches.append(request)
        return target if key == "target-key" else None

    monkeypatch.setattr(autofill_adapters.Entities, "fetch_one", fetch_one)
    job = SimpleNamespace(inputs={"target": {"id": "target-key"}})

    assert autofill_adapters.AutofillAdapter().can_view_status(job, actor)
    assert len(checked) == 1
    assert checked[0][1] is actor
    assert fetches[0].reason is FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION


def test_autofill_terminal_cleanup_releases_target_lock(monkeypatch):
    target = SimpleNamespace(urlsafe_key="page-key", deferred_job=None)
    context = SimpleNamespace(
        job=SimpleNamespace(
            parameters={},
            urlsafe_key="job-key",
            inputs={"target": {"id": "page-key"}},
        ),
        parameters={},
        input=lambda name: target if name == "target" else None,
    )
    released = []
    monkeypatch.setattr(
        autofill_adapters.Entities,
        "PAGE",
        type(target),
    )
    monkeypatch.setattr(
        autofill_adapters.Entities,
        "fetch_one",
        lambda key, **_kwargs: target if key == "page-key" else None,
    )
    monkeypatch.setattr(
        autofill_adapters,
        "deferred_job_lock_key",
        lambda current: f"lock:{getattr(current, 'urlsafe_key', current)}",
    )
    monkeypatch.setattr(
        autofill_adapters.database_deferred_jobs,
        "release_deferred_job_lock",
        lambda *values: released.append(values),
    )

    adapter = autofill_adapters.AutofillAdapter()
    adapter.cleanup(context, terminal=False)
    assert released == []

    adapter.cleanup(context, terminal=True)
    assert released == [("lock:page-key", "job-key")]

    missing_context = SimpleNamespace(
        job=SimpleNamespace(
            parameters={},
            urlsafe_key="missing-job-key",
            inputs={"target": {"id": "deleted-page-key"}},
        ),
        parameters={},
        input=lambda _name: None,
    )
    adapter.cleanup(missing_context, terminal=True)
    assert released[-1] == ("lock:deleted-page-key", "missing-job-key")


def test_autofill_fails_closed_without_snapshot_and_fingerprints_revision():
    adapter = autofill_adapters.AutofillAdapter()
    missing_context = SimpleNamespace(
        actor=SimpleNamespace(access=lambda _req: True),
        job=SimpleNamespace(db={}),
        parameters={},
        checkpoint={},
        input=lambda _name: None,
        set_phase=lambda _phase: None,
        ensure_active=lambda: None,
    )
    missing_spec = SimpleNamespace(inputs={"target": SimpleNamespace()}, parameters={})
    missing_job = SimpleNamespace(urlsafe_key="job", idempotency_key="op", status_revision=1)

    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.start_writes(missing_spec, missing_job)
    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.authorize(missing_context)
    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.validate_apply(missing_context)
    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.prepare(missing_context)
    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.inspect(missing_context)
    with pytest.raises(exceptions.ValidationError, match="snapshot"):
        adapter.apply(missing_context)
    assert not adapter.checkpoint_ready(missing_context)

    first = RequestFingerprint.create(
        job_type="autofill",
        actor="user-1",
        authorization={"policy": "autofill", "actor": "user-1", "inputs": {}},
        inputs={"target": {"kind": "page", "id": "page-1"}},
        parameters={"snapshot": {"version": 1, "revision": "rev-1"}},
        client={},
    )
    second = RequestFingerprint.create(
        job_type="autofill",
        actor="user-1",
        authorization={"policy": "autofill", "actor": "user-1", "inputs": {}},
        inputs={"target": {"kind": "page", "id": "page-1"}},
        parameters={"snapshot": {"version": 1, "revision": "rev-2"}},
        client={},
    )
    assert first != second


def test_autofill_snapshot_passes_prompt_and_staged_original_to_model(monkeypatch):
    adapter = autofill_adapters.AutofillAdapter()
    actor = SimpleNamespace()
    target = SimpleNamespace()
    upload_record = {"token": "retry-staged-upload"}
    upload = SimpleNamespace(
        content_type="text/plain", visibility="private", path="qa/retry-evidence.txt",
    )
    verified = []
    monkeypatch.setattr(
        autofill_adapters.storage_assets,
        "verify_direct_upload",
        lambda record, **options: verified.append((record, options)) or upload,
    )
    monkeypatch.setattr(
        autofill_adapters.DATA,
        "bucket",
        lambda visibility: SimpleNamespace(name="qa-private-bucket"),
    )
    captured = {}
    prompt = object()

    def build_prompt(**data):
        captured.update(data)
        return prompt

    def generate(model_prompt, **options):
        assert model_prompt is prompt
        assert options["entity"] is target
        return {"field-one": "Suggested answer"}

    monkeypatch.setattr(autofill_adapters.ai_autofill, "form_autofill_prompt", build_prompt)
    monkeypatch.setattr(autofill_adapters.ai_autofill, "generate_autofilled_submission", generate)
    monkeypatch.setattr(
        autofill_adapters.form_review,
        "prepare_proposal",
        lambda *_args: {"values": {"field-one": "Suggested answer"}},
    )
    phases = []
    context = SimpleNamespace(
        actor=actor,
        parameters={
            "snapshot": {"prompt": {
                "user_context": "Use the original evidence and keep other fields.",
                "submission": {"field-one": "Current retry draft"},
                "schema": [{"id": "field-one", "type": "input", "input": "text"}],
            }},
            "upload_record": upload_record,
        },
        input=lambda name: target if name == "target" else None,
        set_phase=lambda phase: phases.append(phase),
    )

    result = adapter.prepare(context)

    assert captured["user_context"] == "Use the original evidence and keep other fields."
    assert captured["submission"]["field-one"] == "Current retry draft"
    assert captured["original_file_parts"] == [{
        "uri": "gs://qa-private-bucket/qa/retry-evidence.txt",
        "mime_type": "text/plain",
    }]
    assert verified[0][0] == upload_record
    assert verified[0][1]["max_age"] is None
    assert result["submission"] == {"field-one": "Suggested answer"}
    assert phases == [
        DeferredJobPhase.PREPARING_INPUTS,
        DeferredJobPhase.GENERATING,
        DeferredJobPhase.VALIDATING,
    ]
