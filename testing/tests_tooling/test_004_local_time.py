"""Tests for local-timezone wall-clock test helpers."""

from datetime import UTC, date, datetime

import pytest

from testing.utility.local_time import (
    local_date_from_utc_datetime,
    local_date_iso,
    local_date_plus_days_iso,
    local_datetime_utc,
)


pytestmark = pytest.mark.tooling


def test_local_date_from_utc_datetime_returns_date():
    utc_dt = datetime(2026, 6, 15, 23, 30, 0, tzinfo=UTC)
    result = local_date_from_utc_datetime(utc_dt)

    assert type(result) is date
    assert result == utc_dt.astimezone().date()
    assert result.isoformat() == utc_dt.astimezone().date().isoformat()


def test_local_datetime_utc_preserves_local_calendar_day():
    today_utc = local_datetime_utc()
    two_days_ago_utc = local_datetime_utc(-2)

    assert today_utc.tzinfo is UTC
    assert local_date_from_utc_datetime(today_utc).isoformat() == local_date_iso()
    assert (
        local_date_from_utc_datetime(two_days_ago_utc).isoformat()
        == local_date_plus_days_iso(-2)
    )
