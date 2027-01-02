"""Focused deferred-job behavior tests."""

from datetime import datetime, timedelta, UTC
import json
from types import SimpleNamespace

from google.api_core import exceptions as google_exceptions
import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    DeferredJobPhase,
    DeferredJobSpec,
    DeferredJobStatus,
    DeferredJobType,
)
from lagniappe.core.entities import Entities
from lagniappe.core.properties.deferred_job_dispatch import TaskIdentity
from lagniappe.core.tools.services import task_queue
from lagniappe.core.tools.deferred_jobs import dispatch as deferred_dispatch
from lagniappe.core.tools.deferred_jobs import service as deferred_service
from lagniappe.core.tools.database import deferred_jobs as deferred_database
from lagniappe.core.tools.deferred_jobs import common as deferred_common
from lagniappe.core.tools.deferred_jobs.errors import (
    DeferredJobInfrastructureError,
)
from lagniappe.core.tools.deferred_jobs.service import DeferredJobService
from testing.utility.deferred_job_fakes import (
    FakeTasksClient,
    RecordingAdapter,
    RunnerJob,
    fake_start_entities,
)
from testing.utility.deferred_job_fakes import operation_projection  # noqa: F401


pytestmark = pytest.mark.unit


def test_cancel_deletes_tasks_and_persists_a_tombstone(
    monkeypatch,
    operation_projection,  # noqa: F811
):
    registry = DeferredJobService()
    job = RunnerJob(attempt=2)
    job.status = DeferredJobStatus.RETRY_WAIT.value
    job.notification = SimpleNamespace(name="pending notification")
    deleted_tasks = []
    saved = []
    monkeypatch.setattr(
        task_queue,
        "CONFIG",
        SimpleNamespace(
            GOOGLE_CLOUD_PROJECT="project",
            RESOURCE_REGION="region",
            TASK_QUEUE_NAME="jobs",
        ),
    )
    monkeypatch.setattr(
        task_queue,
        "delete_task",
        lambda name: deleted_tasks.append(name) or True,
    )

    def transition(key, updates, _now):
        assert key == job.key
        current = job
        for name, value in updates.items():
            if name in {"client", "progress", "delivery", "error"}:
                value = json.loads(value)
            setattr(current, name, value)
        current.status_revision = int(getattr(current, "status_revision", 0) or 0) + 1
        return {"transitioned": True, "entity": current}

    monkeypatch.setattr(
        deferred_database,
        "transition_active_deferred_job",
        transition,
    )
    monkeypatch.setattr(Entities, "DEFERRED_JOB", lambda raw: raw)
    monkeypatch.setattr(Entities, "fetch_one", lambda value, request: value)
    monkeypatch.setattr(Entities, "save", lambda *entities: saved.extend(entities))

    registry.adapter_registry._defaults_loaded = True
    registry.register(RecordingAdapter())
    monkeypatch.setattr(registry, "_release", lambda job, token: setattr(job, "dispatch_state", "complete"))
    assert registry.cancel(job) is True

    task_id = TaskIdentity.create(job, 3)
    feedback_task_id = TaskIdentity.feedback(job)
    assert deleted_tasks == [
        f"projects/project/locations/region/queues/jobs/tasks/{task_id}",
        f"projects/project/locations/region/queues/jobs/tasks/{feedback_task_id}",
    ]
    assert job.status == DeferredJobStatus.CANCELLED.value
    assert job.progress["phase"] == "cancelled"
    assert job.notification.pending is False
    assert job in saved and job.notification in saved
    assert job.delivery == {"cleanup": True, "notification": True}
    assert job.dispatch_state == "complete"
    assert operation_projection == [job]


def test_operation_projection_failure_is_nonfatal(monkeypatch):
    job = SimpleNamespace(urlsafe_key="durable-job")
    captured = []
    monkeypatch.setattr(
        deferred_common.cache,
        "update_operation_projection",
        lambda *_jobs: (_ for _ in ()).throw(RuntimeError("redis unavailable")),
    )
    monkeypatch.setattr(
        exceptions,
        "capture",
        lambda error, **kwargs: captured.append((error, kwargs)),
    )

    assert (
        deferred_common._publish_operation_projection(
            job,
            operation="status_projection",
        )
        is None
    )
    assert str(captured[0][0]) == "redis unavailable"
    assert captured[0][1]["level"] == "warning"
    assert captured[0][1]["context"] == {
        "deferred_job": {
            "id": "durable-job",
            "operation": "status_projection",
        }
    }


