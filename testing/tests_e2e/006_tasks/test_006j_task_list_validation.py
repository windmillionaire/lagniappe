"""HTTP task-list reuse retains live authorization and current form HTML."""

from uuid import uuid4

from google.cloud.datastore import Entity
import pytest

from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.polling import task_lists
from lagniappe.web import app
from testing.definitions import Groups, Users


pytestmark = [pytest.mark.e2e, pytest.mark.e2e_serial]


@pytest.fixture
def quiet_control(monkeypatch):
    """Control only job timing; all entity/revision reads and saves remain real."""
    datastore = task_lists.DATA.datastore
    control = Entity(datastore.key(task_lists.KINDS.site.value, "deferred-jobs-control"))
    control.update(schema_version=2, tracked_jobs=[], active_jobs=0, desired_state="paused", generation=40)
    original = datastore.get_multi

    def get_multi(keys, **kwargs):
        if control.key not in keys:
            return original(keys, **kwargs)
        rows = original([key for key in keys if key != control.key], **kwargs)
        return [*rows, control]

    monkeypatch.setattr(datastore, "get_multi", get_multi)
    # New/empty installations are deliberately ineligible until all revisions
    # exist. This test needs a fully initialized site.
    database_utility.site_fingerprints(tuple(f"/{name}/index" for name in task_lists.CONTENT_CHANNELS))
    return control


def _client(user):
    client = app.test_client()
    for cookie in user.page.context.cookies():
        client.set_cookie(cookie["name"], cookie["value"])
    return client


def _fixture():
    page = Entities.PAGE.create({"name": f"Conditional Tasks {uuid4().hex[:8]}"})
    Entities.save(page)
    form = Entities.FORM.create({"name": "Task form before", "form-type": "task"})
    Entities.save(form)
    task = Entities.TASK.create({"name": "Task before", "page": page, "form": form})
    Entities.save(task)
    return page, task, form


def test_unchanged_task_list_skips_loading_and_invalidates_on_save(get_admin, get_user, monkeypatch, quiet_control):
    owner = get_admin()
    page, task, form = _fixture()
    client = _client(owner)
    path = f"/pages/{page.urlsafe_key}/tasks"
    before = client.get(path)
    assert before.status_code == 200
    assert b"Task before" in before.data
    etag = before.headers["ETag"]

    def forbidden_task_query(*args, **kwargs):
        pytest.fail("Unchanged task list queried its Tasks before returning 304")

    with monkeypatch.context() as no_tasks:
        no_tasks.setattr(database_get, "page_tasks", forbidden_task_query)
        unchanged = client.get(path, headers={"If-None-Match": etag})
        assert unchanged.status_code == 304 and unchanged.data == b""

    forced_body = client.get(path, headers={"If-None-Match": etag, "Range": "bytes=0-"})
    assert forced_body.status_code == 200 and b"Task before" in forced_body.data

    task.name = "Task after"
    Entities.save(task)
    after = client.get(path, headers={"If-None-Match": etag})
    assert after.status_code == 200 and b"Task after" in after.data
    assert after.headers["ETag"] != etag
    etag = after.headers["ETag"]
    form.name = "Task form after"
    Entities.save(form)
    after_form = client.get(path, headers={"If-None-Match": etag})
    assert after_form.status_code == 200
    assert b"Task form after" in after_form.data
    assert after_form.headers["ETag"] != etag

    # A cached authorized response never bypasses a fresh access decision.
    blocked = _client(get_user(Users.user_no_access))
    denied = blocked.get(path, headers={"If-None-Match": after_form.headers["ETag"]})
    assert denied.status_code == 403
    assert b"Task after" not in denied.data


def test_task_list_batches_validation_with_session_context(get_admin, monkeypatch, quiet_control):
    owner = get_admin()
    page, task, form = _fixture()
    client = _client(owner)
    path = f"/pages/{page.urlsafe_key}/tasks"
    etag = client.get(path).headers["ETag"]
    calls = []
    original = task_lists.DATA.datastore.get_multi

    def record_lookup(keys, **kwargs):
        calls.append(set(keys))
        return original(keys, **kwargs)

    monkeypatch.setattr(task_lists.DATA.datastore, "get_multi", record_lookup)
    unchanged = client.get(path, headers={"If-None-Match": etag})
    assert unchanged.status_code == 304 and unchanged.data == b""
    # Round-trip count is the optimization's contract, not an incidental call
    # sequence: roots/revisions together, then authorization relations.
    assert len(calls) == 2
    validation_keys = set(task_lists.snapshot_keys())
    assert {page.key, owner.entity.key, owner.entity.page.key} | validation_keys <= calls[0]
    assert not validation_keys & calls[1]

    calls.clear()
    assert client.get(f"/pages/{page.urlsafe_key}/info/replace").status_code == 200
    assert all(not validation_keys & keys for keys in calls)


@pytest.mark.parametrize("restriction", ["page", "page-form", "task-form"])
def test_task_list_rechecks_restrictions_for_cached_viewer(get_admin, get_user, quiet_control, restriction):
    owner = get_admin()
    viewer = get_user(Users.models_forms_view_only)
    category = Entities.CATEGORY.create({"name": f"Restriction category {uuid4().hex[:8]}"})
    Entities.save(category)
    page = Entities.PAGE.create({"name": f"Restriction cache {uuid4().hex[:8]}", "model": category})
    page_form = Entities.FORM.create({"name": "Page access", "form-type": "page"})
    task_form = Entities.FORM.create({"name": "Task access", "form-type": "task"})
    Entities.save(page_form, task_form)
    page.form = page_form
    Entities.save(page)
    task = Entities.TASK.create({"name": "Visible until revoked", "page": page, "form": task_form})
    Entities.save(task)
    group = Groups.general_forms_view_only.get(owner).entity
    client = _client(viewer)
    path = f"/pages/{page.urlsafe_key}/tasks"
    before = client.get(path)
    assert before.status_code == 200 and b"Visible until revoked" in before.data
    etag = before.headers["ETag"]
    assert client.get(path, headers={"If-None-Match": etag}).status_code == 304
    source = {"page": page, "page-form": page_form, "task-form": task_form}[restriction]
    source.groups = [group]
    Entities.save(source)
    after = client.get(path, headers={"If-None-Match": etag})
    assert after.status_code == (200 if restriction == "task-form" else 403)
    assert b"Visible until revoked" not in after.data
