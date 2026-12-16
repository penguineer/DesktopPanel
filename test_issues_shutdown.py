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


def test_issue_list_visibility_follows_configuration(monkeypatch):
    # Exercise the Kivy bindings without opening watchers for test paths.
    from obligations import ObligationList

    monkeypatch.setattr(IssueList, "_on_conf", lambda *args: None)
    monkeypatch.setattr(ObligationList, "_on_conf", lambda *args: None)

    page = GtdPage(conf={})
    try:
        issue_list = page.ids.issuelist
        obligations = page.ids.obligations

        assert issue_list.width == 0
        assert issue_list.opacity == 0

        page.conf = {"issuelist": {"path": "configuration/issuelist.json"}}
        assert issue_list.width == 300
        assert issue_list.opacity == 1
        assert obligations.width == 0
        assert obligations.opacity == 0

        page.conf = {"obligations": {"path": "configuration/obligations.yaml"}}
        assert issue_list.width == 0
        assert issue_list.opacity == 0
        assert obligations.size_hint_x == 1
        assert obligations.opacity == 1

        page.conf = {
            "issuelist": {"path": "configuration/issuelist.json"},
            "obligations": {"path": "configuration/obligations.yaml"},
        }
        assert issue_list.width == 300
        assert issue_list.opacity == 1

        page.conf = {"issuelist": {"label": "GTD"}}
        assert issue_list.width == 0
        assert issue_list.opacity == 0
    finally:
        page.teardown()
