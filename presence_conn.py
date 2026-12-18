""" Module for presence connectivity """

import datetime
import json
from abc import abstractmethod

import dateutil.parser
from kivy.clock import Clock
from kivy.logger import Logger
from kivy.network.urlrequest import UrlRequest
from kivy.properties import (ObjectProperty, StringProperty, ListProperty, DictProperty,
                             NumericProperty, BooleanProperty)
from kivy.uix.widget import Widget


# TODO make this a dataclass when we have the required python version available
class Presence(object):
    def __init__(self, handle, status=None, message=None, timestamp=None):
        if not handle:
            raise ValueError("Handle must be provided!")

        self._handle = handle
        self._status = status
        self._message = message
        self._timestamp = timestamp

    @property
    def handle(self):
        return self._handle

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, presence):
        self._status = presence

    @property
    def message(self):
        return self._message

    @message.setter
    def message(self, message):
        self._message = message

    @property
    def timestamp(self):
        return self._timestamp

    @timestamp.setter
    def timestamp(self, timestamp):
        self._timestamp = timestamp


class PresenceTrackedEntry(object):
    """A single presence status entry with start and optional end time."""

    def __init__(self, status, since, until=None):
        self._status = status
        self._since = since
        self._until = until

    @property
    def status(self):
        return self._status

    @property
    def since(self):
        return self._since

    @property
    def until(self):
        return self._until

    @property
    def is_current(self):
        return self._until is None

    @property
    def duration_ms(self):
        """Duration in milliseconds for past entries; None for the current entry."""
        if self._until is None:
            return None
        try:
            since_dt = dateutil.parser.parse(self._since)
            until_dt = dateutil.parser.parse(self._until)
            return int((until_dt - since_dt).total_seconds() * 1000)
        except (ValueError, TypeError):
            return None


class PresenceTracker(Widget):
    """Maintain local optimistic entries, confirmed only by POST responses."""

    active_presence = ObjectProperty(None, allownone=True)
    tracked_entries = ListProperty()
    requested_event = ObjectProperty(None, allownone=True)
    confirmed_event = ObjectProperty(None, allownone=True)
    failed_event = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._last_status = None
        self._last_timestamp = None
        self._pending_request_id = None
        self._optimistic = False
        self.bind(active_presence=self._on_active_presence)

    @property
    def has_optimistic_entry(self):
        return self._optimistic

    def on_requested_event(self, _instance, event):
        if event is None:
            return
        request_id, status = event
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        entries = list(self.tracked_entries)
        if entries and entries[0].is_current:
            previous = entries[0]
            entries[0] = PresenceTrackedEntry(previous.status, previous.since, now)
        entries.insert(0, PresenceTrackedEntry(status, now))
        self.tracked_entries = entries
        self._pending_request_id = request_id
        self._optimistic = True

    def on_confirmed_event(self, _instance, event):
        if event is None:
            return
        request_id, status, timestamp = event
        if not self._optimistic or request_id != self._pending_request_id:
            return
        entries = list(self.tracked_entries)
        if not entries:
            return
        entries[0] = PresenceTrackedEntry(status, timestamp)
        if len(entries) > 1:
            previous = entries[1]
            entries[1] = PresenceTrackedEntry(previous.status, previous.since, timestamp)
        self.tracked_entries = entries
        self._last_status = status
        self._last_timestamp = timestamp
        self._pending_request_id = None
        self._optimistic = False

    def on_failed_event(self, _instance, request_id):
        if not self._optimistic or request_id != self._pending_request_id:
            return
        # The request may still have reached the server: reconcile via history.
        entries = list(self.tracked_entries)[1:]
        if entries:
            previous = entries[0]
            entries[0] = PresenceTrackedEntry(previous.status, previous.since)
        self.tracked_entries = entries
        self._last_status = entries[0].status if entries else None
        self._last_timestamp = entries[0].since if entries else None
        self._pending_request_id = None
        self._optimistic = False

    def seed_from_history(self, entries):
        """Install authoritative history without replacing a newer local event."""
        if self._optimistic:
            return
        if entries and _is_older_timestamp(entries[0].since, self._last_timestamp):
            return
        self.tracked_entries = list(entries)
        self._last_status = entries[0].status if entries else None
        self._last_timestamp = entries[0].since if entries else None

    def _on_active_presence(self, _instance, value):
        if value is None or self._optimistic:
            return
        if _is_older_timestamp(value.timestamp, self._last_timestamp):
            return
        if value.status == self._last_status and (
                not value.timestamp or value.timestamp == self._last_timestamp):
            return
        since = value.timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
        entries = list(self.tracked_entries)
        if entries and entries[0].is_current:
            previous = entries[0]
            entries[0] = PresenceTrackedEntry(previous.status, previous.since, since)
        entries.insert(0, PresenceTrackedEntry(value.status, since))
        self.tracked_entries = entries
        self._last_status = value.status
        self._last_timestamp = since


