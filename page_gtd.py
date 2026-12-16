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
        orientation: 'horizontal'

        ObligationList:
            id: obligations
            conf: root.conf.get('obligations', {}) if root.conf else {}
            size_hint_x: 1 if root.conf and root.conf.get('obligations', {}).get('path') else None
            width: 0 if not root.conf or not root.conf.get('obligations', {}).get('path') else 1
            opacity: 1 if root.conf and root.conf.get('obligations', {}).get('path') else 0

        IssueList:
            id: issuelist
            conf: root.conf.get("issuelist", {}) if root.conf else {}
            size_hint: None, 1
            width: 300 if root.issue_list_configured(root.conf) else 0
            opacity: 1 if root.issue_list_configured(root.conf) else 0
""")


class GtdPage(globalcontent.ContentPage):
    @staticmethod
    def issue_list_configured(conf):
        """Show the issue list only when a source path is configured."""
        return bool(conf and conf.get("issuelist", {}).get("path"))

    def on_kv_post(self, _base_widget):
        self.ids.obligations.bind(error=self._on_obligations_error)
        self._on_obligations_error(self.ids.obligations, self.ids.obligations.error)

    def _on_obligations_error(self, _widget, error):
        self.notification = 'Critical' if error else 'None'

    def on_active(self, _instance, active):
        super().on_active(_instance, active)
        if active:
            self.ids.obligations.refresh_dates()

    def teardown(self):
        self.ids.issuelist.teardown()
        self.ids.obligations.teardown()
