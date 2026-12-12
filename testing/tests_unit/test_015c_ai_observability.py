"""Unit coverage for privacy-bounded AI generation observability."""

from datetime import datetime, timedelta, UTC
import json
from types import SimpleNamespace
import uuid

import pytest

from lagniappe.core import exceptions
from lagniappe.core.tools.ai import core as ai_core
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.ai import observability
from lagniappe.core.tools.ai.prompt import Prompt
from lagniappe.core.tools.database import analytics as analytics_database
from lagniappe.core.tools.deferred_jobs.control import DeferredExecutionControl


pytestmark = pytest.mark.unit


EXPECTED_SUMMARY_FIELDS = {
    "active_provider_stage",
    "cached_tokens",
    "calls_per_round",
    "correlation_id",
    "created",
    "deferred_contract_version",
    "deferred_job_attempt",
    "deferred_job_type",
    "duration_ms",
    "provider_duration_ms",
    "tool_duration_ms",
    "claim_check_duration_ms",
    "progress_write_duration_ms",
    "telemetry_write_duration_ms",
    "claim_checks",
    "progress_writes",
    "telemetry_writes",
    "round_timings",
    "empty_response_retries",
    "exact_call_cache_hits",
    "location",
    "model_tier",
    "original_file_count",
    "outcome",
    "output_tokens",
    "prompt_contract_id",
    "prompt_contract_version",
    "prompt_tokens",
    "provider_requests",
    "provider_responses",
    "provider_result_chars",
    "resolved_model",
    "requested_thinking_level",
    "service_tier",
    "stage",
    "state",
    "structured_final_used",
    "success",
    "surfaced_quota_stages",
    "telemetry_id",
    "telemetry_schema_version",
    "terminal_error_category",
    "terminal_error_class",
    "thought_tokens",
    "tool_calls",
    "tool_names",
    "tool_result_chars",
    "tool_rounds",
    "total_tokens",
    "traffic_types",
    "updated",
    "validated_result_chars",
    "workflow",
}


def _response(text=None, *, calls=(), usage=None):
    parts = [SimpleNamespace(text=text)] if text is not None else []
    return SimpleNamespace(
        function_calls=list(calls),
        candidates=[
            SimpleNamespace(
                finish_reason=None,
                content=SimpleNamespace(parts=parts),
            )
        ],
        usage_metadata=usage,
    )


def _usage(multiplier=1, traffic="ON_DEMAND"):
    return SimpleNamespace(
        prompt_token_count=10 * multiplier,
        cached_content_token_count=2 * multiplier,
        candidates_token_count=5 * multiplier,
        thoughts_token_count=1 * multiplier,
        total_token_count=16 * multiplier,
        traffic_type=traffic,
    )


def _capture(monkeypatch):
    persisted = []
    pruned = []
    monkeypatch.setattr(observability.CONFIG, "AI_OBSERVABILITY", True, raising=False)
    monkeypatch.setattr(
        observability,
        "_write_summary",
        lambda summary: persisted.append(summary.payload()),
    )
    monkeypatch.setattr(
        observability,
        "prune_old_records",
        lambda: pruned.append(True),
    )
    monkeypatch.setattr(
        ai_core,
        "runtime_ai_settings",
        lambda: {
            "AI_MODEL": "runtime-primary",
            "AI_UTILITY_MODEL": "runtime-utility",
            "AI_IMAGE_MODEL": "runtime-image",
            "AI_LOCATION": "us-central1",
        },
    )
    return persisted, pruned


