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
