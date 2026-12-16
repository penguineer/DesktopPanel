"""Tests for GTD widget lifecycle and render-tree configuration."""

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
        _gtd_container=container,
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


def test_gtd_headers_and_error_render_last_without_reordering_layout():
    from render_order import render_children_last

    class Canvas:
        def __init__(self, children):
            self.children = list(children)

        def remove(self, canvas):
            self.children.remove(canvas)

        def add(self, canvas):
            self.children.append(canvas)

    class Widget:
        def __init__(self, name):
            self.canvas = name

    # Simulate Kivy BoxLayout source order: header, error, scrolling content.
    header, error, scroll = (Widget(name) for name in ("header", "error", "scroll"))
    parent = SimpleNamespace(
        children=[scroll, error, header],
        canvas=Canvas(["header", "error", "scroll"]),
    )
    render_children_last(parent, error, header)
    assert parent.canvas.children == ["scroll", "error", "header"]
    assert parent.children == [scroll, error, header]


def test_global_chrome_draws_after_content_without_reordering_layout():
    from globalcontent import GlobalContentArea
    from render_order import render_children_last

    class Canvas:
        def __init__(self, items):
            self.children = list(items)

        def remove(self, item):
            self.children.remove(item)

        def add(self, item):
            self.children.append(item)

    class Widget:
        def __init__(self, key):
            self.canvas = key

    status, content = Widget("status"), Widget("content")
    nav, main = Widget("nav"), Widget("main")
    main_column = SimpleNamespace(canvas=Canvas(["status", "content"]))
    main_layout = SimpleNamespace(canvas=Canvas(["nav", "main"]))
    page = SimpleNamespace(ids=SimpleNamespace(
        main_column=main_column, status_area=status,
        main_layout=main_layout, navigation_column=nav,
    ))
    GlobalContentArea.on_kv_post(page, None)
    assert main_column.canvas.children == ["content", "status"]
    assert main_layout.canvas.children == ["main", "nav"]
