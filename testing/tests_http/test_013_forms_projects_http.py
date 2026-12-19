"""Offline HTTP route contracts for Forms, Projects, Project Filters, and Document History."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from uuid import uuid4

from bs4 import BeautifulSoup
from flask import jsonify, session
from flask_wtf.csrf import generate_csrf
from google.cloud import datastore
import pytest

from lagniappe import CONFIG
from lagniappe.core import mutations as core_mutations
from lagniappe.core.definitions import AI, Action, Resource
from lagniappe.core.definitions.asset import AssetVisibility, HTMLAsset, ImageAsset
from lagniappe.core.definitions.identifiers import short_hash
from lagniappe.core.entities import Entities
from lagniappe.core.tools import cache as core_cache
from lagniappe.core.tools import document_history
from lagniappe.core.tools.ai import schema as ai_schema
from lagniappe.core.tools.cache import filter_cache, filter_publication
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.database import get as database_get
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.database import utility as database_utility
from lagniappe.core.tools.email.notifications import presence as email_presence
from lagniappe.core.tools.forms import definitions as form_definitions
from lagniappe.core.tools.forms import drafts as form_drafts
from lagniappe.core.tools.forms import review as form_review
from lagniappe.web import app as flask_app
from lagniappe.web import deferred_autofill


pytestmark = pytest.mark.http

_PROJECT = "offline-http-test"
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _EntityStore:
    """In-memory entity store backing real Entities and Flask @permission routes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(CONFIG, "GOOGLE_CLOUD_PROJECT", _PROJECT)
        self._by_key: dict[datastore.Key, object] = {}
        self._by_urlsafe: dict[str, object] = {}
        self._history_rows: dict[tuple[datastore.Key, int], object] = {}
        self._seq = 100
        self.site_fingerprints: dict[str, str] = {"/tasks/index": "tasks-rev-1"}

        def lookup(identifier):
            if identifier is None:
                return None
            if hasattr(identifier, "key") and getattr(identifier, "key", None) in self._by_key:
                return self._by_key[identifier.key]
            if isinstance(identifier, datastore.Key):
                return self._by_key.get(identifier)
            if isinstance(identifier, str):
                found = self._by_urlsafe.get(identifier)
                if found is not None:
                    return found
                try:
                    key = database_get.datastore_key(identifier)
                except Exception:
                    key = None
                if key is not None:
                    return self._by_key.get(key)
            if hasattr(identifier, "entity_kind"):
                return identifier
            return None

        def fetch_one(identifier, **_kwargs):
            return lookup(identifier)

        def fetch(*identifiers, **_kwargs):
            results = []
            seen = set()
            for item in identifiers:
                entity = lookup(item)
                if entity is None:
                    continue
                marker = getattr(entity, "key", id(entity))
                if marker in seen:
                    continue
                seen.add(marker)
                results.append(entity)
            return results

        monkeypatch.setattr(Entities, "fetch_one", fetch_one)
        monkeypatch.setattr(Entities, "fetch", fetch)
        monkeypatch.setattr(
            database_get,
            "entities",
            lambda *items: [
                entity.db
                for item in (items[0] if len(items) == 1 and isinstance(items[0], list) else items)
                if (entity := lookup(item)) is not None and hasattr(entity, "db")
            ],
        )
        monkeypatch.setattr(
            database_utility,
            "site_fingerprint",
            lambda path: self.site_fingerprints.get(path, f"fp:{path}"),
        )
        monkeypatch.setattr(
            database_utility,
            "site_fingerprints",
            lambda paths, **_kw: {
                path: self.site_fingerprints.get(path, f"fp:{path}") for path in paths
            },
        )
        monkeypatch.setattr(
            database_utility,
            "create_named_key",
            lambda kind, identifier, parent=None: datastore.Key(
                kind,
                identifier,
                parent=getattr(parent, "key", parent),
                project=_PROJECT,
            ),
        )
        monkeypatch.setattr(
            site_database,
            "key",
            lambda identifier: datastore.Key("site", identifier, project=_PROJECT),
        )
        monkeypatch.setattr(core_cache, "get_owner_projection", lambda: None)
        monkeypatch.setattr(email_presence, "record_site_activity", lambda *_a, **_kw: None)
        monkeypatch.setattr(
            form_definitions,
            "_stored_generation",
            lambda form_key, generation: self._history_rows.get((form_key, generation)),
        )

    def next_key(
        self, kind: str, identifier: int | str | None = None, *, parent: datastore.Key | None = None
    ) -> datastore.Key:
        if identifier is None:
            self._seq += 1
            identifier = self._seq
        return datastore.Key(kind, identifier, parent=parent, project=_PROJECT)

    def put(self, entity):
        self._by_key[entity.key] = entity
        self._by_urlsafe[entity.urlsafe_key] = entity
        return entity

    def remove(self, entity) -> None:
        self._by_key.pop(entity.key, None)
        self._by_urlsafe.pop(entity.urlsafe_key, None)

    def put_form_history(self, form_key: datastore.Key, generation: int, history) -> None:
        self._history_rows[(form_key, generation)] = history
        self.put(history)