def _is_older_timestamp(candidate, reference):
    if not candidate or not reference:
        return False
    try:
        candidate_dt = dateutil.parser.parse(candidate)
        reference_dt = dateutil.parser.parse(reference)
        if (candidate_dt.tzinfo is None) != (reference_dt.tzinfo is None):
            return False
        return candidate_dt < reference_dt
    except (ValueError, TypeError):
        return False

class PresencePublisher(Widget):
    error = StringProperty(None, allownone=True)
    retrieval_trigger = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    @abstractmethod
    def post_status(self, status, message=None, request_id=None):
        pass

    def _post_error(self, error):
        self.error = error
        self.property('error').dispatch(self)

    def trigger_retrieval(self):
        if self.retrieval_trigger:
            Clock.schedule_once(lambda dt: self.retrieval_trigger())


class MqttPresenceUpdater(PresencePublisher):
    mqttc = ObjectProperty(None, allownone=True)
    topic = StringProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def post_status(self, status, _message=None, request_id=None):
        if self.mqttc and self.topic:
            self.mqttc.publish(self.topic, status, qos=2)
            self.trigger_retrieval()

        self._post_error(None)


class PresenceSvcCfg(object):
    def __init__(self, svc, handle, token):
        if svc is None:
            raise ValueError("Service URL must be provided")

        if handle is None:
            raise ValueError("Handle must be provided")

        if token is None:
            raise ValueError("Token must be provided")

        self._svc = svc
        self._handle = handle
        self._token = token

    def auth_headers(self):
        return {
            'Authentication': self._token
        }

    def get_endpoint(self):
        return self._svc_endpoint("presence")

    def post_endpoint(self):
        return self._svc_endpoint("presence/" + self._handle)

    def history_endpoint(self, count=None):
        url = self._svc_endpoint("history")
        if count is not None:
            url += "?count=" + str(count)
        return url

    def _svc_endpoint(self, endpoint):
        return self._svc + "/" + endpoint


class PingTechPresenceUpdater(PresencePublisher):
    svc_conf = ObjectProperty(None, allownone=True)
    confirmation_callback = ObjectProperty(None, allownone=True)
    failure_callback = ObjectProperty(None, allownone=True)

    def post_status(self, status, message=None, request_id=None):
        if self.svc_conf is None:
            self._register_error("Presence service is not configured", request_id)
            return
        body = json.dumps({"status": status, "message": message if message else ""})
        UrlRequest(url=self.svc_conf.post_endpoint(),
                   method="POST",
                   req_body=body,
                   req_headers=self.svc_conf.auth_headers(),
                   on_success=lambda req, result: self._on_success(
                       req, result, request_id, status),
                   on_failure=lambda req, result: self._on_failure(
                       req, result, request_id),
                   on_error=lambda req, error: self._on_error(
                       req, error, request_id),
                   timeout=10)

    def _on_success(self, _request, result, request_id=None, status=None):
        if (not isinstance(result, dict)
                or result.get("status") != status
                or not isinstance(result.get("timestamp"), str)):
            self._register_error("Invalid presence update response", request_id)
            return
        self._post_error(None)
        if self.confirmation_callback:
            self.confirmation_callback(request_id, result)
        else:
            self.trigger_retrieval()

    def _on_failure(self, _request, result, request_id=None):
        self._register_error(result, request_id)

    def _on_error(self, _request, error, request_id=None):
        self._register_error(str(error), request_id)

    def _register_error(self, error, request_id=None):
        self._post_error(str(error))
        Logger.error("Presence: Got error on presence update: %s", str(error))
        if self.failure_callback:
            self.failure_callback(request_id)
        else:
            self.trigger_retrieval()