def test_statuses_returns_only_jobs_visible_to_the_actor(monkeypatch):
    registry = DeferredJobService()
    registry.adapter_registry._defaults_loaded = True
    registry.register(RecordingAdapter())
    actor = SimpleNamespace(urlsafe_key="actor-key")
    owner_job = RunnerJob()
    owner_job.key = "owner-job"
    owner_job.urlsafe_key = owner_job.key
    owner_job.status = DeferredJobStatus.QUEUED.value
    owner_job.progress = {"phase": DeferredJobPhase.QUEUED.value}
    other_job = RunnerJob()
    other_job.key = "other-job"
    other_job.urlsafe_key = other_job.key
    other_job.actor = SimpleNamespace(urlsafe_key="other-actor-key")
    fetched = []

    def fetch(*keys, request):
        fetched.append(list(keys))
        return [owner_job, other_job]

    monkeypatch.setattr(Entities, "DEFERRED_JOB", RunnerJob)
    monkeypatch.setattr(Entities, "fetch", fetch)

    statuses = registry.statuses(
        [owner_job.key, other_job.key, owner_job.key, "missing-job"],
        actor,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert fetched == [[owner_job.key, other_job.key, "missing-job"]]
    assert [status["key"] for status in statuses] == [owner_job.key]
    assert statuses[0]["status"] == DeferredJobStatus.QUEUED.value
    assert statuses[0]["phase"] == DeferredJobPhase.QUEUED.value


def test_statuses_rejects_more_than_fifty_jobs():
    with pytest.raises(exceptions.ValidationError, match="At most 50"):
        DeferredJobService().statuses(
            [f"job-{index}" for index in range(51)],
            SimpleNamespace(urlsafe_key="actor-key"),
        )


def test_terminal_release_reuses_committed_scheduler_control(monkeypatch):
    registry = DeferredJobService()
    job = RunnerJob()
    job.status = DeferredJobStatus.SUCCEEDED.value
    control = {"generation": 9, "desired_state": "paused"}
    persisted = []
    synchronized = []
    monkeypatch.setattr(
        registry,
        "_persist_claimed",
        lambda current, lease, **values: (
            persisted.append((current, lease, values)) or control
        ),
    )
    monkeypatch.setattr(
        registry,
        "_sync_reconciler",
        lambda **options: synchronized.append(options),
    )

    registry._release(job, "lease-one")

    assert persisted == [
        (
            job,
            "lease-one",
            {
                "lease_token": None,
                "lease_expires": None,
                "next_attempt_at": None,
                "dispatch_state": "complete",
                "deadline_at": None,
            },
        )
    ]
    assert synchronized == [{"control": control}]


def test_long_running_feedback_updates_pending_notification(monkeypatch):
    registry = DeferredJobService()
    registry.adapter_registry._defaults_loaded = True
    adapter = RecordingAdapter()
    registry.register(adapter)
    job = RunnerJob()
    job.notification = SimpleNamespace(body="Working...", pending=True)
    job.client = {}
    saved = []

    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda key, request: job if key == job.urlsafe_key else None,
    )
    monkeypatch.setattr(Entities, "save", lambda *entities: saved.extend(entities))
    assert registry.feedback(job.urlsafe_key) is True
    assert job.notification.body == adapter.active_message
    assert job.notification.pending is True
    assert saved == [job.notification]

    job.status = DeferredJobStatus.SUCCEEDED.value
    saved.clear()

    assert registry.feedback(job.urlsafe_key) is False
    assert saved == []


