"""Conservative HTTP validators for quiet, unchanged Page task lists."""

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from google.cloud.datastore import Key
    from ...entities.page import Page
    from ...entities.task import Task
    from ...entities.user import User

import hashlib
import json

from lagniappe.core.tools.database.core import DATA, KINDS
from lagniappe.core.tools.database import deferred_jobs


CONTENT_CHANNELS = ("categories", "projects", "pages", "tasks", "forms", "users")


def snapshot_keys() -> tuple[Key, ...]:
    """Known revision keys can share the request's initial entity lookup."""
    return (
        *(DATA.datastore.key("site", channel) for channel in CONTENT_CHANNELS),
        DATA.datastore.key(KINDS.site.value, deferred_jobs.DEFERRED_JOB_SCHEDULER_CONTROL_ID),
    )


def quiet_snapshot(records: Mapping[Key, Mapping[str, object]] | None = None) -> tuple[str | int, ...] | None:
    """Read existing revisions in one batch; unknown or busy state cannot shortcut.

    Scheduler membership includes terminal delivery, not just running providers.
    Its generation also detects a job that started and ended between requests.
    These are durable reads, never cached permission or content authorities.
    """
    *keys, control_key = snapshot_keys()
    if records is None:
        records = {row.key: row for row in DATA.datastore.get_multi([*keys, control_key]) if row.key is not None}
    control = records.get(control_key, {})
    if (
        control.get("schema_version") != deferred_jobs.DEFERRED_JOB_SCHEDULER_CONTROL_SCHEMA_VERSION
        or control.get("tracked_jobs") != []
        or control.get("active_jobs") != 0
        or control.get("desired_state") != "paused"
        or type(control.get("generation")) is not int
    ):
        return None
    revisions = [records.get(key, {}).get("fingerprint") for key in keys]
    if not all(isinstance(value, str) and value for value in revisions):
        return None
    return (*cast(list[str], revisions), cast(int, control["generation"]))


def quiet_fingerprint(snapshot: tuple[str | int, ...], page: Page, user: User) -> str | None:
    """Bind the validator to the authorized Page and the rows loaded with it."""
    revisions = {}
    for root in (page, user, user.page):
        # A direct fetch includes the related rows, but their own permission
        # dependencies (e.g. a starred Page's Form) can still be unloaded.
        for entity in (root, *root.related_entities.values()):
            modified = entity.modified
            if modified is None:
                return None
            revisions[entity.urlsafe_key] = modified.isoformat()
    payload = [
        "quiet-task-list-v2", snapshot, page.urlsafe_key, page.fingerprint,
        user.urlsafe_key, sorted(revisions.items()),
    ]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def has_operation_dependencies(tasks: Iterable[Task]) -> bool:
    """Retained jobs/reviews can change or be purged without content revisions."""
    return any(
        task.deferred_job or task.db.get("autofill_reviews")
        or (task.form and task.form.db.get("pending_form_change"))
        for task in tasks
    )