@pytest.mark.unit
def test_generation_summary_aggregates_visible_calls_and_redacts_payload(
    monkeypatch,
):
    persisted, pruned = _capture(monkeypatch)
    sentinel = "PRIVATE-SENTINEL-DO-NOT-STORE"
    function_call = SimpleNamespace(
        name="get_file",
        args={"id": sentinel},
    )
    unknown_call = SimpleNamespace(name=sentinel, args={"private": sentinel})
    responses = iter(
        (
            _response(calls=[function_call, unknown_call], usage=_usage()),
            _response(calls=[function_call, unknown_call], usage=_usage()),
            _response(text="intermediate", usage=_usage()),
            _response(
                text=json.dumps({"summary": sentinel}),
                usage=_usage(),
            ),
        )
    )

    class Models:
        def generate_content(self, *, model, contents, config):
            return next(responses)

    monkeypatch.setitem(
        ai_functions.HANDLERS,
        "get_file",
        lambda args, user: (
            {"content": sentinel},
            [{"uri": f"gs://private/{sentinel}", "mime_type": "text/plain"}],
        ),
    )
    prompt = Prompt(sentinel, user=SimpleNamespace(), type="ai report")
    prompt.enable_tools("get_file")
    prompt.set_thinking_level("MEDIUM")
    prompt.set_model_tier("utility")
    prompt.set_service_tier("priority")
    prompt.set_output_format("JSON")
    prompt.set_response_schema(
        {
            "type": "object",
            "properties": {"summary": {"type": "string"}},
        }
    )
    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=Models())

    with observability.ai_execution_context(
        job_type="report-ask",
        attempt=3,
        contract_version=1,
    ):
        result = generator.generate_content(
            prompt,
            validator=lambda value: {**value, "validated": True},
        )

    assert result == {"summary": sentinel, "validated": True}
    assert len(persisted) == 1
    assert pruned == [True]
    summary = persisted[0]
    assert set(summary) == EXPECTED_SUMMARY_FIELDS
    assert sentinel not in json.dumps(summary, default=str)
    uuid.UUID(summary["correlation_id"])
    assert summary["workflow"] == "reports"
    assert summary["stage"] == "planning"
    assert summary["prompt_contract_id"] == "ai-report"
    assert summary["requested_thinking_level"] == "MEDIUM"
    assert summary["resolved_model"] == "runtime-utility"
    assert summary["location"] == "us-central1"
    assert summary["model_tier"] == "utility"
    assert summary["service_tier"] == "priority"
    assert summary["deferred_job_type"] == "report-ask"
    assert summary["deferred_job_attempt"] == 3
    assert summary["deferred_contract_version"] == 1
    assert summary["provider_requests"] == 4
    assert summary["provider_responses"] == 4
    assert summary["structured_final_used"] is True
    assert summary["tool_rounds"] == 2
    assert summary["calls_per_round"] == [2, 2]
    assert summary["tool_calls"] == 4
    assert summary["tool_names"] == ["get_file", "get_file"]
    assert summary["exact_call_cache_hits"] == 2
    assert summary["tool_result_chars"] > 0
    assert summary["original_file_count"] == 2
    assert summary["prompt_tokens"] == 40
    assert summary["cached_tokens"] == 8
    assert summary["output_tokens"] == 20
    assert summary["thought_tokens"] == 4
    assert summary["total_tokens"] == 64
    assert summary["traffic_types"] == ["on_demand"]
    assert summary["provider_result_chars"] > 0
    assert summary["validated_result_chars"] > summary["provider_result_chars"]
    assert summary["outcome"] == "normalized"
    assert summary["success"] is True


@pytest.mark.parametrize("marked_outcome", [None, "local_repair", "model_repair"])
def test_ask_formatting_is_normalization_and_preserves_explicit_repairs(
    monkeypatch, marked_outcome
):
    from lagniappe.core.tools.ai.reporting.proposals.validation import validate_proposal

    persisted, _ = _capture(monkeypatch)
    answer = {
        "summary": "Inventory checked",
        "confidence": 1, "actions": [],
        "answer_markdown": "**Pens**: 0; Tape: missing.",
    }

    class Models:
        def generate_content(self, **kwargs):
            return _response(text=json.dumps(answer), usage=_usage())

    def validate(value):
        if marked_outcome:
            observability.mark_outcome(marked_outcome)
        return validate_proposal(value)

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=Models())
    prompt = Prompt("Inspect inventory", type="ai report").set_output_format("JSON")
    result = generator.generate_content(prompt, validator=validate)

    assert "<strong>Pens</strong>" in result["answer_html"]
    assert "answer_markdown" not in result
    assert result["actions"] == []
    assert result["issues"] == []
    assert persisted[-1]["success"] is True
    assert persisted[-1]["outcome"] == (marked_outcome or "normalized")
    assert persisted[-1]["provider_requests"] == 1
    dashboard = observability.aggregate_records(persisted)
    workflow = next(group for group in dashboard["groups"] if group["field"] == "workflow")
    expected_label = {
        None: "Formatted / normalized",
        "local_repair": "Locally adjusted",
        "model_repair": "Model repair",
    }[marked_outcome]
    assert workflow["rows"][0]["outcomes"] == [{"name": expected_label, "count": 1}]