def test_long_running_feedback_dispatch_is_delayed_and_deterministic(monkeypatch):
    registry = DeferredJobService()
    registry.adapter_registry._defaults_loaded = True
    registry.register(RecordingAdapter())
    job = RunnerJob()
    job.notification = SimpleNamespace(body="Working...", pending=True)
    created = []

    monkeypatch.setattr(
        deferred_dispatch,
        "CONFIG",
        SimpleNamespace(production=True),
    )
    monkeypatch.setattr(
        deferred_dispatch,
        "url_for",
        lambda endpoint, _external: f"https://example.test/{endpoint}",
    )
    monkeypatch.setattr(
        task_queue,
        "create_task",
        lambda *args, **kwargs: created.append((args, kwargs)) or "feedback-task",
    )

    assert registry.dispatch_feedback(job) == "feedback-task"
    assert created == [
        (
            (
                "https://example.test/process.deferred_job_feedback",
                {"job_key": job.urlsafe_key},
                120,
            ),
            {"task_id": TaskIdentity.feedback(job)},
        )
    ]


def test_production_dispatch_rejects_disabled_task_queue(monkeypatch):
    registry = DeferredJobService()
    job = RunnerJob()
    job.job_type = DeferredJobType.FILE_EXTRACT.value
    monkeypatch.setattr(
        deferred_dispatch,
        "CONFIG",
        SimpleNamespace(production=True),
    )
    monkeypatch.setattr(
        task_queue,
        "CONFIG",
        SimpleNamespace(TASK_QUEUE_ENABLED=False, production=True),
    )
    monkeypatch.setattr(
        deferred_dispatch,
        "url_for",
        lambda endpoint, _external: f"https://example.test/{endpoint}",
    )

    with pytest.raises(
        DeferredJobInfrastructureError,
        match="did not return a task identity",
    ):
        registry.dispatch(job, attempt=1)


def test_start_retains_generic_intent_after_dispatch_failure(monkeypatch):
    actor, state = fake_start_entities(monkeypatch)
    registry = DeferredJobService()
    adapter = RecordingAdapter()
    registry.adapter_registry._defaults_loaded = True
    registry.register(adapter)
    monkeypatch.setattr(
        deferred_service,
        "CONFIG",
        SimpleNamespace(production=True),
    )

    def dispatch_failure(*_args, **_kwargs):
        raise google_exceptions.ServiceUnavailable("queue provider unavailable")

    monkeypatch.setattr(registry, "dispatch", dispatch_failure)
    monkeypatch.setattr(registry, "dispatch_feedback", lambda *_args: None)

    returned_job, returned_notification = registry.start(
        DeferredJobSpec(
            job_type=DeferredJobType.AUTOFILL,
            actor=actor,
            inputs={},
            notification_body="Preparing background work...",
        )
    )

    job = state["job"]
    notification = state["notification"]
    assert returned_job is job
    assert returned_notification is notification
    assert job.status == DeferredJobStatus.QUEUED.value
    assert job.dispatch_state == "pending"
    assert job.error["type"] == "ServiceUnavailable"
    assert job.error["attempt"] == 0
    assert job.error["retryable"] is True
    assert job.start_completed is True
    assert notification.pending is True
    assert notification.body == "Preparing background work..."
    assert adapter.calls == []


def test_start_dispatch_marker_does_not_overwrite_a_fast_worker(monkeypatch):
    actor, state = fake_start_entities(monkeypatch)
    registry = DeferredJobService()
    adapter = RecordingAdapter()
    registry.adapter_registry._defaults_loaded = True
    registry.register(adapter)

    def fast_dispatch(job, **_kwargs):
        job.status = DeferredJobStatus.RUNNING.value
        job.dispatch_state = "claimed"
        job.status_revision += 1
        return "task-created-before-worker-claim"

    monkeypatch.setattr(registry, "dispatch", fast_dispatch)

    returned_job, _notification = registry.start(
        DeferredJobSpec(
            job_type=DeferredJobType.AUTOFILL,
            actor=actor,
            idempotency_key="fast-worker-operation",
            inputs={},
        )
    )

    assert returned_job is state["job"]
    assert returned_job.status == DeferredJobStatus.RUNNING.value
    assert returned_job.dispatch_state == "claimed"
    assert getattr(returned_job, "task_identity", None) is None


