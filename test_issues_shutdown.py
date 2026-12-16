"""Tests for GTD widget lifecycle and render-tree configuration."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from issues import IssueList
from page_gtd import GtdPage, configured_widgets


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


@pytest.mark.parametrize("conf, expected", [
    (None, ()),
    ({}, ()),
    ({"issuelist": {"label": "GTD"}}, ()),
    ({"issuelist": {"path": ""}}, ()),
    ({"issuelist": {"path": "configuration/issuelist.json"}}, ("issuelist",)),
    ({"obligations": {"path": "configuration/obligations.yaml"}}, ("obligations",)),
    ({"issuelist": {"path": "a"}, "obligations": {"path": "b"}},
     ("obligations", "issuelist")),
])
def test_configured_widgets(conf, expected):
    assert configured_widgets(conf) == expected


class _FakeWidget:
    def __init__(self):
        self.parent = None


class _FakeLayout:
    def __init__(self):
        self.children = []
        self.add_count = 0

    def add_widget(self, widget):
        assert widget.parent is None
        self.children.insert(0, widget)  # Kivy renders children[0] last.
        widget.parent = self
        self.add_count += 1

    def remove_widget(self, widget):
        self.children.remove(widget)
        widget.parent = None


def test_gtd_page_detaches_unconfigured_widgets_and_restores_order():
    container = _FakeLayout()
    obligations, issues = _FakeWidget(), _FakeWidget()
    container.add_widget(obligations)
    container.add_widget(issues)  # The initial KV layout contains both.

    page = SimpleNamespace(
        ids=SimpleNamespace(gtd_columns=container),
        _gtd_widgets={"obligations": obligations, "issuelist": issues},
        conf={},
    )

    def assert_visible(conf, expected):
        page.conf = conf
        GtdPage._sync_widgets(page)
        assert [name for name, widget in page._gtd_widgets.items()
                if widget.parent is container] == [
                    name for name in ("obligations", "issuelist") if name in expected
                ]
        assert [name for widget in reversed(container.children)
                for name, candidate in page._gtd_widgets.items()
                if widget is candidate] == list(expected)

    assert_visible({}, ())
    assert obligations.parent is None
    assert issues.parent is None

    assert_visible({"issuelist": {"path": "issues.json"}}, ("issuelist",))
    assert_visible({"obligations": {"path": "obligations.yaml"}}, ("obligations",))
    assert_visible({"issuelist": {"path": "issues.json"},
                    "obligations": {"path": "obligations.yaml"}},
                   ("obligations", "issuelist"))

    add_count = container.add_count
    GtdPage._sync_widgets(page)  # Unchanged configuration must not churn children.
    assert container.add_count == add_count

    assert_visible({"issuelist": {"path": ""}}, ())


@pytest.mark.parametrize("source, widget_name", [
    ("issues.py", "IssueList"),
    ("obligations.py", "ObligationList"),
])
def test_gtd_headers_and_borders_render_after_stencil(source, widget_name):
    # Headless regression guard for KV draw order. A real GL render is still
    # needed to verify the Raspberry Pi's stencil implementation.
    text = (Path(__file__).parent / source).read_text()
    rule = text.split(f"<{widget_name}>", 1)[1].split('""")', 1)[0]
    assert "canvas.after:" in rule
    assert rule.index("RecycleView:") < rule.index("id: header")
