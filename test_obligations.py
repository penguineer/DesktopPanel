"""Validation and date rendering of independent YAML obligations."""

from datetime import date
from io import StringIO

import pytest

from obligations import parse_obligations, relative_deadline
from timewidget import humanize_duration_millis


def test_sorting_and_duplicate_deadlines():
    value = parse_obligations(StringIO("""
- title: Later
  deadline: "2027-02-01"
- title: First
  deadline: "2027-01-15"
- title: Second
  deadline: "2027-01-15"
"""))
    assert [title for title, _ in value] == ["First", "Second", "Later"]


def test_empty_list_and_unquoted_date():
    assert parse_obligations(StringIO("[]")) == []
    assert parse_obligations(StringIO("- title: A\n  deadline: 2027-01-15\n")) == [
        ("A", date(2027, 1, 15))
    ]


@pytest.mark.parametrize("data", [
    "",
    "{}",
    "null",
    "- title: A",
    "- deadline: '2027-01-15'",
    "- title: '  '\n  deadline: '2027-01-15'",
    "- title: A\n  deadline: '2027-02-29'",
    "- title: A\n  deadline: '2027-1-5'",
    "- title: A\n  deadline: 12",
    "- title: valid\n  deadline: '2027-01-01'\n- title: invalid",
])
def test_bad_files_fail_as_a_whole(data):
    with pytest.raises(ValueError):
        parse_obligations(StringIO(data))


def test_calendar_day_differences():
    today = date(2026, 12, 16)
    assert relative_deadline(today, today) == "today"
    assert relative_deadline(date(2026, 12, 17), today) == "in 1d"
    assert relative_deadline(date(2026, 12, 15), today) == "since 1d"
    assert relative_deadline(date(2026, 12, 6), today) == "since 1w 3d"
    assert relative_deadline(date(2026, 12, 26), today) == "in 1w 3d"


@pytest.mark.parametrize("start, end, expected", [
    (date(2026, 12, 16), date(2026, 12, 17), "1d"),
    (date(2026, 12, 16), date(2027, 1, 12), "3w 6d"),
    (date(2026, 12, 16), date(2027, 1, 13), "4w"),
    (date(2026, 12, 16), date(2027, 1, 16), "1mo"),
    (date(2026, 12, 16), date(2027, 1, 23), "1mo 1w"),
    (date(2027, 1, 31), date(2027, 2, 28), "1mo"),
    (date(2028, 2, 28), date(2028, 3, 1), "2d"),
    (date(2028, 2, 29), date(2029, 2, 28), "1y"),
    (date(2026, 12, 16), date(2031, 12, 16), "5y"),
    (date(2026, 12, 16), date(2032, 2, 16), "5y 2mo"),
    (date(2026, 12, 16), date(2027, 11, 17), "11mo 1d"),
])
def test_calendar_aware_deadline_units(start, end, expected):
    assert relative_deadline(end, start) == f"in {expected}"
    assert relative_deadline(start, end) == f"since {expected}"


def test_duration_cap_is_backward_compatible():
    duration = 45 * 86400000
    assert humanize_duration_millis(duration, max_unit="w") == "6w 3d"
    assert humanize_duration_millis(86400000, max_unit="w", trim_trailing_zeros=True) == "1d"
    assert humanize_duration_millis(86400000, max_unit="w") == "1d 0h"
    assert humanize_duration_millis(duration) != humanize_duration_millis(duration, max_unit="w")
    with pytest.raises(ValueError):
        humanize_duration_millis(duration, max_unit="centuries")


@pytest.mark.parametrize("start, end, expected", [
    (date(2026, 12, 16), date(2026, 12, 17), "1d"),
    (date(2026, 12, 16), date(2027, 1, 16), "1mo"),
    (date(2027, 1, 31), date(2027, 2, 28), "1mo"),
    (date(2028, 2, 29), date(2029, 2, 28), "1y"),
    (date(2026, 12, 16), date(2031, 12, 16), "5y"),
    (date(2026, 12, 16), date(2027, 11, 17), "11mo 1d"),
])
def test_shared_humanizer_calendar_dates(start, end, expected):
    millis = (end - start).days * 86400000
    assert humanize_duration_millis(millis, min_unit="d", reference_date=start) == expected


def test_shared_humanizer_min_unit_and_invalid_calendar_inputs():
    assert humanize_duration_millis(86400000 + 7200000, min_unit="d") == "1d"
    assert humanize_duration_millis(86400000, min_unit="d") == "1d"
    with pytest.raises(ValueError):
        humanize_duration_millis(86400000, min_unit="invalid")
    with pytest.raises(ValueError):
        humanize_duration_millis(86400000, min_unit="mo", max_unit="w")
    with pytest.raises(ValueError):
        humanize_duration_millis(86400000 + 1, reference_date=date(2026, 12, 16))
    with pytest.raises(ValueError):
        humanize_duration_millis(-86400000, reference_date=date(2026, 12, 16))
    with pytest.raises(ValueError):
        humanize_duration_millis(86400000, reference_date=date(2026, 12, 16), max_unit="w")