@pytest.mark.parametrize(
    ("concurrent_status", "concurrent_dispatch", "concurrent_lease"),
    [
        (DeferredJobStatus.CANCELLED.value, "delivery_pending", None),
        (DeferredJobStatus.SUPERSEDED.value, "delivery_pending", None),
        (DeferredJobStatus.RUNNING.value, "claimed", "worker-lease"),
    ],
)
def test_start_skips_dispatch_when_cancelled_or_claimed_during_started(
    monkeypatch,
    concurrent_status,
    concurrent_dispatch,
    concurrent_lease,
):
    actor, state = fake_start_entities(monkeypatch)
    registry = DeferredJobService()
    adapter = RecordingAdapter()

    def racing_started(context):
        current = state["job"]
        current.status = concurrent_status
        current.dispatch_state = concurrent_dispatch
        current.status_revision = int(current.status_revision or 0) + 1
        current.lease_token = concurrent_lease

    monkeypatch.setattr(adapter, "started", racing_started)
    registry.adapter_registry._defaults_loaded = True
    registry.register(adapter)
    monkeypatch.setattr(
        registry,
        "dispatch",
        lambda *_args, **_kwargs: pytest.fail("must not dispatch cancelled or claimed job"),
    )
    monkeypatch.setattr(
        registry,
        "dispatch_feedback",
        lambda *_args, **_kwargs: pytest.fail("must not schedule feedback after lost CAS"),
    )

    returned_job, _notification = registry.start(
        DeferredJobSpec(
            job_type=DeferredJobType.AUTOFILL,
            actor=actor,
            idempotency_key="raced-start-operation",
            inputs={},
        )
    )

    assert returned_job is state["job"]
    assert returned_job.status == concurrent_status
    assert returned_job.dispatch_state == concurrent_dispatch
    assert returned_job.lease_token == concurrent_lease
    assert returned_job.start_completed is False


def test_start_rejects_operation_id_reuse_for_different_request(monkeypatch):
    actor, state = fake_start_entities(monkeypatch)
    existing = SimpleNamespace(
        request_fingerprint="different-request",
        notification=SimpleNamespace(),
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda *_args, **_kwargs: existing,
    )
    registry = DeferredJobService()

    with pytest.raises(
        exceptions.ValidationError,
        match="reused for a different request",
    ):
        registry.start(
            DeferredJobSpec(
                job_type=DeferredJobType.AUTOFILL,
                actor=actor,
                idempotency_key="browser-operation-id",
                inputs={},
                parameters={"value": "new"},
            )
        )

    assert "job" not in state


def test_delete_terminal_jobs_preserves_active_and_incomplete_delivery(monkeypatch):
    now = datetime(2026, 7, 20, tzinfo=UTC)

    class Record(dict):
        def __init__(self, key, **values):
            super().__init__(**values)
            self.key = key

    records = [
        Record(
            "completed",
            created=now - timedelta(days=8),
            status=DeferredJobStatus.SUCCEEDED.value,
            dispatch_state="complete",
        ),
        Record(
            "replaced",
            created=now - timedelta(days=9),
            status=DeferredJobStatus.SUPERSEDED.value,
            dispatch_state=DeferredJobStatus.SUPERSEDED.value,
        ),
        Record(
            "delivery-pending",
            created=now - timedelta(days=10),
            status=DeferredJobStatus.FAILED.value,
            dispatch_state="delivery_pending",
        ),
        Record(
            "active",
            created=now - timedelta(days=11),
            status=DeferredJobStatus.RUNNING.value,
            dispatch_state="claimed",
        ),
        Record(
            "recent",
            created=now - timedelta(days=1),
            status=DeferredJobStatus.CANCELLED.value,
            dispatch_state=DeferredJobStatus.CANCELLED.value,
        ),
        Record("review-pinned", created=now - timedelta(days=12), status="succeeded", dispatch_state="complete",
               autofill_receipt="{}", inputs='{"target":{"id":"review-target"}}'),
        Record("review-acknowledged", created=now - timedelta(days=12), status="succeeded", dispatch_state="complete",
               autofill_receipt="{}", inputs='{"target":{"id":"review-target"}}'),
    ]

    class Query:
        def __init__(self):
            self.filters = []
            self.order = []

        def add_filter(self, *, filter):
            self.filters.append(filter)

        def fetch(self):
            return iter(records)

    query = Query()
    deleted_batches = []
    datastore = SimpleNamespace(
        query=lambda **_kwargs: query,
        delete_multi=lambda keys: deleted_batches.append(list(keys)),
        get=lambda key: {"autofill_reviews": '{"shared":"review-pinned"}'},
    )
    monkeypatch.setattr(deferred_database, "_deferred_job_key", lambda key: key)
    monkeypatch.setattr(deferred_database, "encode_urlsafe_key", lambda key: key)
    monkeypatch.setattr(
        deferred_database,
        "DATA",
        SimpleNamespace(datastore=datastore),
    )

    deleted = DeferredJobService().delete_terminal(
        before=now - timedelta(days=7),
        batch_size=1,
    )

    assert deleted == 3
    assert deleted_batches == [["completed"], ["replaced"], ["review-acknowledged"]]
    assert query.order == ["created"]
    assert len(query.filters) == 1


