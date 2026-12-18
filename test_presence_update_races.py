"""Regression tests for presence update and observation races.

These tests use the actual Kivy properties and callbacks without opening a
network connection. No server writes are performed.
"""

import pytest
from kivy.base import EventLoop

@pytest.fixture(autouse=True)
def allow_headless_widgets(monkeypatch):
    # Widget construction normally requires a Window; these tests exercise
    # only properties and callbacks, not layout or rendering.
    monkeypatch.setattr(EventLoop, "ensure_window", lambda: None)


from presence_conn import (
    PingTechPresenceReceiver, Presence, PresenceChangeHandler,
    PresenceHistoryFetcher, PresenceSvcCfg, PresenceTracker,
)


class RecordingPublisher:
    def __init__(self):
        self.calls = []

    def post_status(self, status, message=None, request_id=None):
        self.calls.append((status, request_id))


def _presence(status, timestamp):
    return Presence("alice", status=status, timestamp=timestamp)


def _wire_tracker(handler, tracker):
    handler.bind(requested_event=tracker.setter("requested_event"))
    handler.bind(confirmed_event=tracker.setter("confirmed_event"))
    handler.bind(failed_event=tracker.setter("failed_event"))


def test_stale_get_never_causes_second_post():
    handler = PresenceChangeHandler()
    http = RecordingPublisher()
    mqtt = RecordingPublisher()
    handler.publishers = [http, mqtt]

    handler.post_status("present")
    assert len(http.calls) == len(mqtt.calls) == 1
    request_id = http.calls[0][1]
    assert request_id == mqtt.calls[0][1]

    # Response to a GET started before the button press.
    # The handler must not treat it as a new user command.
    assert handler.post_pending
    handler.confirm_post(request_id, {"status": "present",
                                     "timestamp": "2026-01-01T10:00:00"})
    assert not handler.post_pending
    assert len(http.calls) == len(mqtt.calls) == 1


def test_same_status_is_two_distinct_user_actions():
    handler = PresenceChangeHandler()
    http = RecordingPublisher()
    mqtt = RecordingPublisher()
    handler.publishers = [http, mqtt]

    handler.post_status("present")
    first = http.calls[-1][1]
    handler.confirm_post(first, {"status": "present",
                                 "timestamp": "2026-01-01T10:00:00"})
    handler.post_status("present")
    second = http.calls[-1][1]
    assert second != first
    assert http.calls == [("present", first), ("present", second)]
    assert mqtt.calls == http.calls


def test_old_confirmation_cannot_complete_newer_request():
    handler = PresenceChangeHandler()
    handler.publishers = [RecordingPublisher()]
    handler.post_status("present")
    first_id = handler.publishers[0].calls[-1][1]
    handler.post_status("away")
    second_id = handler.publishers[0].calls[-1][1]

    handler.confirm_post(first_id, {"status": "present",
                                    "timestamp": "2026-01-01T10:00:00"})
    assert handler.post_pending
    assert handler.requested_status == "away"
    handler.confirm_post(second_id, {"status": "away",
                                     "timestamp": "2026-01-01T10:00:01"})
    assert not handler.post_pending


def test_optimistic_entry_only_confirmed_by_matching_post_result():
    tracker = PresenceTracker()
    tracker.active_presence = _presence("present", "2026-01-01T09:00:00")
    tracker.requested_event = (1, "present")
    assert tracker.has_optimistic_entry
    assert len(tracker.tracked_entries) == 2

    tracker.active_presence = _presence("present", "2026-01-01T09:00:00")
    assert tracker.has_optimistic_entry
    tracker.confirmed_event = (1, "present", "2026-01-01T10:00:00")
    assert not tracker.has_optimistic_entry
    assert tracker.tracked_entries[0].since == "2026-01-01T10:00:00"
    assert tracker.tracked_entries[1].until == "2026-01-01T10:00:00"


def test_failed_operation_does_not_leave_optimistic_entry():
    tracker = PresenceTracker()
    tracker.active_presence = _presence("away", "2026-01-01T09:00:00")
    tracker.requested_event = (1, "present")
    tracker.failed_event = 1
    assert not tracker.has_optimistic_entry
    assert len(tracker.tracked_entries) == 1
    assert tracker.tracked_entries[0].status == "away"
    assert tracker.tracked_entries[0].is_current


def test_confirmed_event_survives_stale_get():
    tracker = PresenceTracker()
    tracker.active_presence = _presence("away", "2026-01-01T09:00:00")
    tracker.requested_event = (1, "present")
    tracker.confirmed_event = (1, "present", "2026-01-01T10:00:00")

    tracker.active_presence = _presence("away", "2026-01-01T09:00:00")
    assert tracker.tracked_entries[0].status == "present"
    assert tracker.tracked_entries[0].since == "2026-01-01T10:00:00"


