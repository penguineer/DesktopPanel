"""Independent, read-only GTD obligations widget backed by a YAML file."""

from datetime import date
import re

import yaml
from kivy.clock import Clock
from kivy.lang import Builder
from kivy.properties import BooleanProperty, ColorProperty, DictProperty, ListProperty, StringProperty
from kivy.uix.boxlayout import BoxLayout

from reloadable_file import FileObserver
from scrollable_list import ScrollableList  # noqa: F401 - used by KV
from timewidget import humanize_duration_millis


_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_COLOR_WHITE = [1, 1, 1, 1]
_COLOR_OVERDUE = [0.87, 0.65, 0.65, 1]


def parse_obligations(stream):
    """Validate an entire YAML snapshot before publishing any entries.

    Return tuples of (title, date), stably ordered by date.
    """
    raw = yaml.safe_load(stream)
    if not isinstance(raw, list):
        raise ValueError("Obligations must be a YAML list (use [] for an empty list)")
    obligations = []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"Entry {index}: expected title and deadline")
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Entry {index}: title must be a nonempty string")
        deadline = entry.get("deadline")
        if type(deadline) is date:
            day = deadline  # PyYAML also accepts unquoted ISO dates.
        elif isinstance(deadline, str) and _DATE_PATTERN.fullmatch(deadline):
            try:
                day = date.fromisoformat(deadline)
            except ValueError as exc:
                raise ValueError(f"Entry {index}: invalid deadline {deadline!r}") from exc
        else:
            raise ValueError(f"Entry {index}: deadline must be an ISO date (YYYY-MM-DD)")
        obligations.append((title.strip(), day))
    obligations.sort(key=lambda item: item[1])
    return obligations


def relative_deadline(deadline, today):
    """Show up to two calendar-aware units, no smaller than a day."""
    if deadline == today:
        return "today"

    start, end = sorted((today, deadline))
    millis = (end - start).days * 24 * 60 * 60 * 1000
    text = humanize_duration_millis(millis, min_unit="d", reference_date=start)
    return f"in {text}" if deadline > today else f"since {text}"

Builder.load_string("""
<ObligationEntry>:
    orientation: 'vertical'
    size_hint_y: None
    padding: [6, 2, 6, 2]
    spacing: 0

    Label:
        text: root.title
        color: 1, 1, 1, 1
        font_size: 14
        text_size: self.size
        halign: 'left'
        valign: 'center'
        shorten: True
        shorten_from: 'right'

    BoxLayout:
        orientation: 'horizontal'
        size_hint_y: None
        height: 17

        Label:
            text: root.deadline_text
            color: 0.65, 0.69, 0.74, 1
            font_name: 'assets/FiraMono-Regular.ttf'
            font_size: 11
            text_size: self.size
            halign: 'left'
            valign: 'center'

        Label:
            text: root.relative_text
            color: root.relative_color
            font_name: 'assets/FiraMono-Regular.ttf'
            font_size: 11
            text_size: self.size
            halign: 'right'
            valign: 'center'

<ObligationList>:
    orientation: 'vertical'
    padding: [4, 4, 4, 4]
    spacing: 4

    # Frame geometry is drawn after all stencil push/pop operations.
    canvas.after:
        Color:
            rgba: root.border_color
        Line:
            rounded_rectangle: root.x + 2, root.y + 2, root.width - 4, root.height - 4, 5, 100
        Line:
            points: root.x + 6, root.top - 28, root.right - 6, root.top - 28

    FloatLayout:
        # Scroll content first; error and header labels must render afterwards.
        ScrollableList:
            id: scroll_list
            size_hint: 1, None
            height: max(0, self.parent.height - 28)
            pos: self.parent.pos
            opacity: 0 if root.error else 1

            RecycleView:
                id: rv
                data: root.entries
                viewclass: 'ObligationEntry'
                bar_width: 0
                do_scroll_y: True

                RecycleBoxLayout:
                    orientation: 'vertical'
                    default_size: 0, 43
                    default_size_hint: 1, None
                    size_hint_y: None
                    height: self.minimum_height

        Label:
            id: error_label
            text: root.error_message
            color: 0.89, 0.02, 0.16, 1
            font_size: 12
            text_size: self.size
            halign: 'center'
            valign: 'center'
            size_hint: 1, None
            height: max(0, self.parent.height - 28)
            pos: self.parent.pos
            opacity: 1 if root.error else 0

        Label:
            id: header
            text: 'Obligations'
            color: root.border_color
            bold: True
            size_hint: 1, None
            height: 24
            pos_hint: {'top': 1}
""")


