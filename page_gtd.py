""" Module for page GTD """

from kivy.lang import Builder

import globalcontent

Builder.load_string("""
#:import IssueList issues.IssueList
#:import ObligationList obligations.ObligationList

<GtdPage>:
    label: 'gtd'
    icon: 'assets/icon_gtd.png'

    BoxLayout:
        id: gtd_columns
        orientation: 'horizontal'

        ObligationList:
            id: obligations
            conf: root.conf.get('obligations', {}) if root.conf else {}
            size_hint_x: 1

        IssueList:
            id: issuelist
            conf: root.conf.get("issuelist", {}) if root.conf else {}
            size_hint: None, 1
            width: 300
""")


def configured_widgets(conf):
    """Return GTD widget names with a source path, in visual order."""
    config = conf or {}
    return tuple(
        name for name in ("obligations", "issuelist")
        if (config.get(name) or {}).get("path")
    )


class GtdPage(globalcontent.ContentPage):
    def on_kv_post(self, _base_widget):
        # Keep actual widget instances alive after detaching them.  Kivy ids
        # are weak proxies, so saving self.ids alone would not be sufficient.
        # KV adds ObligationList first and IssueList second.
        container = self.ids.gtd_columns
        obligations, issues = reversed(container.children)
        self._gtd_container = obligations.parent  # real widget, not a weak proxy
        self._gtd_widgets = {"obligations": obligations, "issuelist": issues}

        obligations.bind(error=self._on_obligations_error)
        self._on_obligations_error(obligations, obligations.error)
        self._sync_widgets()

    def on_conf(self, _instance, _conf):
        if hasattr(self, "_gtd_widgets"):
            self._sync_widgets()

    def _sync_widgets(self):
        container = self._gtd_container
        wanted = [self._gtd_widgets[name] for name in configured_widgets(self.conf)]
        if list(reversed(container.children)) == wanted:
            return

        # A zero-width / transparent RecycleView still issues stencil drawing
        # commands. Detach unconfigured widgets rather than merely hiding them.
        # Reattach in KV order; add_widget() renders the last added child last.
        for widget in self._gtd_widgets.values():
            if widget.parent is container:
                container.remove_widget(widget)
        for widget in wanted:
            container.add_widget(widget)

    def _on_obligations_error(self, _widget, error):
        self.notification = 'Critical' if error else 'None'

    def on_active(self, _instance, active):
        super().on_active(_instance, active)
        if active:
            self.ids.obligations.refresh_dates()

    def teardown(self):
        self.ids.issuelist.teardown()
        self.ids.obligations.teardown()
