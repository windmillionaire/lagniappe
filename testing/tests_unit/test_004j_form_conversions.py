"""Deterministic form conversion rules and temporary before-values."""

from copy import deepcopy

import pytest

from lagniappe.core.exceptions import ValidationError
from lagniappe.core.tools.forms.conversions import (
    MISSING,
    classify_changes,
    conversion_catalog,
    conversion_rule,
    convert_submission,
    convert_value,
)


def field(kind, **settings):
    if kind in {"text", "number", "email", "tel", "date", "time"}:
        schema = {"type": "input", "input": kind}
    elif kind in {"in", "out"}:
        schema = {"type": "link", "location": kind}
    elif kind == "multiple":
        schema = {"type": "select", "multiple": True}
    else:
        schema = {"type": kind}
    return {"id": "answer", "title": "Answer", **schema, **settings}


def test_capabilities_are_schema_only():
    catalog = conversion_catalog()
    assert catalog["version"] == 2
    assert catalog["rules"]["textarea"]["table"] == "ai"
    assert catalog["rules"]["textarea"]["todo"] == "ai"
    for source, replacements in {
        "checkbox": {"text", "radio", "select"},
        "out": {"text", "bookmark"},
        "in": set(),
        "location": {"text"},
        "textarea": {"text", "table", "todo"},
        "radio": {"text", "select", "multiple"},
        "select": {"text", "radio", "multiple"},
        "multiple": {"text", "radio", "select"},
        "table": {"textarea", "todo"},
        "todo": {"textarea", "table"},
    }.items():
        assert {
            kind for kind, rule in catalog["rules"][source].items()
            if rule and kind != source
        } == replacements
    for source in ("checkbox", "number", "email", "tel", "date", "out", "bookmark"):
        assert catalog["rules"][source]["time"] is None
    assert catalog["rules"]["text"]["time"] == "scalar"
    for source in ("text", "number", "email", "tel", "date", "time"):
        assert {
            kind for kind, rule in catalog["rules"][source].items()
            if rule and kind != source
        } == (
            {"number", "email", "tel", "date", "time", "textarea"}
            if source == "text" else {"text", "textarea"}
        )
    assert catalog["rules"]["out"]["bookmark"] == "scalar"
    assert catalog["rules"]["text"]["in"] is None
    for source in ("signature", "html", "status"):
        assert all(
            conversion_rule(field(source), target["schema"]) is None
            for target in catalog["types"]
        )


def test_schema_diff_preserves_ids_and_rejects_unsupported_changes():
    source = field("radio", options=[{"value": "a", "label": "One"}])
    assert (
        classify_changes(
            [source],
            [
                {
                    **source,
                    "title": "Renamed",
                    "options": [
                        {"value": "a", "label": "Uno"},
                        {"value": "b", "label": "Two"},
                    ],
                }
            ],
        )
        == []
    )
    assert classify_changes([field("html")], []) == []
    source_text = field("text")
    target_number = field("number")
    converted = classify_changes([source_text], [target_number])
    assert converted == [{
        "id": "answer",
        "source": source_text,
        "target": target_number,
        "rule": "scalar",
        "version": 2,
        "map": {},
    }]
    for before, after in [
        (field("signature"), field("text")),
        (field("checkbox"), field("time")),
        (field("checkbox"), field("multiple")),
        (field("checkbox"), field("number")),
        (field("in"), field("text")),
        (field("text"), field("radio")),
        (field("text"), field("todo")),
        (field("text", id="name"), None),
    ]:
        with pytest.raises(ValidationError):
            classify_changes([before], [after] if after else [])


@pytest.mark.parametrize(
    "source,target,value,expected,expected_reason",
    [
        ("text", "textarea", "  hello\r\nworld ", "  hello\r\nworld ", "converted"),
        ("textarea", "text", "hello\r\nworld", "hello world", "converted"),
        ("text", "number", " 0 ", 0.0, "converted"),
        ("text", "number", "1.25", 1.25, "converted"),
        ("text", "number", "unknown", MISSING, "invalid"),
        ("text", "number", "NaN", MISSING, "invalid"),
        ("text", "number", "Infinity", MISSING, "invalid"),
        ("text", "number", None, MISSING, "unset"),
        ("checkbox", "text", False, "False", "converted"),
        ("number", "text", 0, "0", "converted"),
        ("text", "email", "a@example.com", "a@example.com", "converted"),
        ("text", "email", "a@example.com trailing", MISSING, "invalid"),
        ("text", "tel", "+1 202-555-0123", "+12025550123", "converted"),
        ("text", "tel", "no phone", MISSING, "invalid"),
        (
            "text", "date", "2026-09-11", "2026-09-11T00:00:00+00:00",
            "converted",
        ),
        ("text", "date", "2026-02-30", MISSING, "invalid"),
        ("text", "time", "23:45", "23:45", "converted"),
        ("text", "time", "25:45", MISSING, "invalid"),
        (
            "bookmark",
            "text",
            {"url": "https://example.com", "title": "Example"},
            "https://example.com",
            "converted",
        ),
        (
            "location",
            "text",
            {"name": "Office", "address": "123 Main"},
            "Office, 123 Main",
            "converted",
        ),
    ],
)
def test_scalar_conversions_and_invalid_values(
    source, target, value, expected, expected_reason,
):
    result, reason = convert_value(value, field(source), field(target))
    assert result is MISSING if expected is MISSING else result == expected
    assert reason == expected_reason