class ObligationEntry(BoxLayout):
    title = StringProperty("")
    deadline_text = StringProperty("")
    relative_text = StringProperty("")
    relative_color = ColorProperty(_COLOR_WHITE)


class ObligationList(BoxLayout):
    conf = DictProperty(None)
    entries = ListProperty([])
    error = BooleanProperty(False)
    error_message = StringProperty("")
    border_color = ColorProperty([249 / 256, 176 / 256, 0, 1])

    def __init__(self, **kwargs):
        self._observer = None
        self._clock = None
        self._obligations = []
        self._last_date = None
        self._generation = 0
        super().__init__(**kwargs)
        self.bind(conf=self._on_conf)
        self._clock = Clock.schedule_interval(self._check_date, 60)
        self.property('conf').dispatch(self)

    def on_kv_post(self, _base_widget):
        self.ids.scroll_list.bind_scroll_view(self.ids.rv)
        self._refresh_entries()

    def _on_conf(self, _instance, conf):
        if self._observer is not None:
            self._observer.teardown()
            self._observer = None
        self._generation += 1
        generation = self._generation
        self._obligations = []
        self._refresh_entries()
        path = (conf or {}).get("path")
        if not path:
            self._apply_error(None)
            self._refresh_entries()
            return

        self._observer = FileObserver(
            path,
            parse_obligations,
            lambda value: Clock.schedule_once(
                lambda _dt: self._apply_loaded(value, generation)),
            lambda exc: Clock.schedule_once(
                lambda _dt: self._apply_result(exc, generation)),
        )
        try:
            self._observer.setup()
            self._observer.reload()
        except Exception as exc:
            self._apply_error(exc)

    def _apply_loaded(self, value, generation):
        if generation != self._generation:
            return
        self._obligations = value
        self._refresh_entries()

    def _apply_result(self, exc, generation):
        if generation != self._generation:
            return
        if exc is not None:
            self._obligations = []
            self._apply_error(exc)
            self._refresh_entries()
        else:
            self._apply_error(None)

    def _apply_error(self, exc):
        self.error = exc is not None
        self.error_message = f"Cannot load obligations: {exc}" if exc is not None else ""
        self.border_color = ([228 / 256, 5 / 256, 41 / 256, 1] if self.error
                             else [249 / 256, 176 / 256, 0, 1])

    def _check_date(self, _dt):
        today = date.today()
        if today != self._last_date:
            self.refresh_dates()

    def refresh_dates(self):
        if self.error:
            return
        self._refresh_entries()

    def _refresh_entries(self):
        today = date.today()
        self._last_date = today
        self.entries = [
            dict(title=title,
                 deadline_text=deadline.isoformat(),
                 relative_text=relative_deadline(deadline, today),
                 relative_color=_COLOR_OVERDUE if deadline < today else _COLOR_WHITE,
                 size_hint=[1, None], height=43)
            for title, deadline in self._obligations
        ]
        if self.ids and "rv" in self.ids:
            Clock.schedule_once(lambda _dt: self._post_refresh())

    def _post_refresh(self):
        if not self.ids or "rv" not in self.ids:
            return
        self.ids.rv.refresh_from_data()
        self.ids.scroll_list.update_indicators(self.ids.rv)

    def teardown(self):
        self._generation += 1
        observer = self._observer
        self._observer = None
        if observer is not None:
            observer.teardown()
        event = self._clock
        self._clock = None
        if event is not None:
            event.cancel()