def test_history_seed_synchronizes_tracker_status():
    from presence_conn import PresenceTrackedEntry

    tracker = PresenceTracker()
    entries = [PresenceTrackedEntry("present", "2026-01-01T10:00:00"),
               PresenceTrackedEntry("away", "2026-01-01T09:00:00",
                                    "2026-01-01T10:00:00")]
    tracker.seed_from_history(entries)
    tracker.active_presence = _presence("present", "2026-01-01T10:00:00")
    assert len(tracker.tracked_entries) == 2


def test_out_of_order_get_is_discarded(monkeypatch):
    from presence_conn import PingTechPresenceReceiver
    import presence_conn

    requests = []
    monkeypatch.setattr(presence_conn, "UrlRequest",
                        lambda **kwargs: requests.append(kwargs))

    receiver = PingTechPresenceReceiver()
    receiver.svc_conf = PresenceSvcCfg("https://example.test/v0", "alice", "token")
    receiver.handle_self = "alice"
    receiver.contacts = {"alice": object()}
    receiver.receive_status()
    receiver.receive_status()
    newer = {"entries": [{"handle": "alice", "status": "present",
                           "timestamp": "2026-01-01T10:00:00"}]}
    older = {"entries": [{"handle": "alice", "status": "away",
                           "timestamp": "2026-01-01T09:00:00"}]}
    requests[1]["on_success"](None, newer)
    requests[0]["on_success"](None, older)
    assert receiver.active_presence.status == "present"


def test_get_from_prior_epoch_is_discarded(monkeypatch):
    import presence_conn

    requests = []
    monkeypatch.setattr(presence_conn, "UrlRequest",
                        lambda **kwargs: requests.append(kwargs))
    receiver = PingTechPresenceReceiver()
    receiver.svc_conf = PresenceSvcCfg("https://example.test/v0", "alice", "token")
    receiver.handle_self = "alice"
    receiver.contacts = {"alice": object()}
    receiver.receive_status()
    receiver.observation_epoch += 1
    requests[0]["on_success"](None, {"entries": [
        {"handle": "alice", "status": "away"}]})
    assert receiver.active_presence is None


def test_history_get_from_prior_epoch_is_discarded(monkeypatch):
    import presence_conn

    requests = []
    monkeypatch.setattr(presence_conn, "UrlRequest",
                        lambda **kwargs: requests.append(kwargs))
    history = PresenceHistoryFetcher()
    history.svc_conf = PresenceSvcCfg("https://example.test/v0", "alice", "token")
    history.fetch_history()
    history.observation_epoch += 1
    requests[0]["on_success"](None, {"entries": [
        {"status": "away", "timestamp": "2026-01-01T09:00:00"}]})
    assert history.tracked_entries == []


def test_post_publisher_reports_confirmed_timestamp(monkeypatch):
    import presence_conn

    requests = []
    successes = []
    monkeypatch.setattr(presence_conn, "UrlRequest",
                        lambda **kwargs: requests.append(kwargs))

    publisher = presence_conn.PingTechPresenceUpdater()
    publisher.svc_conf = PresenceSvcCfg("https://example.test/v0", "alice", "token")
    publisher.confirmation_callback = lambda request_id, result: successes.append(
        (request_id, result["timestamp"]))
    publisher.post_status("present", request_id=5)
    assert len(requests) == 1
    requests[0]["on_success"](None, {"status": "present",
                                     "timestamp": "2026-01-01T10:00:00"})
    assert successes == [(5, "2026-01-01T10:00:00")]


def test_stale_get_during_pending_post_does_not_republish(monkeypatch):
    """Exercise the real receiver and publisher callback wiring together."""
    import presence_conn

    requests = []
    monkeypatch.setattr(presence_conn, "UrlRequest",
                        lambda **kwargs: requests.append(kwargs))

    cfg = PresenceSvcCfg("https://example.test/v0", "alice", "token")
    receiver = PingTechPresenceReceiver()
    receiver.svc_conf = cfg
    receiver.handle_self = "alice"
    receiver.contacts = {"alice": object()}

    http = presence_conn.PingTechPresenceUpdater()
    http.svc_conf = cfg
    mqtt = RecordingPublisher()
    handler = PresenceChangeHandler()
    handler.publishers = [http, mqtt]
    handler.bind(post_pending=receiver.setter("post_pending"))
    handler.bind(observation_epoch=receiver.setter("observation_epoch"))
    http.confirmation_callback = handler.confirm_post
    http.failure_callback = handler.fail_post

    receiver.receive_status()
    assert len(requests) == 1
    handler.post_status("present")
    assert len(requests) == 2  # one GET, one POST
    assert requests[1]["method"] == "POST"
    assert mqtt.calls == [("present", 1)]

    requests[0]["on_success"](None, {"entries": [
        {"handle": "alice", "status": "away",
         "timestamp": "2026-01-01T09:00:00"}]})
    assert receiver.active_presence is None
    assert len(requests) == 2  # stale GET cannot initiate another POST
    assert len(mqtt.calls) == 1

    requests[1]["on_success"](None, {
        "status": "present", "timestamp": "2026-01-01T10:00:00"})
    assert not handler.post_pending
    assert handler.requested_status is None
    assert len(mqtt.calls) == 1
