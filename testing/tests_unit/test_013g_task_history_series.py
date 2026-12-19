"""Unit tests for bounded TaskHistory series reads and cross-generation unification."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lagniappe.core.tools.database import task_history as history_db
from lagniappe.core.tools.forms import history_series

pytestmark = pytest.mark.unit


class _FakeKey:
    def __init__(self, kind: str, ident: str):
        self.kind = kind
        self.ident = ident

    def __hash__(self) -> int:
        return hash((self.kind, self.ident))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _FakeKey) and (self.kind, self.ident) == (
            other.kind,
            other.ident,
        )

    def __repr__(self) -> str:
        return f"Key({self.kind!r}, {self.ident!r})"


class _FakeRow(dict):
    def __init__(self, key: _FakeKey, **fields: object):
        super().__init__(**fields)
        self.key = key


class _Rows(list):
    def __init__(self, rows, boundary=None):
        super().__init__(rows)
        self.next_page_token = boundary


@pytest.fixture
def db(monkeypatch):
    datastore = Mock()
    monkeypatch.setattr(history_db, "DATA", SimpleNamespace(datastore=datastore))
    return datastore


def _mock_count(db_mock, value: int):
    aggregate = db_mock.aggregation_query.return_value.count.return_value
    aggregate.fetch.return_value = iter([[SimpleNamespace(value=value)]])


def test_fetch_series_rows_returns_bounded_rows_with_truncation(db):
    ordered = Mock()
    count_query = Mock()
    db.query.side_effect = [ordered, count_query]
    ordered.fetch.return_value = _Rows(
        [
            {"id": i, "completed_on": datetime(2026, 1, 10 - i, tzinfo=UTC)}
            for i in range(4)
        ]
    )
    _mock_count(db, 12)

    rows, total, truncated = history_db.fetch_series_rows(_FakeKey("task", "t1"), limit=3)

    assert len(rows) == 3
    assert total == 12
    assert truncated is True
    assert ordered.fetch.call_args.kwargs["limit"] == 4


def test_fetch_series_rows_falls_back_when_legacy_rows_unindexed(db):
    ordered = Mock()
    count_query = Mock()
    unordered = Mock()
    db.query.side_effect = [ordered, count_query, unordered]

    indexed_row = {"id": "new", "completed_on": datetime(2026, 2, 1, tzinfo=UTC)}
    legacy_row = {"id": "legacy", "created": datetime(2026, 1, 1, tzinfo=UTC)}
    ordered.fetch.return_value = _Rows([indexed_row])
    _mock_count(db, 2)
    unordered.fetch.return_value = _Rows([legacy_row, indexed_row])

    rows, total, truncated = history_db.fetch_series_rows(_FakeKey("task", "t1"), limit=10)

    assert [r["id"] for r in rows] == ["new", "legacy"]
    assert total == 2
    assert truncated is False


def test_build_task_history_series_unifies_generations_and_includes_current(monkeypatch):
    form_key = _FakeKey("form", "f1")
    task_key = _FakeKey("task", "t1")
    user_key = _FakeKey("page", "u1")
    h1_key = _FakeKey("history", "h1")
    h2_key = _FakeKey("history", "h2")
    h3_key = _FakeKey("history", "h3")

    # Gen 1: Weight (numeric), Mood (select: ok/great), Note (numeric - changed type in gen 2!)
    gen1_def = SimpleNamespace(
        key=form_key,
        name="Daily Log",
        generation=1,
        schema=[
            {"id": "f_weight", "type": "input", "input": "number", "title": "Weight"},
            {
                "id": "f_mood",
                "type": "select",
                "title": "Mood",
                "options": [
                    {"value": "ok", "label": "Okay"},
                    {"value": "legacy_tired", "label": "Tired"},
                ],
            },
            {"id": "f_misc", "type": "input", "input": "text", "title": "Metric"},
        ],
    )
    # Gen 2: Weight renamed to "Morning Weight", Mood updated label + new option,
    # Sleep Hours added, f_misc changed incompatibly from text -> number.
    gen2_def = SimpleNamespace(
        key=form_key,
        name="Daily Log",
        generation=2,
        schema=[
            {
                "id": "f_weight",
                "type": "input",
                "input": "number",
                "title": "Morning Weight",
            },
            {
                "id": "f_mood",
                "type": "select",
                "title": "Mood",
                "options": [
                    {"value": "ok", "label": "Good"},
                    {"value": "great", "label": "Great"},
                ],
            },
            {
                "id": "f_sleep",
                "type": "input",
                "input": "number",
                "title": "Sleep Hours",
            },
            {"id": "f_misc", "type": "input", "input": "number", "title": "Metric"},
            {"id": "f_run", "type": "checkbox", "title": "Ran"},
            {"id": "f_html", "type": "html", "title": "Instructions"},
        ],
    )

    raw_rows = [
        _FakeRow(
            h2_key,
            completed_on=datetime(2026, 12, 17, 15, 0, tzinfo=UTC),
            created=datetime(2026, 12, 17, 15, 0, tzinfo=UTC),
            completed_by=user_key,
            name="Daily Check-in",
            description="",
            files=[_FakeKey("file", "a1"), _FakeKey("file", "a2")],
            form=form_key,
            generation=2,
            submission=json.dumps(
                {
                    "f_weight": 175.5,
                    "f_mood": "great",
                    "f_sleep": 7.5,
                    "f_misc": 42,
                    "f_run": True,
                }
            ),
        ),
        _FakeRow(
            h1_key,
            completed_on=datetime(2026, 12, 10, 15, 0, tzinfo=UTC),
            created=datetime(2026, 12, 10, 15, 0, tzinfo=UTC),
            completed_by=user_key,
            name="Daily Check-in",
            description="Older entry",
            files=[],
            form=form_key,
            generation=1,
            submission=json.dumps(
                {
                    "f_weight": 178,
                    "f_mood": "legacy_tired",
                    "f_misc": "raw note",
                }
            ),
        ),
        _FakeRow(
            h3_key,
            completed_on=datetime(2026, 12, 1, 15, 0, tzinfo=UTC),
            created=datetime(2026, 12, 1, 15, 0, tzinfo=UTC),
            completed_by=None,
            name="Daily Check-in",
            description="",
            files=[],
            form=form_key,
            generation=1,
            submission=json.dumps({"f_weight": 180, "f_mood": "ok"}),
        ),
    ]

    task = SimpleNamespace(
        key=task_key,
        urlsafe_key="task-t1",
        hash="hash1234",
        name="Daily Check-in",
        description="",
        completed=True,
        modified=datetime(2026, 12, 18, 16, 0, tzinfo=UTC),
        created=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        form=gen2_def,
        db={
            "completed_on": datetime(2026, 12, 18, 16, 0, tzinfo=UTC),
            "completed_by": user_key,
            "files": [_FakeKey("file", "a3")],
        },
        properties=SimpleNamespace(
            form=SimpleNamespace(key=form_key, is_set=True),
        ),
    )

    monkeypatch.setattr(
        history_db,
        "fetch_series_rows",
        lambda key, limit=2000: (raw_rows, 3, False),
    )
    monkeypatch.setattr(
        history_series,
        "original_completion",
        lambda t: {
            "form_key": form_key,
            "generation": 2,
            "submission": {"f_weight": 174.0, "f_mood": "ok", "f_sleep": 8, "f_run": False},
            "definition": SimpleNamespace(source=gen2_def, generation=2),
        },
    )
    monkeypatch.setattr(
        history_series,
        "resolve_form_generations",
        lambda pairs: {
            (form_key, 1): gen1_def,
            (form_key, 2): gen2_def,
        },
    )
    monkeypatch.setattr(
        history_series.database_get,
        "urlsafe_key",
        lambda k: f"{k.kind}-{k.ident}" if isinstance(k, _FakeKey) else None,
    )
    monkeypatch.setattr(
        history_series.database_get,
        "entities",
        lambda *keys: [_FakeRow(user_key, name="Owner") for k in keys if k == user_key],
    )

    payload = history_series.build_task_history_series(
        task,  # type: ignore[arg-type]
        limit=2000,
        user_timezone="UTC",
        can_edit=True,
    )

    assert payload["total"] == 4
    assert payload["loaded"] == 4
    assert payload["truncated"] is False
    assert payload["has_current"] is True

    # Live completed Task is first and tagged current=True
    assert payload["rows"][0]["key"] == "task-t1"
    assert payload["rows"][0]["current"] is True
    assert payload["rows"][0]["can_inspect"] is True
    assert payload["rows"][0]["files"] == 1
    assert payload["rows"][0]["values"]["f_weight"] == 174.0
    assert payload["rows"][0]["values"]["f_mood"] == "Good"
    assert payload["rows"][0]["values"]["f_run"] is False

    # Columns: f_weight unified across gen 1 & gen 2 with latest title "Morning Weight"
    cols_by_id = {col["id"]: col for col in payload["columns"]}
    assert "f_html" not in cols_by_id
    assert cols_by_id["f_weight"]["title"] == "Morning Weight"
    assert cols_by_id["f_weight"]["generations"] == [1, 2]
    assert cols_by_id["f_weight"]["ordering"] == "numeric"

    # Gen 1 older entries keep their unified weight AND retired select option label ("Tired")
    row_gen1_dec10 = payload["rows"][2]
    assert row_gen1_dec10["current"] is False
    assert row_gen1_dec10["values"]["f_weight"] == 178
    assert row_gen1_dec10["values"]["f_mood"] == "Tired"
    assert "f_sleep" not in row_gen1_dec10["values"]

    # Gen 1 entry with value "ok" gets latest label "Good"
    assert payload["rows"][3]["values"]["f_mood"] == "Good"

    # Type-incompatible f_misc splits into numeric (gen 2) and lexical (gen 1)
    assert cols_by_id["f_misc"]["ordering"] == "numeric"
    assert payload["rows"][1]["values"]["f_misc"] == 42
    assert cols_by_id["f_misc__g1"]["ordering"] == "lexical"
    assert row_gen1_dec10["values"]["f_misc__g1"] == "raw note"

    # Completed by name resolved without Fetch.nested, files counted without File hydration
    assert payload["rows"][1]["completed_by"] == "Owner"
    assert payload["rows"][1]["files"] == 2
    assert len(payload["generations"]) == 2
    assert len(payload["etag"]) == 24

    # ETag changes when timezone or can_edit changes
    payload_tz = history_series.build_task_history_series(
        task,  # type: ignore[arg-type]
        limit=2000,
        user_timezone="America/Los_Angeles",
        can_edit=True,
    )
    assert payload_tz["etag"] != payload["etag"]
