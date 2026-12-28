"""Regression tests for the calendar week shown in the status bar."""

from datetime import datetime
from types import SimpleNamespace

import pytest

import datetime_display


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 9, 9, 15, 42), "W37"),
        (datetime(2026, 1, 1, 9, 5), "W01"),
        (datetime(2021, 1, 1, 0, 0), "W53"),
        (datetime(2024, 12, 30, 23, 59), "W01"),
    ],
)
def test_week_has_iso_week_designator(monkeypatch, now, expected):
    class FixedDateTime:
        @staticmethod
        def now():
            return now

    monkeypatch.setattr(datetime_display, "datetime", FixedDateTime)
    display = SimpleNamespace()
    datetime_display.DateTimeDisplay.update_datetime(display)

    assert display.week_value == expected
    assert display.date_value == now.strftime("%Y-%m-%d")
    assert display.time_value == now.strftime("%H:%M")
