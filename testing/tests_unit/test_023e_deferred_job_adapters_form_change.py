"""Focused unit tests for FormChangeAdapter cleanup lifecycle."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lagniappe.core.tools import cache
from lagniappe.core.tools.database import deferred_jobs as database_deferred_jobs
from lagniappe.core.tools.deferred_jobs.adapters import form_change as form_change_adapter
from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
from lagniappe.core.tools.forms import contracts

pytestmark = pytest.mark.unit


def _patch_cleanup_boundaries(monkeypatch, forms_by_key):
    fetched: list[object] = []
    cached: list[object] = []
    released: list[tuple[object, object]] = []

    def fake_fetch_one(identifier, *, request):
        fetched.append((identifier, request))
        return forms_by_key.get(identifier)

    monkeypatch.setattr(form_change_adapter.Entities, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(cache, "update", lambda entity: cached.append(entity))
    monkeypatch.setattr(
        form_change_adapter,
        "deferred_job_lock_key",
        lambda target, scope="form-change": f"lock:{scope}:{getattr(target, 'urlsafe_key', target)}",
    )
    monkeypatch.setattr(
        database_deferred_jobs,
        "release_deferred_job_lock",
        lambda lock_key, operation: released.append((lock_key, operation)),
    )
    return fetched, cached, released


def test_form_change_cleanup_skips_non_terminal_and_releases_when_pending_cleared(
    monkeypatch,
):
    form = SimpleNamespace(urlsafe_key="form-key", db={})
    fetched, cached, released = _patch_cleanup_boundaries(
        monkeypatch, {"form-key": form}
    )
    job = SimpleNamespace(
        urlsafe_key="job-key",
        inputs={"form": {"id": "form-key", "kind": "form"}},
    )
    context = DeferredJobContext(job, None, None, {"form": form}, {}, {})
    adapter = form_change_adapter.FormChangeAdapter()

    adapter.cleanup(context, terminal=False)
    assert fetched == []
    assert cached == []
    assert released == []

    adapter.cleanup(context, terminal=True)
    assert cached == [form]
    assert released == [("lock:form-change:form-key", "job-key")]


def test_form_change_cleanup_keeps_lock_while_pending_change_remains(monkeypatch):
    form = SimpleNamespace(urlsafe_key="form-key", db={contracts.PENDING: '{"id": "c1"}'})
    _fetched, cached, released = _patch_cleanup_boundaries(
        monkeypatch, {"form-key": form}
    )
    job = SimpleNamespace(
        urlsafe_key="job-key",
        inputs={"form": {"id": "form-key", "kind": "form"}},
    )
    context = DeferredJobContext(job, None, None, {"form": form}, {}, {})
    adapter = form_change_adapter.FormChangeAdapter()

    adapter.cleanup(context, terminal=True)
    assert cached == []
    assert released == []


def test_form_change_cleanup_handles_deleted_form_with_raw_reference_dict(monkeypatch):
    fetched, cached, released = _patch_cleanup_boundaries(monkeypatch, {})
    adapter = form_change_adapter.FormChangeAdapter()

    # When adapter.load() fails on a deleted Form, context.inputs["form"] stays a raw dict.
    raw_ref_job = SimpleNamespace(
        urlsafe_key="deleted-job-1",
        inputs={"form": {"id": "deleted-form-key", "kind": "form"}},
    )
    raw_ref_context = DeferredJobContext(
        raw_ref_job,
        None,
        None,
        {"form": {"id": "deleted-form-key", "kind": "form"}},
        {},
        {},
    )
    adapter.cleanup(raw_ref_context, terminal=True)

    # Also resolves via context.job.inputs when context.input("form") is None.
    job_ref_only = SimpleNamespace(
        urlsafe_key="deleted-job-2",
        inputs={"form": {"id": "deleted-form-key-2", "kind": "form"}},
    )
    missing_input_context = DeferredJobContext(job_ref_only, None, None, {}, {}, {})
    adapter.cleanup(missing_input_context, terminal=True)

    assert [identifier for identifier, _request in fetched] == [
        "deleted-form-key",
        "deleted-form-key-2",
    ]
    assert cached == []
    assert released == [
        ("lock:form-change:deleted-form-key", "deleted-job-1"),
        ("lock:form-change:deleted-form-key-2", "deleted-job-2"),
    ]