def test_table_and_collection_conversions():
    options = [{"value": "yes-id", "label": "Yes"}, {"value": "no-id", "label": "No"}]
    radio, multi = field("radio", options=options), field("multiple", options=options)
    assert convert_value("no-id", radio, field("text"))[0] == "No"
    assert convert_value("yes-id", radio, multi)[0] == ["yes-id"]
    assert convert_value(["yes-id", "no-id"], multi, radio)[0] is MISSING
    assert convert_value(["yes-id", "no-id"], multi, field("text"))[0] == "Yes No"
    # Replacement is configured as a Select, then its final options/Multiple
    # setting determine the conversion when the form is saved.
    final_select = field(
        "select",
        multiple=True,
        options=[
            {"value": "checked", "label": "True"},
            {"value": "unchecked", "label": "False"},
        ],
    )
    changes = classify_changes(
        [field("radio", options=final_select["options"])], [final_select]
    )
    assert convert_submission({"answer": "unchecked"}, changes)[0] == {
        "answer": ["unchecked"]
    }
    checkbox_to_select = field(
        "select",
        options=[
            {"value": "true", "label": "True"},
            {"value": "false", "label": "False"},
        ],
    )
    assert convert_value(True, field("checkbox"), checkbox_to_select) == (
        "true",
        "converted",
    )
    assert convert_value(False, field("checkbox"), checkbox_to_select) == (
        "false",
        "converted",
    )
    custom_select = field(
        "select",
        options=[
            {"value": "minimal", "label": "Minimal"},
            {"value": "complete", "label": "Complete"},
        ],
    )
    assert convert_value(
        True,
        field("checkbox"),
        custom_select,
        mapping={"true": "complete", "false": None},
    ) == ("complete", "converted")
    assert convert_value(
        False,
        field("checkbox"),
        custom_select,
        mapping={"true": "complete", "false": None},
    ) == (MISSING, "invalid")
    todo = {
        "items": [
            {"text": "notes", "checked": False},
            {"text": "done", "checked": True},
        ],
    }
    assert convert_value(todo, field("todo"), field("textarea"))[0] == (
        "- [ ] notes\n- [x] done"
    )
    link = {"url": "https://example.com", "title": "Example", "description": "Kept"}
    assert convert_value(link, field("out"), field("bookmark"))[0] == link
    before = field(
        "table",
        columns=[
            field("text", id="quantity"),
            field("text", id="remove"),
            field("checkbox", id="keep"),
        ],
    )
    after = field(
        "table", columns=[field("number", id="quantity"), field("checkbox", id="keep")]
    )
    rows = {
        "rows": [
            {"quantity": "0", "remove": "old", "keep": False},
            {"quantity": "oops", "keep": True},
        ]
    }
    original = deepcopy(rows)
    assert convert_value(rows, before, after)[0] == {
        "rows": [{"quantity": 0.0, "keep": False}, {"keep": True}]
    }
    assert rows == original
    assert "old" in convert_value(rows, before, field("textarea"))[0]


def test_submission_notice_preserves_first_values_and_unrelated_answers():
    first = classify_changes([field("text")], [field("number")])
    values, notice = convert_submission({"answer": "012", "unrelated": False}, first)
    assert values == {"answer": 12.0, "unrelated": False}
    assert notice == {"answer": {
        "schema": field("text"),
        "value": "012",
        "generation": 0,
        "reason": "converted",
    }}
    values, notice = convert_submission(
        values,
        classify_changes([field("number")], []),
        previous_notice=notice,
        generation=1,
    )
    assert values == {"unrelated": False}
    assert notice == {"answer": {
        "schema": field("text"),
        "value": "012",
        "generation": 0,
        "reason": "removed",
    }}
    assert convert_submission({}, first) == ({}, {})
    assert (
        convert_submission({"answer": "bad"}, first)[1]["answer"]["reason"] == "invalid"
    )