def _new_row(
    store: _EntityStore,
    kind: str,
    entity_type: str,
    data: dict[str, object],
    *,
    parent: datastore.Key | None = None,
) -> datastore.Entity:
    key = store.next_key(kind, parent=parent)
    row = datastore.Entity(key=key)
    urlsafe = key.to_legacy_urlsafe().decode("utf-8")
    now = datetime.now(UTC)
    row.update(
        {
            "type": entity_type,
            "hash": short_hash(urlsafe),
            "active": True,
            "created": now,
            "modified": now,
            **data,
        }
    )
    return row


def _make_user(
    store: _EntityStore,
    *,
    name: str,
    email: str,
    admin: bool = False,
    owner: bool = False,
    permissions: dict[str, str] | None = None,
    ai_access: AI = AI.NONE,
):
    user_row = _new_row(
        store,
        "users",
        "user",
        {
            "name": name,
            "email": email,
            "admin": admin,
            "owner": owner,
            "permissions": json.dumps(permissions or {}),
            "ai_access": ai_access.value,
            "invalidate_cache": False,
            "groups": [],
        },
    )
    user = Entities.USER(user_row)
    page_row = _new_row(
        store,
        "instances",
        "page",
        {"name": f"{name} Page", "user": user.key, "requires": ["models"]},
    )
    user_page = Entities.PAGE(page_row)
    user_page.properties.user._value = user
    user_page.properties.categories._value = []
    user_page.properties.form._value = None
    user.db["page"] = user_page.key
    user.properties.page._value = user_page
    user.properties.groups._value = []
    user.properties.starred._value = []
    user._is_authenticated = True
    store.put(user_page)
    store.put(user)
    return user


def _make_form(
    store: _EntityStore,
    *,
    name: str,
    form_type: str = "task",
    schema: list[dict[str, object]] | None = None,
    restricted_to: list[str] | None = None,
    generation: int = 0,
):
    row = _new_row(
        store,
        "models",
        "form",
        {
            "name": name,
            "form_type": form_type,
            "schema": json.dumps(schema or []),
            "generation": generation,
            "version": "v1",
            "requires": ["forms"],
            "assets": json.dumps({}),
        },
    )
    if restricted_to:
        row["restricted_to"] = list(restricted_to)
    form = Entities.FORM(row)
    form.properties.groups._value = []
    return store.put(form)


def _make_project(store: _EntityStore, *, name: str, description: str = ""):
    row = _new_row(
        store,
        "models",
        "project",
        {
            "name": name,
            "description": description,
            "requires": ["models"],
        },
    )
    project = Entities.PROJECT(row)
    project.properties.model_tasks._value = []
    return store.put(project)


def _make_model_task(
    store: _EntityStore,
    project,
    *,
    name: str,
    order: int = 1,
    form=None,
):
    row = _new_row(
        store,
        "models",
        "model",
        {
            "name": name,
            "project": project.key,
            "order": order,
            "requires": ["models"],
            **({"form": form.key} if form is not None else {}),
        },
    )
    model = Entities.MODEL_TASK(row)
    model.properties.project._value = project
    model.properties.form._value = form
    project.properties.model_tasks._value = [*project.model_tasks, model]
    return store.put(model)


def _make_page(
    store: _EntityStore,
    *,
    name: str,
    form=None,
    restricted_to: list[str] | None = None,
):
    row = _new_row(
        store,
        "instances",
        "page",
        {
            "name": name,
            "requires": ["models"],
            **({"form": form.key} if form is not None else {}),
        },
    )
    if restricted_to:
        row["restricted_to"] = list(restricted_to)
    page = Entities.PAGE(row)
    page.properties.form._value = form
    page.properties.categories._value = []
    page.properties.model._value = None
    page.properties.user._value = None
    page.properties.groups._value = []
    return store.put(page)


def _make_task(
    store: _EntityStore,
    *,
    name: str,
    page,
    project=None,
    model=None,
    form=None,
    submission: dict[str, object] | None = None,
    generation: int = 0,
    completed: bool = False,
):
    row = _new_row(
        store,
        "instances",
        "task",
        {
            "name": name,
            "page": page.key,
            "requires": ["models"],
            "generation": generation,
            "completed": completed,
            **({"project": project.key} if project is not None else {}),
            **({"model": model.key} if model is not None else {}),
            **({"form": form.key} if form is not None else {}),
            **({"submission": json.dumps(submission)} if submission is not None else {}),
        },
    )
    task = Entities.TASK(row)
    task.properties.page._value = page
    task.properties.project._value = project
    task.properties.model._value = model
    task.properties.form._value = form
    task.properties.assigned_to._value = None
    task.properties.assigned_by._value = None
    task.properties.completed_by._value = None
    task.properties.linked_pages._value = []
    task.properties.files._value = []
    return store.put(task)


