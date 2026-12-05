"""Google Cloud Tasks queue integration."""

import atexit
from contextlib import suppress
import datetime
import json
import os
import random
import threading
from typing import NotRequired, TypedDict

from google.cloud import tasks_v2
from google.api_core import exceptions as google_exceptions
from google.protobuf import duration_pb2, timestamp_pb2

from lagniappe import CONFIG

from ... import exceptions


_client_lock = threading.Lock()
_client: tasks_v2.CloudTasksClient | None = None
_client_pid: int | None = None
_client_factory: object = None
_client_credentials: object = None


def _get_client() -> tasks_v2.CloudTasksClient:
    """Return a lazy, PID- and thread-safe CloudTasksClient per worker process."""
    global _client, _client_pid, _client_factory, _client_credentials

    pid = os.getpid()
    factory = tasks_v2.CloudTasksClient
    credentials = CONFIG.google_credentials
    if (
        _client is not None
        and _client_pid == pid
        and _client_factory is factory
        and _client_credentials is credentials
    ):
        return _client

    with _client_lock:
        if (
            _client is not None
            and _client_pid == pid
            and _client_factory is factory
            and _client_credentials is credentials
        ):
            return _client
        client = factory(credentials=credentials)
        _client = client
        _client_pid = pid
        _client_factory = factory
        _client_credentials = credentials
        return client


def reset_client(*, close: bool = True) -> None:
    """Clear the cached CloudTasksClient, closing its transport when owned by this PID."""
    global _client, _client_pid, _client_factory, _client_credentials

    with _client_lock:
        client = _client
        owned = _client_pid == os.getpid()
        _client = None
        _client_pid = None
        _client_factory = None
        _client_credentials = None

    if close and owned and client is not None:
        transport = getattr(client, "transport", None)
        closer = getattr(transport, "close", None)
        if callable(closer):
            with suppress(Exception):
                closer()


atexit.register(reset_client)

class TaskRequest(TypedDict):
    http_request: dict[str, object]
    name: NotRequired[str]
    schedule_time: NotRequired[timestamp_pb2.Timestamp]  # ty: ignore[missing-attribute] -- protobuf generates Timestamp dynamically on timestamp_pb2.
    dispatch_deadline: NotRequired[duration_pb2.Duration]  # ty: ignore[missing-attribute] -- protobuf generates Duration dynamically on duration_pb2.


AI_TASK_MIN_DELAY_SECONDS = 5
AI_TASK_MAX_DELAY_SECONDS = 30


def ai_task_start_delay() -> int:
    """Return a small bounded delay for expensive background AI starts."""
    return random.randint(AI_TASK_MIN_DELAY_SECONDS, AI_TASK_MAX_DELAY_SECONDS)


def task_name(task_id: str) -> str:
    """Return the fully qualified Cloud Task name for a deterministic id."""
    project = CONFIG.GOOGLE_CLOUD_PROJECT
    location = CONFIG.RESOURCE_REGION or "us-central1"
    return (
        f"projects/{project}/locations/{location}/queues/"
        f"{CONFIG.TASK_QUEUE_NAME}/tasks/{task_id}"
    )


def create_task(
    endpoint: str,
    payload: dict[str, object] | None = None,
    delay_seconds: float = 0,
    *,
    schedule_at: datetime.datetime | None = None,
    task_id: str | None = None,
    dispatch_deadline_seconds: int | None = None,
) -> str | None:
    """Create a Cloud Tasks HTTP POST task with optional delay when enabled."""
    if not getattr(CONFIG, "TASK_QUEUE_ENABLED", CONFIG.production):
        return None

    client = _get_client()

    project = CONFIG.GOOGLE_CLOUD_PROJECT
    location = CONFIG.RESOURCE_REGION or "us-central1"

    # Construct the fully qualified queue name.
    parent = client.queue_path(project, location, CONFIG.TASK_QUEUE_NAME)

    service_account_email = CONFIG.INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL

    # Construct the task body with OIDC authentication.
    task: TaskRequest = {
        "http_request": {  # Specify the type of request.
            "http_method": tasks_v2.HttpMethod.POST,
            "url": endpoint,
            "headers": {"Content-type": "application/json"},
            "oidc_token": {"service_account_email": service_account_email},
        }
    }

    if task_id:
        task["name"] = task_name(task_id)

    if payload:
        converted_payload = json.dumps(payload).encode()
        task["http_request"]["body"] = converted_payload
    else:
        task["http_request"]["body"] = json.dumps({}).encode()

    if schedule_at is not None and delay_seconds:
        raise ValueError("Cloud Task delay_seconds and schedule_at are mutually exclusive")
    if schedule_at is not None:
        d = schedule_at
        if d.tzinfo is None:
            raise ValueError("Cloud Task schedule_at must include a timezone")
        d = d.astimezone(datetime.UTC)
    elif delay_seconds > 0:
        d = datetime.datetime.now(datetime.UTC) + datetime.timedelta(seconds=delay_seconds)
    else:
        d = None
    if d is not None:
        timestamp = timestamp_pb2.Timestamp()  # ty: ignore[missing-attribute] -- protobuf generates Timestamp dynamically on timestamp_pb2.
        timestamp.FromDatetime(d)
        task["schedule_time"] = timestamp

    if dispatch_deadline_seconds:
        deadline = duration_pb2.Duration()  # ty: ignore[missing-attribute] -- protobuf generates Duration dynamically on duration_pb2.
        deadline.FromSeconds(int(dispatch_deadline_seconds))
        task["dispatch_deadline"] = deadline

    try:
        response = client.create_task(request={"parent": parent, "task": task})
        return response.name
    except google_exceptions.AlreadyExists:
        return task.get("name")


def delete_task(task_name: str) -> bool:
    """Delete a scheduled task by its name."""
    if not getattr(CONFIG, "TASK_QUEUE_ENABLED", CONFIG.production):
        return True

    if not task_name:
        return True

    try:
        client = _get_client()
        client.delete_task(request={"name": task_name})
        return True
    except google_exceptions.NotFound:
        return True
    except Exception as e:
        # Task might not exist or already executed
        exceptions.capture(
            e, {"task_queue": {"operation": "delete_task", "task_name": task_name}}
        )
        return False
