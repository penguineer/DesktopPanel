"""Tests for GTD issue-list observer cleanup."""

from types import SimpleNamespace
from unittest.mock import Mock

from issues import IssueList
from page_gtd import GtdPage


def test_issue_list_teardown_stops_observer():
    observer = Mock()
    state = SimpleNamespace(_observer=observer)

    IssueList.teardown(state)
    IssueList.teardown(state)

    observer.teardown.assert_called_once_with()
    assert state._observer is None


def test_gtd_page_tears_down_issue_list():
    issue_list = Mock()
    obligation_list = Mock()
    page = SimpleNamespace(ids=SimpleNamespace(issuelist=issue_list, obligations=obligation_list))

    GtdPage.teardown(page)

    issue_list.teardown.assert_called_once_with()
    obligation_list.teardown.assert_called_once_with()


import pytest


@pytest.mark.parametrize("conf, visible", [
    (None, False),
    ({}, False),
    ({"issuelist": {"label": "GTD"}}, False),
    ({"issuelist": {"path": ""}}, False),
    ({"issuelist": {"path": "configuration/issuelist.json"}}, True),
    ({"obligations": {"path": "configuration/obligations.yaml"}}, False),
    ({"issuelist": {"path": "a"}, "obligations": {"path": "b"}}, True),
])
def test_issue_list_visibility_follows_configuration(conf, visible):
    # Test the predicate bound by KV without constructing a GUI window.
    assert GtdPage.issue_list_configured(conf) is visible