class PingTechPresenceReceiver(Widget):
    svc_conf = ObjectProperty(None, allownone=True)
    handle_self = StringProperty(None, allownone=True)
    contacts = DictProperty()
    active_presence = ObjectProperty(None, allownone=True)
    presence_list = ListProperty()
    retrieval_error = ObjectProperty(None, allownone=True)
    refresh_interval = NumericProperty(None, allownone=True)
    observation_epoch = NumericProperty(0)
    post_pending = BooleanProperty(False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.refresh_clock = None
        self._request_serial = 0
        self._last_applied_request = 0
        self.bind(refresh_interval=self._on_refresh_interval)

    def __del__(self):
        clock = getattr(self, 'refresh_clock', None)
        if clock:
            clock.cancel()

    def _on_refresh_interval(self, _instance, _value):
        if self.refresh_clock:
            self.refresh_clock.cancel()
            self.refresh_clock = None
        if self.refresh_interval:
            self.refresh_clock = Clock.schedule_interval(
                lambda dt: self.receive_status(), timeout=self.refresh_interval)

    def receive_status(self):
        if self.svc_conf is None:
            return
        self._request_serial += 1
        request_id = self._request_serial
        epoch = self.observation_epoch
        UrlRequest(url=self.svc_conf.get_endpoint(),
                   req_headers=self.svc_conf.auth_headers(),
                   on_success=lambda req, result: self._on_presence_json(
                       req, result, request_id, epoch),
                   on_failure=lambda req, result: self._on_failure(
                       req, result, request_id, epoch),
                   on_error=lambda req, error: self._on_error(
                       req, error, request_id, epoch),
                   timeout=10)

    def _is_current_response(self, request_id, epoch):
        if self.post_pending:
            return False
        if epoch is not None and epoch != self.observation_epoch:
            return False
        return request_id is None or request_id >= self._last_applied_request

    def _on_presence_json(self, _request, presence_json, request_id=None, epoch=None):
        if not self._is_current_response(request_id, epoch):
            return
        self.retrieval_error = None
        presence_list = []
        active_presence = None
        for entry in presence_json.get('entries', []):
            handle = entry.get("handle")
            if self.contacts.get(handle):
                presence = Presence(handle, status=entry.get("status"),
                                    message=entry.get("message"),
                                    timestamp=entry.get("timestamp"))
                presence_list.append(presence)
                if handle == self.handle_self:
                    active_presence = presence
        if request_id is not None:
            self._last_applied_request = request_id
        self.presence_list = presence_list
        self.active_presence = active_presence
        self.property('active_presence').dispatch(self)

    def _on_failure(self, _request, result, request_id=None, epoch=None):
        if self._is_current_response(request_id, epoch):
            self._register_error(str(result))

    def _on_error(self, _request, error, request_id=None, epoch=None):
        if self._is_current_response(request_id, epoch):
            self._register_error(str(error))

    def _register_error(self, error):
        self.retrieval_error = error
        self.active_presence = None
        self.presence_list = []
        Logger.error("Presence: Error while fetching presence: " + error)

class PresenceHistoryFetcher(Widget):
    """Fetch server history without applying responses invalidated by a POST."""

    svc_conf = ObjectProperty(None, allownone=True)
    count = NumericProperty(None, allownone=True)
    tracked_entries = ListProperty()
    observation_epoch = NumericProperty(0)
    post_pending = BooleanProperty(False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._request_serial = 0
        self._last_applied_request = 0

    def fetch_history(self):
        if self.svc_conf is None:
            return
        self._request_serial += 1
        request_id = self._request_serial
        epoch = self.observation_epoch
        url = self.svc_conf.history_endpoint(
            count=self.count if self.count else None)
        UrlRequest(url=url, req_headers=self.svc_conf.auth_headers(),
                   on_success=lambda req, result: self._on_history_json(
                       req, result, request_id, epoch),
                   on_failure=lambda req, result: self._on_failure(
                       req, result, request_id, epoch),
                   on_error=lambda req, error: self._on_error(
                       req, error, request_id, epoch),
                   timeout=10)

    def _is_current_response(self, request_id, epoch):
        if self.post_pending:
            return False
        if epoch is not None and epoch != self.observation_epoch:
            return False
        return request_id is None or request_id >= self._last_applied_request

    def _on_history_json(self, _request, history_json, request_id=None, epoch=None):
        if not self._is_current_response(request_id, epoch):
            return
        raw_entries = history_json.get('entries', [])
        entries = []
        for i, entry in enumerate(raw_entries):
            until = raw_entries[i - 1].get("timestamp") if i > 0 else None
            entries.append(PresenceTrackedEntry(entry.get("status"),
                                               entry.get("timestamp"), until))
        if request_id is not None:
            self._last_applied_request = request_id
        self.tracked_entries = entries

    def _on_failure(self, _request, result, request_id=None, epoch=None):
        if self._is_current_response(request_id, epoch):
            Logger.error("Presence: Error fetching history (HTTP failure): %s", str(result))

    def _on_error(self, _request, error, request_id=None, epoch=None):
        if self._is_current_response(request_id, epoch):
            Logger.error("Presence: Error fetching history (network error): %s", str(error))


class PresenceChangeHandler(PresencePublisher):
    """Fan out each explicit action once; observations never cause new writes."""

    publishers = ListProperty()
    requested_status = StringProperty(None, allownone=True)
    requested_event = ObjectProperty(None, allownone=True)
    confirmed_event = ObjectProperty(None, allownone=True)
    failed_event = ObjectProperty(None, allownone=True)
    post_pending = BooleanProperty(False)
    observation_epoch = NumericProperty(0)
    history_trigger = ObjectProperty(None, allownone=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._next_request_id = 0

    def post_status(self, status, _message=None):
        self._next_request_id += 1
        request_id = self._next_request_id
        self.observation_epoch += 1
        self.post_pending = True
        self.requested_status = status
        self.requested_event = (request_id, status)
        for publisher in self.publishers:
            publisher.post_status(status, request_id=request_id)

    def confirm_post(self, request_id, response):
        if request_id != self._next_request_id:
            return
        if response.get("status") != self.requested_status:
            self.fail_post(request_id)
            return
        self.confirmed_event = (request_id, response["status"], response["timestamp"])
        self._finish_request()

    def fail_post(self, request_id):
        if request_id != self._next_request_id:
            return
        self.failed_event = request_id
        self._finish_request()

    def _finish_request(self):
        self.observation_epoch += 1
        self.post_pending = False
        self.requested_status = None
        self.trigger_retrieval()
        if self.history_trigger:
            Clock.schedule_once(lambda dt: self.history_trigger())
