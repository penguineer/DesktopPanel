"""Obligations widget error transitions and page-level notification."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

from obligations import ObligationList
from page_gtd import GtdPage


def _state():
    return SimpleNamespace(
        _generation=3,
        _obligations=[("Old", date(2026, 12, 1))],
        _refresh_entries=Mock(),
        _apply_error=Mock(),
    )


def test_failure_clears_outdated_data_and_reports_error():
    state = _state()
    error = ValueError("invalid date")
    ObligationList._apply_result(state, error, 3)
    assert state._obligations == []
    state._apply_error.assert_called_once_with(error)
    state._refresh_entries.assert_called_once_with()


def test_stale_observer_result_is_ignored():
    state = _state()
    ObligationList._apply_result(state, ValueError("old"), 2)
    assert len(state._obligations) == 1
    state._apply_error.assert_not_called()


def test_recovery_clears_error():
    state = _state()
    ObligationList._apply_result(state, None, 3)
    state._apply_error.assert_called_once_with(None)


def test_gtd_page_marks_technical_errors_only():
    page = SimpleNamespace(notification="None")
    GtdPage._on_obligations_error(page, None, True)
    assert page.notification == "Critical"
    GtdPage._on_obligations_error(page, None, False)
    assert page.notification == "None"


def test_obligation_teardown_stops_observer_and_clock_once():
    observer, clock = Mock(), Mock()
    state = SimpleNamespace(_generation=1, _observer=observer, _clock=clock)
    ObligationList.teardown(state)
    ObligationList.teardown(state)
    observer.teardown.assert_called_once_with()
    clock.cancel.assert_called_once_with()