@pytest.mark.unit
def test_generation_summary_records_empty_retry_and_bounded_quota_error(monkeypatch):
    persisted, _ = _capture(monkeypatch)

    class EmptyThenText:
        def __init__(self):
            self.calls = 0

        def generate_content(self, *, model, contents, config):
            self.calls += 1
            if self.calls == 1:
                return _response()
            return _response(text="Recovered")

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=EmptyThenText())
    prompt = Prompt("private", type="document text").set_output_format("TEXT")
    assert generator.generate_content(prompt) == "Recovered"
    assert persisted[-1]["empty_response_retries"] == 1
    assert persisted[-1]["provider_requests"] == 2
    assert persisted[-1]["service_tier"] == "standard"

    class UnknownProviderExplosion(Exception):
        code = 429
        status = "RESOURCE_EXHAUSTED"

    class QuotaModels:
        def generate_content(self, *, model, contents, config):
            raise UnknownProviderExplosion("private provider message")

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=QuotaModels())
    with pytest.raises(exceptions.AIQuotaError):
        generator.generate_content(prompt)

    quota = persisted[-1]
    assert quota["surfaced_quota_stages"] == ["initial"]
    assert quota["terminal_error_category"] == "quota"
    assert quota["terminal_error_class"] == "quota"
    assert "private provider message" not in json.dumps(quota, default=str)

    resolution_error = RuntimeError("private model resolution failure")
    monkeypatch.setattr(
        ai_core,
        "runtime_ai_settings",
        lambda: (_ for _ in ()).throw(resolution_error),
    )
    with pytest.raises(RuntimeError) as caught:
        generator.generate_content(prompt)
    assert caught.value is resolution_error
    resolution = persisted[-1]
    assert resolution["resolved_model"] == "unknown"
    assert resolution["provider_requests"] == 0
    assert "private model resolution failure" not in json.dumps(
        resolution,
        default=str,
    )


def test_deferred_generation_overwrites_correlated_live_snapshots(monkeypatch):
    persisted, pruned = _capture(monkeypatch)

    class Models:
        def generate_content(self, *, model, contents, config):
            return _response(text="PRIVATE-GENERATED-RESULT", usage=_usage())

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=Models())
    prompt = Prompt(
        "PRIVATE-PROMPT-CONTENT",
        type="ai report",
    ).set_output_format("TEXT")

    with observability.ai_execution_context(
        job_type="report-ask",
        attempt=2,
        contract_version=2,
        telemetry_id="opaque-telemetry-id",
    ):
        assert generator.generate_content(prompt) == "PRIVATE-GENERATED-RESULT"

    assert len(persisted) >= 4
    assert len({record["correlation_id"] for record in persisted}) == 1
    assert all(record["telemetry_id"] == "opaque-telemetry-id" for record in persisted)
    assert persisted[0]["state"] == "running"
    assert any(
        record["active_provider_stage"] == "initial" for record in persisted[:-1]
    )
    assert persisted[-1]["state"] == "complete"
    assert persisted[-1]["active_provider_stage"] == "complete"
    assert persisted[-1]["success"] is True
    assert pruned == [True]
    assert "PRIVATE-PROMPT-CONTENT" not in json.dumps(persisted, default=str)
    assert "PRIVATE-GENERATED-RESULT" not in json.dumps(persisted, default=str)


