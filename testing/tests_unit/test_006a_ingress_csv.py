"""
Unit tests for CSV processing (process_csv) and column type inference.

Tests the validate.py functions that parse CSV files and infer column types.
Uses various CSV files with different formats, delimiters, and edge cases.
"""

import signal
from pathlib import Path

import pytest

from lagniappe.core.tools.files.validate import create_schema, process_csv
from lagniappe.core import exceptions


# Path to test CSV files
CSV_DIR = Path(__file__).parent.parent / "files"


# --- ProcessCSV Tests ---


def test_standard_csv():
    """Test processing a standard comma-delimited CSV."""
    csv_path = CSV_DIR / "sample_data.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    assert result["delimiter"] == ","
    assert result["row_count"] == 10
    assert result["column_count"] == 7

    # Check column structure
    columns = result["columns"]
    column_labels = [c["label"] for c in columns.values()]
    assert column_labels == [
        "id", "first_name", "last_name", "email", "department", "hire_date", "salary"
    ]


def test_semicolon_delimiter():
    """Test processing a semicolon-delimited CSV."""
    csv_path = CSV_DIR / "csv_semicolon.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    assert result["delimiter"] == ";"
    assert result["row_count"] == 3
    assert result["column_count"] == 4

    column_labels = [c["label"] for c in result["columns"].values()]
    assert "name" in column_labels
    assert "email" in column_labels
    assert "status" in column_labels
    assert "score" in column_labels


def test_empty_rows_skipped():
    """Test that empty rows are skipped during processing."""
    csv_path = CSV_DIR / "csv_with_empties.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    # Should have 4 valid data rows (rows with at least one value)
    assert result["row_count"] == 4
    assert result["column_count"] == 4
    columns = result["columns"]
    assert [
        {columns[key]["label"]: value for key, value in row.items()}
        for row in result["rows"]
    ] == [
        {"id": "1", "name": "First", "value": "100", "notes": "Some notes"},
        {"id": "2", "name": "Second", "value": "200", "notes": ""},
        {"id": "3", "name": "Third", "value": "", "notes": "Missing value"},
        {"id": "4", "name": "Fourth", "value": "400", "notes": "Last row"},
    ]


def test_header_only_raises():
    """Test that a CSV with only headers raises an error."""
    csv_path = CSV_DIR / "csv_header_only.csv"
    text = csv_path.read_text()

    with pytest.raises(exceptions.ValidationError, match="No valid data rows"):
        process_csv(text)


def test_no_header_raises():
    """Test that an empty CSV raises an error."""
    with pytest.raises(exceptions.ValidationError, match="No header row"):
        process_csv("")


def test_rows_keyed_by_column_id():
    """Test that row data is keyed by column IDs."""
    csv_path = CSV_DIR / "sample_data.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    columns = result["columns"]
    assert all(key == column["id"] for key, column in columns.items())
    assert len(result["rows"]) == 10
    for row in result["rows"]:
        assert set(row) == set(columns)
    assert {
        columns[key]["label"]: value for key, value in result["rows"][0].items()
    } == {
        "id": "1", "first_name": "Alice", "last_name": "Johnson",
        "email": "alice.johnson@example.com", "department": "Engineering",
        "hire_date": "2021-03-15", "salary": "85000",
    }


# --- Column Type Inference Tests ---


def test_email_detection():
    """Test that email columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    email_col = next(c for c in result["columns"].values() if c["label"] == "email")
    assert email_col["type"] == "email"
    assert email_col["icon"] == "email"


def test_phone_detection():
    """Test that phone number columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    phone_col = next(c for c in result["columns"].values() if c["label"] == "phone")
    assert phone_col["type"] == "phone"
    assert phone_col["icon"] == "tel"


def test_date_detection():
    """Test that date columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    date_col = next(c for c in result["columns"].values() if c["label"] == "hire_date")
    assert date_col["type"] == "datetime"
    assert date_col["icon"] == "date"


def test_url_detection():
    """Test that URL columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    url_col = next(c for c in result["columns"].values() if c["label"] == "website")
    assert url_col["type"] == "url"
    assert url_col["icon"] == "link"


