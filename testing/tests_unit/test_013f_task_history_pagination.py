"""Bounded task history reads, cursor direction changes and legacy ordering."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from lagniappe.core.entities.task import Task
from lagniappe.core.tools.database import task_history as history

pytestmark = pytest.mark.unit

_DAY = datetime(2026, 1, 10, tzinfo=UTC)


class _Rows(list):
    def __init__(self, rows, boundary=None):
        super().__init__(rows)
        self.next_page_token = boundary


@pytest.fixture
def db(monkeypatch):
    datastore = Mock()
    monkeypatch.setattr(history, "DATA", SimpleNamespace(datastore=datastore))
    return datastore


def _counts(db, total, indexed):
    aggregate = db.aggregation_query.return_value.count.return_value
    aggregate.fetch.side_effect = [
        iter([[SimpleNamespace(value=value)]]) for value in (total, indexed)
    ]
    return aggregate


def test_short_history_stays_on_one_query(db):
    query = db.query.return_value
    query.fetch.return_value = _Rows([{"id": i, "completed_on": _DAY} for i in range(100)])
    rows, info = history.fetch_page("task", page=99, page_size=10)
    assert info == history.HistoryPagination(100, 10, 10)
    assert [row["id"] for row in rows] == list(range(90, 100))
    query.fetch.assert_called_once()
    assert query.fetch.call_args.kwargs["limit"] == 101
    db.aggregation_query.assert_not_called()


def test_cursor_steps_keep_snapshot_and_invert_tied_order_without_recounting(db):
    rows = [{"id": i, "completed_on": _DAY, "created": _DAY} for i in range(101)]
    probe, full_count, ordered_count, tenth, last, previous = (Mock() for _ in range(6))
    db.query.side_effect = [probe, full_count, ordered_count, tenth, last, previous]
    probe.fetch.return_value = _Rows(rows)
    aggregate = _counts(db, 101, 101)
    tenth.fetch.return_value = _Rows(rows[90:100], b"100")
    last.fetch.return_value = _Rows(rows[100:])
    previous.fetch.return_value = _Rows(reversed(rows[90:100]), b"90")

    page, info = history.fetch_page("task", page=10, page_size=10)
    at = probe.fetch.call_args.kwargs["read_time"]
    assert aggregate.fetch.call_args_list == [call(read_time=at), call(read_time=at)]
    assert ordered_count.order == ["-completed_on", "-created", "__key__"]
    assert page == rows[90:100]
    assert info.following == history.HistoryCursor(at, 101, False, b"100")
    tenth.fetch.assert_called_once_with(limit=10, offset=90, read_time=at, start_cursor=None)

    page, end = history.fetch_page("task", page=11, page_size=10, cursor=info.following)
    assert page == rows[100:]
    assert end.following is None
    assert end.previous == history.HistoryCursor(at, 101, True, b"100")
    last.fetch.assert_called_once_with(limit=10, offset=0, read_time=at, start_cursor=b"100")

    page, back = history.fetch_page("task", page=10, page_size=10, cursor=end.previous)
    assert page == rows[90:100]
    assert back.previous == history.HistoryCursor(at, 101, True, b"90")
    assert back.following == info.following
    previous.fetch.assert_called_once_with(limit=10, offset=0, read_time=at, start_cursor=b"100")
    assert [query.kwargs["order"] for query in db.query.call_args_list[-3:]] == [
        ["-completed_on", "-created", "__key__"],
        ["-completed_on", "-created", "__key__"],
        ["completed_on", "created", "-__key__"],
    ]
    assert all(query.kwargs["ancestor"] == "task" for query in db.query.call_args_list)
    assert db.aggregation_query.call_count == 2


@pytest.mark.parametrize("boundary", [b"continue", None])
def test_incomplete_index_keeps_legacy_rows_even_beyond_probe(db, boundary):
    current = [{"id": i, "completed_on": _DAY, "created": _DAY} for i in range(101)]
    legacy = [{"id": 101}, {"id": 102, "completed_on": date(2026, 1, 10)}]
    query = db.query.return_value
    query.fetch.side_effect = [_Rows(current, boundary), _Rows(legacy if boundary else current + legacy)]
    _counts(db, 103, 101)

    rows, info = history.fetch_page("task", page=11, page_size=10)
    assert info == history.HistoryPagination(103, 11, 11)
    assert [row["id"] for row in rows] == [100, 102, 101]
    first, rest = query.fetch.call_args_list
    assert rest.kwargs.get("start_cursor") == boundary
    assert rest.kwargs["read_time"] == first.kwargs["read_time"]


def test_unsaved_task_never_queries_unscoped_history(db):
    assert Task.history_page(SimpleNamespace(key=None)) == ([], history.HistoryPagination(0, 1, 1))
    db.query.assert_not_called()