def test_generation_attributes_nested_control_and_live_writes_to_their_own_clocks(monkeypatch):
    persisted, _ = _capture(monkeypatch)
    clock_ns = 0

    def spend(ms):
        nonlocal clock_ns
        clock_ns += ms * 1_000_000
        return True

    monkeypatch.setattr(observability, "time", SimpleNamespace(
        monotonic=lambda: clock_ns / 1_000_000_000,
        monotonic_ns=lambda: clock_ns,
    ))

    def write(summary):
        persisted.append(summary.payload())
        spend(7)

    monkeypatch.setattr(observability, "_write_summary", write)
    control = DeferredExecutionControl(
        deadline_at=datetime.now(UTC) + timedelta(minutes=5),
        active_check=lambda: spend(3),
        progress_callback=lambda progress: spend(5),
    )
    calls = [SimpleNamespace(name="get_entity", args={"id": key}) for key in ("first", "second")]
    responses = iter((_response(calls=calls), _response(text="done")))

    class Models:
        def generate_content(self, **kwargs):
            control.ensure_active()
            spend(11)
            return next(responses)

    def handler(args, user):
        spend(13)
        return {"found": True}

    monkeypatch.setitem(ai_functions.HANDLERS, "get_entity", handler)
    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=Models())
    prompt = Prompt("measure", user=SimpleNamespace(), type="ai report").set_output_format("TEXT")
    prompt.enable_tools("get_entity")
    with observability.ai_execution_context(telemetry_id="timed", execution_control=control):
        assert generator.generate_content(prompt) == "done"

    summary = persisted[-1]
    assert summary["provider_duration_ms"] == 22
    assert summary["tool_duration_ms"] == 26
    assert (summary["claim_checks"], summary["claim_check_duration_ms"]) == (10, 30)
    assert (summary["progress_writes"], summary["progress_write_duration_ms"]) == (3, 15)
    assert (summary["telemetry_writes"], summary["telemetry_write_duration_ms"]) == (6, 42)
    assert summary["duration_ms"] == 135
    first, final = summary["round_timings"]
    assert first == {
        "provider_stage": "initial", "requested_tool_calls": 2,
        "provider_duration_ms": 11, "tool_duration_ms": 26,
        "claim_checks": 7, "claim_check_duration_ms": 21,
        "progress_writes": 2, "progress_write_duration_ms": 10,
        "telemetry_writes": 3, "telemetry_write_duration_ms": 21,
    }
    assert final["provider_stage"] == "tool"
    assert final["requested_tool_calls"] == final["tool_duration_ms"] == 0
    assert final["provider_duration_ms"] == 11


@pytest.mark.unit
def test_nested_model_repair_gets_its_own_summary(monkeypatch):
    persisted, _ = _capture(monkeypatch)
    responses = iter(
        (
            _response(text='{"value":"invalid"}', usage=_usage()),
            _response(text='{"value":"repaired"}', usage=_usage()),
        )
    )

    class Models:
        def generate_content(self, *, model, contents, config):
            return next(responses)

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=Models())
    source_prompt = Prompt("private", type="ai report").set_output_format("JSON")
    repair_prompt = Prompt(
        "private repair",
        type="ai report",
    ).set_output_format("JSON")

    def repair(_value):
        observability.mark_outcome("model_repair")
        return generator.generate_content(repair_prompt)

    assert generator.generate_content(source_prompt, validator=repair) == {
        "value": "repaired"
    }
    assert len(persisted) == 2
    nested, initiating = persisted
    assert nested["stage"] == "planning"
    assert nested["outcome"] == "not_validated"
    assert initiating["stage"] == "planning"
    assert initiating["outcome"] == "model_repair"
    assert nested["correlation_id"] != initiating["correlation_id"]

    class FallbackModels:
        def generate_content(self, *, model, contents, config):
            return _response(text='{"value":"review"}', usage=_usage())

    fallback_generator = ai_core.GenAI()
    fallback_generator._client = SimpleNamespace(models=FallbackModels())

    def review_fallback(value):
        observability.mark_outcome("model_repair")
        observability.mark_outcome("review_fallback")
        return value

    assert fallback_generator.generate_content(
        source_prompt,
        validator=review_fallback,
    ) == {"value": "review"}
    assert persisted[-1]["outcome"] == "review_fallback"


@pytest.mark.unit
def test_observability_failures_never_change_generation_result_or_error(monkeypatch):
    warnings = []

    def record_warning(message, *args, **kwargs):
        warnings.append((message, args, kwargs))

    monkeypatch.setattr(observability.LOGGER, "warning", record_warning)
    monkeypatch.setattr(
        ai_core,
        "runtime_ai_settings",
        lambda: {
            "AI_MODEL": "model",
            "AI_UTILITY_MODEL": "utility",
            "AI_LOCATION": "global",
        },
    )
    prompt = Prompt("private", type="document text").set_output_format("TEXT")

    class SuccessModels:
        def generate_content(self, *, model, contents, config):
            return _response(text="Success")

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=SuccessModels())
    monkeypatch.setattr(observability.CONFIG, "AI_OBSERVABILITY", False, raising=False)
    monkeypatch.setattr(
        observability,
        "_write_summary",
        lambda summary: pytest.fail("disabled collection wrote a record"),
    )
    assert generator.generate_content(prompt) == "Success"
    assert warnings == []

    monkeypatch.setattr(observability.CONFIG, "AI_OBSERVABILITY", True, raising=False)
    monkeypatch.setattr(
        observability,
        "_write_summary",
        lambda summary: (_ for _ in ()).throw(RuntimeError("write failed")),
    )
    assert generator.generate_content(prompt) == "Success"

    monkeypatch.setattr(observability, "_write_summary", lambda summary: None)
    monkeypatch.setattr(
        observability,
        "prune_old_records",
        lambda: (_ for _ in ()).throw(RuntimeError("prune failed")),
    )
    assert generator.generate_content(prompt) == "Success"

    original = RuntimeError("original provider failure")

    class ErrorModels:
        def generate_content(self, *, model, contents, config):
            raise original

    generator = ai_core.GenAI()
    generator._client = SimpleNamespace(models=ErrorModels())
    with pytest.raises(RuntimeError) as caught:
        generator.generate_content(prompt)
    assert caught.value is original
    assert len(warnings) == 3
    assert "persist" in warnings[0][0].lower()
    assert all("prune" in message.lower() for message, _args, _kwargs in warnings[1:])
    assert all(kwargs == {"exc_info": True} for _message, _args, kwargs in warnings)


