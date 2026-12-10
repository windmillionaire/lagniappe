"""Tests for local-timezone wall-clock test helpers."""

from datetime import UTC, date, datetime

import pytest

from testing.utility.local_time import local_date_from_utc_datetime


pytestmark = pytest.mark.tooling


def test_local_date_from_utc_datetime_returns_date():
    utc_dt = datetime(2026, 6, 15, 23, 30, 0, tzinfo=UTC)
    result = local_date_from_utc_datetime(utc_dt)

    assert type(result) is date
    assert result == utc_dt.astimezone().date()
    assert result.isoformat() == utc_dt.astimezone().date().isoformat()
