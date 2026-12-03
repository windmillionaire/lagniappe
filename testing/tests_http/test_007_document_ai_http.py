"""HTTP-layer contract tests for deferred editor document-AI job submission."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lagniappe.core.definitions import AI, DeferredJobType
from lagniappe.core.entities import Entities
from lagniappe.core.tools.deferred_jobs import service as deferred_service
from lagniappe.web import app, deferred_document_ai
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.http


@pytest.mark.parametrize(
    "entity_kind,field,expected_destination_prefix",
    [
        ("PAGE", None, "document:CollaborativeDocument"),
        ("FORM", "html_1", "form:"),
    ],
)
def test_start_document_ai_job_populates_both_source_and_destination(
    monkeypatch, entity_kind, field, expected_destination_prefix
):
    TestEntities.initialize(Entities)
    user = TestEntities.get(
        "USER",
        {"hash": "doc-ai-user", "ai_access": AI.CREATE.value},
    )
    entity = TestEntities.get(entity_kind, {"hash": f"target-{entity_kind.lower()}"})
    captured_specs = []

    def fake_start(spec):
        # Enforce the exact routing invariant from DeferredJobService.start.
        assert bool(spec.client.get("source_widget")) == bool(
            spec.client.get("destination")
        )
        assert spec.job_type is DeferredJobType.DOCUMENT_AI
        captured_specs.append(spec)
        fake_job = SimpleNamespace(urlsafe_key="job-doc-ai-1", status_revision=0)
        return fake_job, None

    monkeypatch.setattr(deferred_service.DeferredJobs, "start", fake_start)
    monkeypatch.setattr(
        deferred_service.DeferredJobs,
        "statuses",
        lambda keys, _actor: [
            {
                "key": keys[0],
                "type": "document-ai",
                "status": "queued",
                "phase": "queued",
                "phase_label": "Waiting to start",
                "revision": 0,
                "terminal": False,
                "elapsed_seconds": 0,
                "can_cancel": True,
                "operation_id": "op-1",
                "source_widget": captured_specs[-1].client["source_widget"],
            }
        ],
    )

    with app.test_request_context("/"):
        response, status_code = deferred_document_ai.start_document_ai_job(
            entity,
            user,
            kind="text",
            prompt="Tell me how this business started",
            mode="replace",
            field=field,
        )

    assert status_code == 200
    payload = response.get_json()
    assert payload["deferred"] is True
    assert payload["operation"] == "job-doc-ai-1"
    assert len(captured_specs) == 1
    client_meta = captured_specs[0].client
    assert client_meta["source_widget"].startswith("document-ai:text")
    assert client_meta["destination"].startswith(expected_destination_prefix)


def test_sync_document_skips_eager_seed_on_warm_edit_and_touch_parent_only(monkeypatch):
    from lagniappe.web.routes.home import sync as sync_route

    apply_calls = []
    advanced = []
    user = SimpleNamespace(details={"hash": "user-1", "name": "Alice"})
    entity = SimpleNamespace(
        properties=SimpleNamespace(document=SimpleNamespace(fingerprint="fp-1"))
    )

    def forbid_seed(_entity):
        raise AssertionError("Warm sync and touch-parent-only sync must not eagerly seed GCS")

    def forbid_current_state(*_args, **_kwargs):
        raise AssertionError("_sync_document must not run a separate current_document_state pre-read")

    def fake_apply(sync_id, **kwargs):
        apply_calls.append((sync_id, kwargs))
        assert callable(kwargs["seed"])
        return {
            "generation": kwargs["generation"],
            "revision": 1,
            "fingerprint": kwargs["durable_fingerprint"],
            "checkpoint_accepted": False,
        }

    monkeypatch.setattr(sync_route, "_document_seed", forbid_seed)
    monkeypatch.setattr(sync_route.documents, "current_document_state", forbid_current_state)
    monkeypatch.setattr(sync_route.cache, "apply_document_update", fake_apply)
    monkeypatch.setattr(sync_route, "current_user", user)
    monkeypatch.setattr(sync_route.Entities, "advance_document_parent", lambda target: advanced.append(target))

    with app.test_request_context("/l/sync", method="POST"):
        warm = sync_route._sync_document(
            {"sync_id": "p:document", "generation": "gen-1", "revision": 0, "update": "delta-1"},
            entity,
        )
        touch_only = sync_route._sync_document(
            {"sync_id": "p:document", "generation": "gen-1", "revision": 1, "touch_parent": True},
            entity,
        )

    assert len(apply_calls) == 1
    assert apply_calls[0][1]["reconcile"] is True
    assert apply_calls[0][1]["durable_fingerprint"] == "fp-1"
    assert warm == {
        "sync_id": "p:document",
        "generation": "gen-1",
        "revision": 1,
        "fingerprint": "fp-1",
        "checkpoint_accepted": False,
        "checkpoint_persisted": False,
        "entity_touched": False,
    }
    assert touch_only == {
        "sync_id": "p:document",
        "generation": "gen-1",
        "revision": 1,
        "fingerprint": "fp-1",
        "checkpoint_accepted": False,
        "checkpoint_persisted": False,
        "entity_touched": True,
    }
    assert advanced == [entity]