class _Entity(dict):
    def __init__(self, *, key, exclude_from_indexes=()):
        super().__init__()
        self.key = key
        self.exclude_from_indexes = tuple(exclude_from_indexes)


class _Key:
    def __init__(self, kind, name):
        self.kind = kind
        self.name = name


class _Query:
    def __init__(self, records):
        self.records = records
        self.filters = []
        self.order = []
        self.keys_only_called = False
        self.limit = None

    def add_filter(self, *, filter):
        self.filters.append(filter)

    def keys_only(self):
        self.keys_only_called = True

    def fetch(self, *, limit):
        self.limit = limit
        return self.records[:limit]


@pytest.mark.unit
def test_summary_persistence_uses_uuid_key_and_bounded_pruning(monkeypatch):
    old_records = [SimpleNamespace(key=f"old-{index}") for index in range(700)]
    query = _Query(old_records)

    class Datastore:
        def __init__(self):
            self.put_record = None
            self.deleted = []

        def key(self, kind, name):
            return _Key(kind, name)

        def entity(self, *, key, exclude_from_indexes=()):
            return _Entity(key=key, exclude_from_indexes=exclude_from_indexes)

        def put(self, record):
            self.put_record = record

        def query(self, *, kind):
            assert kind == analytics_database.KINDS.ai_observability.value
            return query

        def delete_multi(self, keys):
            self.deleted.extend(keys)

    datastore = Datastore()
    monkeypatch.setattr(
        analytics_database,
        "DATA",
        SimpleNamespace(datastore=datastore),
    )
    identifier = str(uuid.uuid4())
    summary = observability.GenerationSummaryV1(
        correlation_id=identifier,
        created=datetime.now(UTC),
        workflow="ask",
        stage="answer",
        prompt_contract_id="ask-report",
        prompt_contract_version=1,
    )

    record = observability._write_summary(summary)
    assert record.key.name == identifier
    assert record["correlation_id"] == identifier
    assert record.exclude_from_indexes == observability.EXCLUDE_FROM_INDEXES

    now = datetime.now(UTC)
    assert observability.prune_old_records(now=now, limit=900) == 500
    assert len(datastore.deleted) == 500
    assert query.keys_only_called is True
    assert query.limit == 500
    assert query.filters[0].property_name == "created"
    assert query.filters[0].operator == "<"
    assert query.filters[0].value == now - timedelta(days=30)