def test_url_detection_rejects_long_unsupported_path_within_deadline():
    """Reject unsupported URL syntax without pathological regex backtracking."""
    unsupported_url = f"https://example.com/{'a' * 100}?"

    def fail_on_timeout(*_):
        raise TimeoutError("URL type inference exceeded its deadline")

    previous_handler = signal.signal(signal.SIGALRM, fail_on_timeout)
    signal.setitimer(signal.ITIMER_REAL, 1)
    try:
        result = process_csv(f"website\n{unsupported_url}\n")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)

    url_col = next(
        c for c in result["columns"].values() if c["label"] == "website"
    )
    assert url_col["type"] == "string"


def test_boolean_detection():
    """Test that boolean columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    bool_col = next(c for c in result["columns"].values() if c["label"] == "active")
    assert bool_col["type"] == "boolean"
    assert bool_col["icon"] == "checkbox"


def test_categorical_detection():
    """Test that categorical columns are detected."""
    csv_path = CSV_DIR / "csv_mixed_types.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    # With improved detection: 8 rows, 3 unique short values = categorical
    cat_col = next(c for c in result["columns"].values() if c["label"] == "category")
    assert cat_col["type"] == "categorical"
    assert cat_col["icon"] == "radio"


def test_multi_categorical_detection():
    """Test that multi-value categorical columns are detected."""
    csv_path = CSV_DIR / "csv_multi_categorical.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    # Both 'tags' and 'departments' should be multi_categorical
    tags_col = next(c for c in result["columns"].values() if c["label"] == "tags")
    assert tags_col["type"] == "multi_categorical"
    assert tags_col["icon"] == "select"
    departments_col = next(
        c for c in result["columns"].values() if c["label"] == "departments"
    )
    assert departments_col["type"] == "multi_categorical"
    assert departments_col["icon"] == "select"


def test_number_detection():
    """Test that numeric columns are detected."""
    csv_path = CSV_DIR / "sample_data.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    salary_col = next(c for c in result["columns"].values() if c["label"] == "salary")
    assert salary_col["type"] == "number"
    assert salary_col["icon"] == "number"


def test_string_fallback():
    """Test that unrecognized columns default to string type."""
    csv_path = CSV_DIR / "sample_data.csv"
    text = csv_path.read_text()

    result = process_csv(text)

    name_col = next(c for c in result["columns"].values() if c["label"] == "first_name")
    assert name_col["type"] == "string"
    assert name_col["icon"] == "text"


def test_create_schema_keeps_small_multi_categorical_columns_as_multi_select():
    """Multi-categorical columns with 2-5 unique options must stay multi-select, not radio."""
    csv_text = "\n".join(
        [
            "Name,Status,Tags",
            "Item 1,Open,red;blue",
            "Item 2,Closed,blue;green",
            "Item 3,Open,red;green",
            "Item 4,Pending,red;blue",
            "Item 5,Closed,blue;green",
            "Item 6,Open,red;blue",
            "Item 7,Pending,blue;green",
            "Item 8,Open,red;green",
        ]
    )
    parsed = process_csv(csv_text)
    schema, separator = create_schema(parsed["columns"], parsed["rows"], form_type="page")

    assert separator == ";"
    fields_by_title = {field["title"]: field for field in schema}

    tags_field = fields_by_title["Tags"]
    assert tags_field["type"] == "select"
    assert tags_field["multiple"] is True
    assert str(tags_field["id"]).startswith("select-")
    assert [opt["label"] for opt in tags_field["options"]] == ["blue", "green", "red"]

    status_field = fields_by_title["Status"]
    assert status_field["type"] == "radio"
    assert "multiple" not in status_field
    assert str(status_field["id"]).startswith("radio-")
    assert [opt["label"] for opt in status_field["options"]] == ["Closed", "Open", "Pending"]