def _make_clients(monkeypatch: pytest.MonkeyPatch, *actors):
    """Build test clients that can authenticate multiple distinct actors concurrently."""
    by_id = {actor.get_id(): actor for actor in actors}
    monkeypatch.setattr(
        flask_app.login_manager,
        "_user_callback",
        lambda identifier: by_id.get(identifier),
    )
    clients = []
    for actor in actors:
        with flask_app.test_request_context("/"):
            csrf_token = generate_csrf()
            raw_csrf = session["csrf_token"]
        client = flask_app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = actor.get_id()
            sess["_fresh"] = True
            sess["csrf_token"] = raw_csrf
        clients.append((client, {"X-CSRFToken": csrf_token}))
    return clients


# ---------------------------------------------------------------------------
# Chunk 3: Forms (003d, 003f, 003g)
# ---------------------------------------------------------------------------


def test_create_schema_requires_edit_access_to_submitted_form(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    form = _make_form(
        store,
        name="Owner Restricted Form",
        form_type="task",
        schema=[{"id": "notes", "type": "input", "input": "text", "title": "Notes"}],
        restricted_to=["admin"],
    )
    editor = _make_user(
        store,
        name="Restricted Editor",
        email="restricted-editor@example.test",
        permissions={"forms": "EDIT"},
        ai_access=AI.CREATE,
    )
    assert editor.has_permission(Resource.FORMS, Action.EDIT)
    assert not form.allowed(Action.EDIT, user=editor)

    monkeypatch.setattr(
        ai_schema,
        "generate_schema",
        lambda *_a, **_kw: pytest.fail("AI generator must not run for unauthorized form"),
    )
    before = (deepcopy(form.schema), form.modified)
    [(client, csrf)] = _make_clients(monkeypatch, editor)

    response = client.post(
        "/forms/create-schema",
        data={
            "form-key": form.urlsafe_key,
            "form-type": "task",
            "description": "Attempt to overwrite a restricted form.",
        },
        headers=csrf,
    )
    assert response.status_code == 422
    assert response.get_data(as_text=True) == "One or more selected items are unavailable."
    assert (form.schema, form.modified) == before


def test_builder_publication_rejects_incompatible_payload_and_reuses_receipt(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-pub@example.test", admin=True)
    form = _make_form(
        store,
        name="BSU publication contract",
        form_type="task",
        schema=[{"id": "notes", "type": "input", "input": "text", "title": "Original notes"}],
    )

    executed = []

    def fake_plan(_op, entity, **_kw):
        entity.properties.version.update()
        return [entity]

    def fake_execute(plan):
        executed.append(plan)
        return SimpleNamespace(post_commit_complete=True)

    monkeypatch.setattr(core_mutations, "plan_mutation", fake_plan)
    monkeypatch.setattr(core_mutations, "execute_mutation", fake_execute)

    [(client, csrf)] = _make_clients(monkeypatch, admin)
    bootstrap = form_drafts.builder_draft(form)
    request_payload = {**bootstrap, "save_id": uuid4().hex, "image_manifest": []}

    incompatible = deepcopy(request_payload)
    incompatible["schema"][0]["type"] = "textarea"
    incompatible["schema"][0].pop("input", None)
    rejected = client.put(
        f"/forms/{form.urlsafe_key}/update",
        json=incompatible,
        headers=csrf,
    )
    assert rejected.status_code == 422
    assert "migration" in rejected.get_data(as_text=True)
    assert form.schema[0]["type"] == "input"
    assert executed == []

    request_payload["schema"][0]["title"] = "Accepted label"
    accepted = client.put(
        f"/forms/{form.urlsafe_key}/update",
        json=request_payload,
        headers=csrf,
    )
    repeated = client.put(
        f"/forms/{form.urlsafe_key}/update",
        json=request_payload,
        headers=csrf,
    )
    assert accepted.status_code == repeated.status_code == 200
    assert accepted.get_json()["baseline"] == repeated.get_json()["baseline"]
    assert form.schema[0]["title"] == "Accepted label"
    assert len(executed) == 1


def test_historical_images_are_bound_to_the_authorized_completion(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-hist@example.test", admin=True)
    outsider = _make_user(
        store, name="Outsider", email="outsider-hist@example.test", permissions={}
    )
    page = _make_page(store, name="Historical Image Page")
    field_schema = [{"id": "instructions", "type": "html", "title": "Instructions"}]
    form = _make_form(
        store,
        name="BSU historical image",
        form_type="task",
        schema=field_schema,
        generation=1,
    )

    image_name = "image_instructions_abc"
    source_url = f"/assets/{form.urlsafe_key}/{image_name}.png"
    gen0_html = f'<p>Original instructions</p><img src="{source_url}">'
    gen1_html = f'<p>New active instructions</p><img src="{source_url}">'

    def make_history(generation: int, html_text: str):
        hist_row = _new_row(
            store,
            "history",
            "form_history",
            {
                "name": form.name,
                "form": form.key,
                "form_type": "task",
                "generation": generation,
                "schema": json.dumps(field_schema),
                "form_content_version": 1,
                "source_asset_urls": {image_name: source_url},
                "assets": json.dumps(
                    {
                        "instructions": {
                            "type": "html",
                            "path": f"hist-g{generation}-instructions.html",
                        },
                        image_name: {
                            "type": "image",
                            "path": f"hist-g{generation}-{image_name}.png",
                            "size": len(_PNG_BYTES),
                        },
                    }
                ),
            },
            parent=form.key,
        )
        history = Entities.FORM_HISTORY(hist_row)
        html_asset = HTMLAsset(
            {"type": "html", "path": f"hist-g{generation}-instructions.html"},
            name="instructions",
            entity=history,
        )
        img_asset = ImageAsset(
            {
                "type": "image",
                "path": f"hist-g{generation}-{image_name}.png",
                "size": len(_PNG_BYTES),
                "visibility": AssetVisibility.private.value,
            },
            name=image_name,
            entity=history,
        )
        monkeypatch.setattr(html_asset, "get", lambda text=html_text: text)
        monkeypatch.setattr(img_asset, "get", lambda: _PNG_BYTES)

        def get_asset(name, *, _html=html_asset, _img=img_asset):
            base = name.rsplit(".", 1)[0]
            if base == "instructions":
                return _html
            if base == image_name:
                return _img
            return None

        monkeypatch.setattr(history, "get_asset", get_asset)
        store.put_form_history(form.key, generation, history)
        return history

    snapshot_0 = make_history(0, gen0_html)
    make_history(1, gen1_html)

    # Wire the live form's generation-1 HTML field as well.
    live_html_asset = HTMLAsset(
        {"type": "html", "path": "live-instructions.html"},
        name="instructions",
        entity=form,
    )
    monkeypatch.setattr(live_html_asset, "get", lambda: gen1_html)
    live_img_asset = ImageAsset(
        {
            "type": "image",
            "path": f"live-{image_name}.png",
            "size": len(_PNG_BYTES),
            "visibility": AssetVisibility.private.value,
        },
        name=image_name,
        entity=form,
    )
    form.db["assets"] = json.dumps(
        {
            "instructions": {"type": "html", "path": "live-instructions.html"},
            image_name: {"type": "image", "path": f"live-{image_name}.png"},
        }
    )
    monkeypatch.setattr(
        form,
        "get_asset",
        lambda name: live_html_asset
        if name == "instructions"
        else live_img_asset
        if name.rsplit(".", 1)[0] == image_name
        else None,
    )

    task = _make_task(
        store,
        name="BSU completed image",
        page=page,
        form=form,
        generation=1,
        completed=True,
    )
    task.db["completed_submission"] = json.dumps(
        {"submission": {}, "generation": 0, "form_key": form.urlsafe_key}
    )

    html = form_definitions.rendered_html_fields(task, original=True)["instructions"]
    assert "Original instructions" in html
    assert "New active instructions" in form_definitions.rendered_html_fields(task)["instructions"]
    image_url = BeautifulSoup(html, "html.parser").find("img")["src"]
    assert "/form-generation/0/" in image_url

    (admin_client, _), (outsider_client, _) = _make_clients(monkeypatch, admin, outsider)

    # 1. Authorized GET serves the historical image with no-store.
    response = admin_client.get(image_url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Content-Type"].startswith("image/")
    assert response.data == _PNG_BYTES

    # 2. Authorized HEAD returns exact Content-Length with empty body.
    metadata = admin_client.head(image_url)
    assert metadata.status_code == 200
    assert int(metadata.headers["Content-Length"]) == len(_PNG_BYTES)
    assert metadata.data == b""

    # 3. Direct access to the FormHistory snapshot asset URL is forbidden (403).
    assert admin_client.get(snapshot_0.get_asset(image_name).url).status_code == 403

    # 4. Wrong generation returns 404.
    wrong_version = image_url.replace("/form-generation/0/", "/form-generation/99/")
    assert admin_client.get(wrong_version).status_code == 404

    # 5. Outsider without Task VIEW access is rejected (403).
    assert outsider_client.get(image_url).status_code == 403

    # 6. Deleting the live Form retains archived generation 0 and 1 image serving.
    store.remove(form)
    task.properties.form._value = None
    task._submission_definition = None

    assert "Original instructions" in form_definitions.rendered_html_fields(task, original=True)["instructions"]
    assert admin_client.get(image_url).status_code == 200
    assert outsider_client.get(image_url).status_code == 403

    archived = admin_client.get(f"/tasks/{task.urlsafe_key}/archived-submission")
    assert archived.status_code == 200
    assert archived.headers["Cache-Control"] == "no-store"
    assert outsider_client.get(f"/tasks/{task.urlsafe_key}/archived-submission").status_code == 403

    archived_json = archived.get_json()
    assert archived_json["generation"] == 1
    archived_html = archived_json["html_fields"]["instructions"]
    assert "New active instructions" in archived_html
    current_image_url = BeautifulSoup(archived_html, "html.parser").find("img")["src"]
    assert "/form-generation/1/" in current_image_url
    assert admin_client.get(current_image_url).status_code == 200
    assert outsider_client.get(current_image_url).status_code == 403


def test_direct_stale_generation_write_is_rejected_after_migration(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-stale@example.test", admin=True)
    page = _make_page(store, name="Stale Gen Page")
    form = _make_form(
        store,
        name="Direct stale write",
        form_type="task",
        schema=[{"id": "quantity", "type": "input", "input": "number", "title": "Quantity"}],
        generation=1,
    )
    task = _make_task(
        store,
        name="Stale request target",
        page=page,
        form=form,
        submission={"quantity": 9},
        generation=1,
    )
    task.db["pre_migration"] = json.dumps(
        {"quantity": {"value": "009", "reason": "converted", "generation": 0}}
    )

    saves = []
    monkeypatch.setattr(
        type(task),
        "save",
        lambda self, *_a, **_kw: saves.append(deepcopy(dict(self.db))),
    )
    monkeypatch.setattr(form_review, "stage_submission_guard", lambda *_a, **_kw: True)
    monkeypatch.setattr(form_review, "acknowledge_reviews", lambda *_a, **_kw: None)
    monkeypatch.setattr(deferred_autofill, "locked_response", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        deferred_autofill, "staged_upload_for_update", lambda *_a, **_kw: (None, ())
    )
    monkeypatch.setattr(deferred_autofill, "cleanup_staged_uploads", lambda *_a, **_kw: None)
    page_task_calls: list[dict[str, object]] = []

    def stub_page_task(target, **kw):
        page_task_calls.append(kw)
        return jsonify({"target": target.urlsafe_key, **kw}), 200

    monkeypatch.setattr(
        "lagniappe.web.responses.page_task",
        stub_page_task,
    )

    [(client, csrf)] = _make_clients(monkeypatch, admin)
    before = deepcopy(dict(task.db))
    revision = task.autofill_revision

    stale = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskForm",
            "form-generation": "0",
            "quantity": "666",
            "form-revision": revision,
        },
        headers=csrf,
    )
    assert stale.status_code == 409
    stale_payload = stale.get_json()
    assert stale_payload["conflict"] is True
    assert stale_payload["conflict_kind"] == "generation"
    assert "The form fields changed. Your answers were not saved." in stale_payload["error"]
    assert page_task_calls == [
        {
            "conflict": True,
            "conflict_kind": "generation",
            "error": "The form fields changed. Your answers were not saved. Review the updated form before trying again.",
        }
    ]
    assert dict(task.db) == before
    assert saves == []

    current = client.put(
        f"/tasks/{task.urlsafe_key}/update",
        data={
            "active": "TaskForm",
            "form-generation": "1",
            "quantity": "12",
            "form-revision": revision,
        },
        headers=csrf,
    )
    assert current.status_code == 200
    assert len(saves) == 1
    assert task.properties.submission.value == {"quantity": 12}
    assert not task.db.get("pre_migration")


def test_restricted_page_task_and_completion_details_reject_unauthorized_requests(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    editor = _make_user(
        store,
        name="Form Editor",
        email="form-editor-403@example.test",
        permissions={"forms": "EDIT", "models": "EDIT"},
    )
    viewer = _make_user(
        store,
        name="Model Viewer",
        email="model-viewer-403@example.test",
        permissions={"models": "VIEW"},
    )
    restricted_page = _make_page(store, name="Admin Restricted Page", restricted_to=["admin"])
    restricted_task = _make_task(store, name="Admin Restricted Task", page=restricted_page)

    public_page = _make_page(store, name="Visible Page")
    completed_task = _make_task(
        store, name="Completed Task", page=public_page, completed=True
    )

    (editor_client, _), (viewer_client, _) = _make_clients(monkeypatch, editor, viewer)

    # Non-admin editor cannot read restricted Page or Task even with forms/models EDIT.
    assert editor_client.get(f"/pages/{restricted_page.urlsafe_key}").status_code == 403
    assert editor_client.get(f"/tasks/{restricted_task.urlsafe_key}").status_code == 403

    # View-only user can view the Task, but /completion-details requires Action.EDIT (403).
    assert completed_task.allowed(Action.VIEW, user=viewer)
    assert not completed_task.allowed(Action.EDIT, user=viewer)
    details = viewer_client.get(
        f"/tasks/{completed_task.urlsafe_key}/completion-details",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert details.status_code == 403
    assert details.headers["Content-Type"].lower().startswith("text/html")
    assert details.headers.get("X-Lagniappe-Error") == "Error 403"
    assert "Error 403" in details.get_data(as_text=True)
    assert "X-Lagniappe-Entity-Revisions" not in details.headers


# ---------------------------------------------------------------------------
# Chunk 4: Projects, Project Filters, Document History (004b, 004f, 004h, 004i, 004k)
# ---------------------------------------------------------------------------


def test_filter_preview_rejects_malformed_and_forged_contracts(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-forged@example.test", admin=True)
    project = _make_project(store, name="Filter Contract Project")
    [(client, _)] = _make_clients(monkeypatch, admin)

    malformed = client.get(
        f"/filters/{project.urlsafe_key}/test",
        query_string={"contract": "{not-json"},
        headers={"X-Lagniappe-Request": "true"},
    )
    assert malformed.status_code == 400
    assert malformed.get_data(as_text=True) == "Filter contract contains malformed JSON."

    forged_contract = json.dumps(
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": "unrelated-source",
                    "field": "name",
                    "comparator": "substring",
                    "values": ["Filter"],
                }
            ],
        }
    )
    forged = client.get(
        f"/filters/{project.urlsafe_key}/test",
        query_string={"contract": forged_contract},
        headers={"X-Lagniappe-Request": "true"},
    )
    assert forged.status_code == 422
    assert "unavailable field" in forged.get_data(as_text=True)


@pytest.mark.parametrize("mode", ["preview", "saved"])
def test_unchanged_project_filter_returns_304(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-304@example.test", admin=True)
    project = _make_project(store, name="ETag Filter Project")
    page = _make_page(store, name="ETag Task Page")
    task = _make_task(store, name="Filter ETag Match", page=page, project=project)

    monkeypatch.setattr(filter_publication, "ensure", lambda *_a, **_kw: None)
    monkeypatch.setattr(filter_cache, "query", lambda *_a, **_kw: [task.urlsafe_key])

    contract = json.dumps(
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": project.hash,
                    "field": "name",
                    "comparator": "substring",
                    "values": ["Filter ETag"],
                }
            ],
        }
    )
    [(client, _)] = _make_clients(monkeypatch, admin)
    query = {"contract": contract, **({"mode": "rows"} if mode == "saved" else {})}

    first = client.get(f"/filters/{project.urlsafe_key}/test", query_string=query)
    assert first.status_code == 200
    assert task.urlsafe_key in first.get_data(as_text=True)
    etag = first.headers["ETag"]
    assert "no-store" not in first.headers.get("Cache-Control", "")

    unchanged = client.get(
        f"/filters/{project.urlsafe_key}/test",
        query_string=query,
        headers={"If-None-Match": etag},
    )
    assert unchanged.status_code == 304
    assert unchanged.data == b""


# @template tasks/index.html::view
# @template forms/restrictions.html::restrict_access
@pytest.mark.parametrize("mode", ["preview", "saved"])
@pytest.mark.parametrize("permission_source", ["task_form", "model_form", "page", "page_form"])
def test_project_filter_results_respect_task_permissions_and_invalidate_etag(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    permission_source: str,
):
    store = _EntityStore(monkeypatch)
    viewer = _make_user(
        store,
        name="Filter Viewer",
        email=f"filter-viewer-{permission_source}-{mode}@example.test",
        permissions={"models": "VIEW"},
    )
    project = _make_project(store, name=f"Perm Filter {permission_source} Project")
    form = _make_form(
        store,
        name=f"Perm Filter {permission_source} Form",
        form_type="page" if permission_source == "page_form" else "task",
    )
    visible_page = _make_page(store, name="Visible Task Page")
    visible_task = _make_task(
        store, name="Perm Token Visible", page=visible_page, project=project
    )
    restricted_page = _make_page(
        store,
        name="Restricted Task Page",
        form=form if permission_source == "page_form" else None,
    )
    model = (
        _make_model_task(store, project, name="Restricted Model", form=form)
        if permission_source == "model_form"
        else None
    )
    restricted_task = _make_task(
        store,
        name="Perm Token Restricted",
        page=restricted_page,
        project=project,
        model=model,
        form=form if permission_source in {"task_form", "model_form"} else None,
    )

    monkeypatch.setattr(filter_publication, "ensure", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        filter_cache,
        "query",
        lambda *_a, **_kw: [visible_task.urlsafe_key, restricted_task.urlsafe_key],
    )

    contract = json.dumps(
        {
            "version": 1,
            "conditions": [
                {
                    "source_id": project.hash,
                    "field": "name",
                    "comparator": "substring",
                    "values": ["Perm Token"],
                }
            ],
        }
    )
    query = {"contract": contract, **({"mode": "rows"} if mode == "saved" else {})}
    [(viewer_client, _)] = _make_clients(monkeypatch, viewer)

    initial = viewer_client.get(f"/filters/{project.urlsafe_key}/test", query_string=query)
    assert initial.status_code == 200
    assert "no-store" not in initial.headers.get("Cache-Control", "")
    etag = initial.headers["ETag"]
    body = initial.get_data(as_text=True)
    assert visible_task.urlsafe_key in body
    assert restricted_task.urlsafe_key in body

    source_entity = restricted_page if permission_source == "page" else form

    for revision, restrict in enumerate((True, False), start=2):
        source_entity.properties.restricted_to.materialize(admin_only=restrict)
        # Re-evaluating task restrictions mirrors production permission-source bump.
        store.site_fingerprints["/tasks/index"] = f"tasks-rev-{revision}"

        fresh = viewer_client.get(
            f"/filters/{project.urlsafe_key}/test",
            query_string=query,
            headers={"If-None-Match": etag},
        )
        assert fresh.status_code == 200
        assert fresh.headers["ETag"] != etag
        etag = fresh.headers["ETag"]
        fresh_body = fresh.get_data(as_text=True)
        assert visible_task.urlsafe_key in fresh_body
        if restrict:
            assert restricted_task.urlsafe_key not in fresh_body
        else:
            assert restricted_task.urlsafe_key in fresh_body


def test_cross_document_history_and_backup_tokens_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-doc-hist@example.test", admin=True)
    project_a = _make_project(store, name="History Owner Project")
    project_b = _make_project(store, name="Other Project")

    history_row = _new_row(
        store,
        "document_history",
        "document_history",
        {"name": "Release checkpoint"},
        parent=project_a.key,
    )
    history = Entities.DOCUMENT_HISTORY(history_row)
    doc_asset = HTMLAsset(
        {"type": "html", "path": "checkpoint.html"}, name="document", entity=history
    )
    monkeypatch.setattr(doc_asset, "get", lambda: "<p>Pinned but not saved checkpoint</p>")
    monkeypatch.setattr(history, "get_asset", lambda name: doc_asset if name == "document" else None)
    store.put(history)

    monkeypatch.setattr(
        database_assets,
        "get_text",
        lambda *_a, **_kw: pytest.fail("Cross-document backup token must never read storage"),
    )

    [(client, _)] = _make_clients(monkeypatch, admin)

    # 1. History entry belonging to project_a returns 404 when requested under project_b.
    cross_history = client.get(
        f"/assets/{project_b.urlsafe_key}/document/history/{history.urlsafe_key}",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert cross_history.status_code == 404
    assert cross_history.headers["Content-Type"].lower().startswith("text/html")
    assert cross_history.headers.get("X-Lagniappe-Error") == "Error 404"
    assert "X-Lagniappe-Entity-Revisions" not in cross_history.headers
    cross_text = cross_history.get_data(as_text=True)
    assert "Error 404" in cross_text
    assert history.urlsafe_key not in cross_text
    assert "Pinned but not saved checkpoint" not in cross_text

    # 2. Signed GCS backup token minted for project_a is rejected (422) under project_b.
    backup_token = document_history._tokens().dumps(
        {
            "owner": project_a.urlsafe_key,
            "path": f"{project_a.hash}_document.html",
            "generation": "42",
        }
    )
    cross_backup = client.get(
        f"/assets/{project_b.urlsafe_key}/document/history/backups/{backup_token}",
        headers={"X-Lagniappe-Request": "true"},
    )
    assert cross_backup.status_code == 422
    backup_text = cross_backup.get_data(as_text=True)
    assert "Invalid or expired backup" in backup_text
    assert "Retained storage version" not in backup_text


def test_model_task_mutations_require_route_project_membership(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-model-mem@example.test", admin=True)
    route_project = _make_project(store, name="Route Project")
    other_project = _make_project(store, name="Other Project")
    foreign_model = _make_model_task(store, other_project, name="Foreign Alpha")

    monkeypatch.setattr(
        Entities,
        "save",
        lambda *_a, **_kw: pytest.fail("Foreign model mutation must not save"),
    )
    monkeypatch.setattr(
        Entities,
        "delete",
        lambda *_a, **_kw: pytest.fail("Foreign model mutation must not delete"),
    )
    monkeypatch.setattr(
        type(foreign_model),
        "save",
        lambda *_a, **_kw: pytest.fail("Foreign model mutation must not save"),
    )
    [(client, csrf)] = _make_clients(monkeypatch, admin)

    update_resp = client.put(
        f"/projects/{route_project.urlsafe_key}/update-model/{foreign_model.urlsafe_key}",
        data={"name": "Forged cross-project update"},
        headers=csrf,
    )
    assert update_resp.status_code == 404
    assert update_resp.get_data(as_text=True) == "Model task not found"

    delete_resp = client.delete(
        f"/projects/{route_project.urlsafe_key}/delete-model/{foreign_model.urlsafe_key}",
        headers=csrf,
    )
    assert delete_resp.status_code == 404
    assert delete_resp.get_data(as_text=True) == "Model task not found"

    assert foreign_model.name == "Foreign Alpha"
    assert foreign_model.project.key == other_project.key


def test_model_order_rejects_invalid_membership_and_readonly_users(
    monkeypatch: pytest.MonkeyPatch,
):
    store = _EntityStore(monkeypatch)
    admin = _make_user(store, name="Admin", email="admin-reorder@example.test", admin=True)
    viewer = _make_user(
        store,
        name="Readonly Viewer",
        email="viewer-reorder@example.test",
        permissions={"models": "VIEW"},
    )
    project = _make_project(store, name="Ordered Project")
    models = [
        _make_model_task(store, project, name=name, order=order)
        for order, name in enumerate(("Alpha", "Beta", "Gamma"), start=1)
    ]
    other_project = _make_project(store, name="Foreign Project")
    foreign = _make_model_task(store, other_project, name="Foreign Model", order=1)

    monkeypatch.setattr(
        Entities,
        "save",
        lambda *_a, **_kw: pytest.fail("Rejected reorder must not save"),
    )

    (admin_client, admin_csrf), (viewer_client, viewer_csrf) = _make_clients(
        monkeypatch, admin, viewer
    )
    url = f"/projects/{project.urlsafe_key}/reorder-models"
    keys = [model.urlsafe_key for model in models]

    for invalid_ordering in (
        keys[:-1],
        [keys[0], keys[0], keys[2]],
        [*keys[:-1], foreign.urlsafe_key],
    ):
        resp = admin_client.put(
            url, json={"model_tasks": invalid_ordering}, headers=admin_csrf
        )
        assert resp.status_code == 422
    assert [model.order for model in models] == [1, 2, 3]

    readonly_resp = viewer_client.put(
        url, json={"model_tasks": list(reversed(keys))}, headers=viewer_csrf
    )
    assert readonly_resp.status_code == 403
    assert [model.order for model in models] == [1, 2, 3]


@pytest.mark.http
def test_form_restrictions_blocks_when_form_has_public_exposure(
    monkeypatch, authenticated_http_client
):
    from flask import session as flask_session
    from flask_wtf.csrf import generate_csrf
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.web import app as flask_app
    from lagniappe.web import auth as web_auth
    from lagniappe.web.routes.forms import main as forms_main

    form_row = DatastoreEntity(
        key=Key("models", "pub-form", project="test-forms-http")
    )
    form_row.update(type="form", name="Public Form", form_type="page", schema=[])
    form = Entities.FORM(form_row)
    admin_row = DatastoreEntity(
        key=Key("users", "admin-form-rest", project="test-forms-http")
    )
    admin_row.update(type="user", email="admin@example.invalid", name="Admin", admin=True)
    admin = Entities.USER(admin_row)

    saves = []
    monkeypatch.setattr(Entities, "save", lambda *items, **_kw: saves.extend(items))
    monkeypatch.setattr(
        web_auth,
        "_load_request_context",
        lambda key=None, **_kw: (admin, form if key == form.urlsafe_key else None),
    )
    monkeypatch.setattr(forms_main, "authenticated_user", lambda: admin)
    monkeypatch.setattr(forms_main, "_form_has_public_exposure", lambda _form: True)

    with flask_app.test_request_context():
        csrf_token = generate_csrf()
        raw_csrf = flask_session["csrf_token"]
    client = authenticated_http_client(admin, session_values={"csrf_token": raw_csrf})

    resp = client.put(
        f"/forms/{form.urlsafe_key}/restrictions",
        data={"admin": "true"},
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 422
    assert "public" in resp.get_data(as_text=True).lower()
    assert saves == []


@pytest.mark.http
def test_time_and_internal_link_filter_badges_render_cleanly():
    """Time filter float timestamps and Link(in) entity badges render without crashing."""
    from datetime import datetime
    from flask import get_template_attribute
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.condition import Condition
    from lagniappe.web import app as flask_app
    from lagniappe.web.start.formatters import format_time

    ts = datetime.strptime("18:15", "%H:%M").timestamp()
    assert format_time(ts) == "06:15 PM"
    assert format_time(None) == ""
    assert format_time(False) == ""
    assert format_time("07:30") == "07:30"

    form_row = DatastoreEntity(
        key=Key("models", "frm-bdg", project="test-forms-http")
    )
    form_row.update(
        type="form",
        hash="frmw1bdg",
        name="Badge Form",
        form_type="page",
        schema=[
            {"id": "t1", "type": "input", "input": "time", "title": "Time"},
            {"id": "l1", "type": "link", "location": "in", "title": "Related Page"},
        ],
    )
    form = Entities.FORM(form_row)
    target_row = DatastoreEntity(
        key=Key("instances", "pg-fil1", project="test-forms-http")
    )
    target_row.update(type="page", hash="pgw1fil1", name="Files", active=True)
    target = Entities.PAGE(target_row)

    time_cond = Condition()
    time_cond.entity = form
    time_cond.field = "t1"
    time_cond.set_value(["18:15"], default_comparator="EQUALS")

    link_cond = Condition()
    link_cond.entity = form
    link_cond.field = "l1"
    link_cond.entity_map[target.hash] = target
    link_cond.set_value([target.hash], default_comparator="EQUALS")

    with flask_app.test_request_context("/"):
        render_badge = get_template_attribute("badge.html", "badge")
        time_html = str(render_badge(time_cond.details))
        link_html = str(render_badge(link_cond.details))

    assert time_cond.value == ts
    assert "06:15 PM" in time_html
    assert "Files" in link_html
    assert target.hash not in link_html