@pytest.mark.unit
def test_ai_observability_dashboard_aggregation():
    records = [
        {
            "workflow": "ask",
            "stage": "answer",
            "prompt_contract_id": "ask-report",
            "prompt_contract_version": 1,
            "resolved_model": "model-a",
            "model_tier": "primary",
            "service_tier": "standard",
            "success": True,
            "provider_requests": 3,
            "tool_rounds": 2,
            "tool_calls": 3,
            "total_tokens": 120,
            "surfaced_quota_stages": [],
            "exact_call_cache_hits": 1,
            "duration_ms": 100,
            "provider_result_chars": 20,
            "validated_result_chars": 25,
            "original_file_count": 2,
            "outcome": "model_repair",
            "tool_names": ["get_file", "get_file", "search_entities"],
        },
        {
            "workflow": "ask",
            "stage": "answer",
            "prompt_contract_id": "ask-report",
            "prompt_contract_version": 1,
            "resolved_model": "model-a",
            "model_tier": "primary",
            "service_tier": "priority",
            "success": False,
            "provider_requests": 1,
            "tool_rounds": 0,
            "tool_calls": 0,
            "total_tokens": 30,
            "surfaced_quota_stages": ["initial"],
            "duration_ms": 300,
            "outcome": "validation_failed",
        },
    ]

    dashboard = observability.aggregate_records(records, query_limit=2)
    assert dashboard["generation_count"] == 2
    assert dashboard["success_rate"] == 50.0
    assert dashboard["provider_requests"] == 4
    assert dashboard["requests_per_generation"] == 2.0
    assert dashboard["calls_per_round"] == 1.5
    assert dashboard["sequential_round_rate"] == 100.0
    assert dashboard["token_total"] == 150
    assert dashboard["quota_errors"] == 1
    assert dashboard["cache_hits"] == 1
    assert dashboard["average_duration_ms"] == 200
    assert dashboard["provider_result_chars"] == 20
    assert dashboard["validated_result_chars"] == 25
    assert dashboard["original_file_count"] == 2
    assert dashboard["limited"] is True
    assert dashboard["tools"] == [
        {"name": "get_file", "count": 2},
        {"name": "search_entities", "count": 1},
    ]
    workflow = next(
        group for group in dashboard["groups"] if group["field"] == "workflow"
    )
    assert {group["field"] for group in dashboard["groups"]} == {
        "workflow",
        "stage",
        "resolved_model",
        "model_tier",
        "service_tier",
        "prompt_contract",
    }
    assert workflow["rows"][0]["value"] == "ask"
    assert workflow["rows"][0]["count"] == 2
    assert workflow["rows"][0]["outcomes"] == [
        {"name": "Model repair", "count": 1},
        {"name": "Validation failed", "count": 1},
    ]


def test_operation_diagnostic_payload_is_correlated_and_privacy_bounded():
    created = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    operation = {
        "key": "job-key",
        "telemetry_id": "telemetry-match",
        "state": "complete",
    }
    records = [
        {
            "telemetry_id": "telemetry-match",
            "correlation_id": "correlation",
            "created": created,
            "workflow": "ask",
            "stage": "answer",
            "prompt_contract_id": "ask-report",
            "prompt_contract_version": 1,
            "private_prompt": "must not leave core",
        },
        {
            "telemetry_id": "telemetry-other",
            "workflow": "organize",
            "private_prompt": "unrelated",
        },
    ]

    payload = observability.operation_diagnostic_payload(
        operation,
        records,
        query_limit=2,
    )

    assert payload["job_id"] == "job-key"
    assert payload["telemetry_id"] == "telemetry-match"
    assert payload["ai_records_may_be_truncated"] is True
    assert payload["ai_generations"] == [
        {
            "correlation_id": "correlation",
            "created": created.isoformat(),
            "workflow": "ask",
            "stage": "answer",
            "prompt_contract_id": "ask-report",
            "prompt_contract_version": 1,
            "telemetry_id": "telemetry-match",
        }
    ]
    assert "private_prompt" not in str(payload)


def test_report_telemetry_marks_lost_attempts_interrupted():
    now = datetime(2026, 9, 17, tzinfo=UTC)
    base = {"state": "running", "deferred_job_type": "report-ai", "deferred_job_attempt": 1, "telemetry_id": "job", "created": now}
    assert observability.reconcile_generation_records([base], [{"telemetry_id": "job", "status": "running", "attempt": 1}], now=now) == [base]
    for job in [
        {"status": "succeeded", "attempt": 1},
        {"status": "cancelled"},
        {"status": "failed"},
        {"status": "superseded"},
        {"status": "complete"},
        {"status": "running", "attempt": 2},
    ]:
        row = observability.reconcile_generation_records([base], [{"telemetry_id": "job", **job}], now=now)[0]
        assert row["state"] == "interrupted"
        assert row["success"] is False
    assert observability.reconcile_generation_records([base], [], now=now + timedelta(minutes=10))[0]["state"] == "interrupted"
    complete = {**base, "state": "complete", "success": True}
    assert observability.reconcile_generation_records([complete], [], now=now + timedelta(days=1)) == [complete]
    succeeded = {"telemetry_id": "job", "status": "succeeded", "attempt": 1}
    assert observability.reconcile_generation_records([complete], [succeeded], now=now) == [complete]
    # Exclude the age cutoff so the diagnostic must use the job's actual status.
    orphan = {**base, "created": None}
    diagnostic = observability.operation_diagnostic_payload(succeeded, [orphan, complete])
    assert [row["state"] for row in diagnostic["ai_generations"]] == ["interrupted", "complete"]
    assert diagnostic["operation"]["status"] == "succeeded"
    assert base["state"] == "running"