def test_cloud_task_dispatch_uses_key_payload_stable_id_and_deadline(monkeypatch):
    client = FakeTasksClient()
    monkeypatch.setattr(
        task_queue,
        "CONFIG",
        SimpleNamespace(
            TASK_QUEUE_ENABLED=True,
            production=True,
            google_credentials="credentials",
            GOOGLE_CLOUD_PROJECT="project",
            RESOURCE_REGION="region",
            TASK_QUEUE_NAME="jobs",
            INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL="oidc-caller@example.test",
        ),
    )
    monkeypatch.setattr(
        task_queue.tasks_v2,
        "CloudTasksClient",
        lambda credentials: client,
    )

    name = task_queue.create_task(
        "https://example.test/process/jobs",
        {"job_key": "job-key"},
        task_id="job-stable-a1",
        dispatch_deadline_seconds=1800,
    )

    task = client.request["task"]
    assert name.endswith("/tasks/job-stable-a1")
    assert task["name"] == name
    assert task["dispatch_deadline"].seconds == 1800
    assert task["http_request"]["body"] == b'{"job_key": "job-key"}'
    assert task["http_request"]["oidc_token"] == {
        "service_account_email": "oidc-caller@example.test"
    }


def test_cloud_tasks_client_reuses_singleton_and_resets_across_fork(monkeypatch):
    import threading
    from google.api_core import exceptions as google_exceptions

    task_queue.reset_client(close=False)
    created = []
    closed = []

    class TrackingClient(FakeTasksClient):
        def __init__(self, credentials):
            super().__init__()
            self.credentials = credentials
            self.deleted = []
            self.transport = SimpleNamespace(close=lambda: closed.append(self))

        def delete_task(self, request):
            self.deleted.append(request["name"])
            if request["name"].endswith("/missing"):
                raise google_exceptions.NotFound("missing")

    def fake_factory(*, credentials):
        instance = TrackingClient(credentials)
        created.append(instance)
        return instance

    monkeypatch.setattr(
        task_queue,
        "CONFIG",
        SimpleNamespace(
            TASK_QUEUE_ENABLED=True,
            production=True,
            google_credentials="creds-1",
            GOOGLE_CLOUD_PROJECT="project",
            RESOURCE_REGION="region",
            TASK_QUEUE_NAME="jobs",
            INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL="oidc-caller@example.test",
        ),
    )
    monkeypatch.setattr(task_queue.tasks_v2, "CloudTasksClient", fake_factory)

    # Concurrent calls initialize exactly one client per PID
    barrier = threading.Barrier(4)
    results = []

    def worker(idx: int) -> None:
        barrier.wait()
        results.append(
            task_queue.create_task(
                "https://example.test/process/jobs",
                {"idx": idx},
                task_id=f"job-{idx}",
            )
        )

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 4
    assert len(created) == 1

    # delete_task reuses the same cached client and keeps NotFound idempotent
    assert task_queue.delete_task("projects/project/locations/region/queues/jobs/tasks/existing") is True
    assert task_queue.delete_task("projects/project/locations/region/queues/jobs/tasks/missing") is True
    assert len(created) == 1
    assert len(created[0].deleted) == 2

    # Simulated fork (PID change) creates a fresh client without closing parent's transport
    parent_pid = task_queue.os.getpid()
    monkeypatch.setattr(task_queue.os, "getpid", lambda: parent_pid + 1)
    assert task_queue.delete_task("projects/project/locations/region/queues/jobs/tasks/child") is True
    assert len(created) == 2
    assert closed == []

    # reset_client closes the transport owned by the current PID
    task_queue.reset_client()
    assert closed == [created[1]]
