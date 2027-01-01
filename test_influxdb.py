""" Pytest tests for the influxdb module """

from datetime import datetime, timezone
import threading
import pytest

from influxdb import (
    InfluxDbConfiguration,
    InfluxDbConnector,
    HEALTH_CHECK_INTERVAL,
    build_power_flux_query,
    build_power_sql_query,
    normalize_flux_tables,
    normalize_sql_rows,
)


class TestInfluxDbConfiguration:
    def test_no_config(self):
        assert InfluxDbConfiguration.from_json_cfg(None) is None

    def test_empty_config(self):
        assert InfluxDbConfiguration.from_json_cfg(dict()) is None

    def test_no_url(self):
        cfg = {
            "influxdb": {}
        }
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration.from_json_cfg(cfg)
        assert "URL must be provided" in str(e.value)

    def test_no_token(self):
        cfg = {
            "influxdb": {
                "url": "http://localhost:8086"
            }
        }
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration.from_json_cfg(cfg)
        assert "token must be provided" in str(e.value)

    def test_no_org(self):
        cfg = {
            "influxdb": {
                "url": "http://localhost:8086",
                "token": "mytoken"
            }
        }
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration.from_json_cfg(cfg)
        assert "org must be provided" in str(e.value)

    def test_required_fields_no_bucket(self):
        cfg = {
            "influxdb": {
                "url": "http://localhost:8086",
                "token": "mytoken",
                "org": "myorg"
            }
        }
        influx_cfg = InfluxDbConfiguration.from_json_cfg(cfg)

        assert influx_cfg.url() == "http://localhost:8086"
        assert influx_cfg.token() == "mytoken"
        assert influx_cfg.org() == "myorg"
        assert influx_cfg.bucket() is None

    def test_all_fields(self):
        cfg = {
            "influxdb": {
                "url": "http://influx.example.com:8086",
                "token": "secret-token",
                "org": "myorg",
                "bucket": "mybucket"
            }
        }
        influx_cfg = InfluxDbConfiguration.from_json_cfg(cfg)

        assert influx_cfg.url() == "http://influx.example.com:8086"
        assert influx_cfg.token() == "secret-token"
        assert influx_cfg.org() == "myorg"
        assert influx_cfg.bucket() == "mybucket"

    def test_direct_construction_missing_url(self):
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration(url=None, token="t", org="o")
        assert "URL must be provided" in str(e.value)

    def test_direct_construction_missing_token(self):
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration(url="http://localhost:8086", token=None, org="o")
        assert "token must be provided" in str(e.value)

    def test_direct_construction_missing_org(self):
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration(url="http://localhost:8086", token="t", org=None)
        assert "org must be provided" in str(e.value)

    def test_default_version_is_2(self):
        influx_cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        assert influx_cfg.version() == 2
        assert influx_cfg.database() is None

    def test_v3_config_from_json_requires_database_not_org(self):
        cfg = {
            "influxdb": {
                "version": 3,
                "url": "http://localhost:8181",
                "token": "v3-token",
                "database": "home_power",
            }
        }
        influx_cfg = InfluxDbConfiguration.from_json_cfg(cfg)
        assert influx_cfg.version() == 3
        assert influx_cfg.url() == "http://localhost:8181"
        assert influx_cfg.token() == "v3-token"
        assert influx_cfg.org() is None
        assert influx_cfg.database() == "home_power"

    def test_v3_config_accepts_string_version(self):
        cfg = {
            "influxdb": {
                "version": "3",
                "url": "http://localhost:8181",
                "token": "v3-token",
                "database": "home_power",
            }
        }
        influx_cfg = InfluxDbConfiguration.from_json_cfg(cfg)
        assert influx_cfg.version() == 3

    def test_v3_config_missing_database_raises(self):
        cfg = {
            "influxdb": {
                "version": 3,
                "url": "http://localhost:8181",
                "token": "v3-token",
            }
        }
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration.from_json_cfg(cfg)
        assert "database must be provided" in str(e.value)

    def test_unsupported_version_raises(self):
        cfg = {
            "influxdb": {
                "version": 4,
                "url": "http://localhost:8181",
                "token": "t",
                "database": "db",
            }
        }
        with pytest.raises(ValueError) as e:
            InfluxDbConfiguration.from_json_cfg(cfg)
        assert "Unsupported InfluxDB version" in str(e.value)


# ---------------------------------------------------------------------------
# Helpers for InfluxDbConnector tests
# ---------------------------------------------------------------------------

class _MockClockEvent:
    """Minimal stand-in for a Kivy Clock interval event handle."""

    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _MockClock:
    """Captures scheduled Clock calls without running them."""

    def __init__(self):
        self.once_calls = []       # list of (callback, delay, event)
        self.interval_calls = []   # list of (callback, interval)
        self._interval_event = _MockClockEvent()

    def schedule_once(self, callback, delay=0):
        event = _MockClockEvent()
        self.once_calls.append((callback, delay, event))
        return event

    def schedule_interval(self, callback, interval):
        self.interval_calls.append((callback, interval))
        return self._interval_event


class _FakeHealth:
    def __init__(self, status="pass"):
        self.status = status


class _FakeQueryApi:
    def __init__(self, tables=None, error=None):
        self._tables = tables or []
        self._error = error

    def query(self, flux_query, org=None):
        if self._error is not None:
            raise self._error
        return self._tables


class _FakeInfluxDBClient:
    def __init__(self, health_status="pass", query_error=None, query_tables=None):
        self._health_status = health_status
        self._query_error = query_error
        self._query_tables = query_tables or []
        self.closed = False

    def health(self):
        return _FakeHealth(self._health_status)

    def query_api(self):
        return _FakeQueryApi(tables=self._query_tables, error=self._query_error)

    def close(self):
        self.closed = True


class _FakeTrayIcon:
    def __init__(self):
        self.icon_color = None

    def setter(self, prop):
        def _set(_instance, value):
            setattr(self, prop, value)
        return _set


def _join_daemon_threads(timeout=2):
    """Wait for all non-main daemon threads to finish."""
    for t in threading.enumerate():
        if t.daemon and t is not threading.main_thread():
            t.join(timeout=timeout)


class TestInfluxDbConnectorSetup:
    def test_setup_schedules_periodic_health_check(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)
        monkeypatch.setattr(
            influxdb_module, "InfluxDBClient",
            lambda **kwargs: _FakeInfluxDBClient()
        )

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector.setup()
        _join_daemon_threads()

        assert len(mock_clock.interval_calls) == 1
        _callback, interval = mock_clock.interval_calls[0]
        assert interval == HEALTH_CHECK_INTERVAL

    def test_setup_stores_health_event(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)
        monkeypatch.setattr(
            influxdb_module, "InfluxDBClient",
            lambda **kwargs: _FakeInfluxDBClient()
        )

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector.setup()

        assert connector._health_event is mock_clock._interval_event


class TestInfluxDbConnectorTeardown:
    def test_teardown_cancels_health_event(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)
        monkeypatch.setattr(
            influxdb_module, "InfluxDBClient",
            lambda **kwargs: _FakeInfluxDBClient()
        )

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector.setup()

        health_event = mock_clock._interval_event
        assert not health_event.cancelled

        connector.teardown()

        assert health_event.cancelled
        assert connector._health_event is None

    def test_teardown_clears_health_event_when_client_close_raises(self, monkeypatch):
        """After teardown, _health_event is None even if client.close() raises."""
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        class _ErrorClient(_FakeInfluxDBClient):
            def close(self):
                raise RuntimeError("close error")

        monkeypatch.setattr(
            influxdb_module, "InfluxDBClient",
            lambda **kwargs: _ErrorClient()
        )

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector.setup()
        connector.teardown()  # must not raise

        assert connector._health_event is None


class TestInfluxDbConnectorQueryIconUpdate:
    """Verify that a successful query sets the icon green and a failed query sets it red."""

    def _run_query_and_collect_threads(self, connector):
        """Start a query and return the spawned background thread."""
        spawned = []
        orig_start = threading.Thread.start

        def patched_start(self_thread):
            orig_start(self_thread)
            spawned.append(self_thread)

        threading.Thread.start = patched_start
        try:
            connector.query(
                "from(bucket:\"b\") |> range(start: -1h)",
                callback=lambda tables: None
            )
        finally:
            threading.Thread.start = orig_start

        for t in spawned:
            t.join(timeout=5)

    def _fire_clock_once_calls(self, mock_clock):
        for cb, _delay, _evt in mock_clock.once_calls:
            cb(0)

    def test_successful_query_schedules_green_icon(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector._client = _FakeInfluxDBClient(query_tables=[])
        tray = _FakeTrayIcon()
        connector._tray_icon = tray

        self._run_query_and_collect_threads(connector)
        self._fire_clock_once_calls(mock_clock)

        assert tray.icon_color == influxdb_module._Colors.COLOR_GREEN

    def test_influxdb_error_query_schedules_red_icon(self, monkeypatch):
        import influxdb as influxdb_module
        from influxdb_client.client.exceptions import InfluxDBError

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector._client = _FakeInfluxDBClient(query_error=InfluxDBError(response=None))
        tray = _FakeTrayIcon()
        connector._tray_icon = tray

        self._run_query_and_collect_threads(connector)
        self._fire_clock_once_calls(mock_clock)

        assert tray.icon_color == influxdb_module._Colors.COLOR_RED

    def test_generic_error_query_schedules_red_icon(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        connector._client = _FakeInfluxDBClient(query_error=RuntimeError("network error"))
        tray = _FakeTrayIcon()
        connector._tray_icon = tray

        self._run_query_and_collect_threads(connector)
        self._fire_clock_once_calls(mock_clock)

        assert tray.icon_color == influxdb_module._Colors.COLOR_RED

    def test_influxdb_error_callback_receives_exception(self, monkeypatch):
        """error_callback must be called with the exception (no NameError)."""
        import influxdb as influxdb_module
        from influxdb_client.client.exceptions import InfluxDBError

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        err = InfluxDBError(response=None)
        connector._client = _FakeInfluxDBClient(query_error=err)

        received = []
        self._run_query_and_collect_threads_with_error_cb(
            connector, lambda e: received.append(e))
        self._fire_clock_once_calls(mock_clock)

        assert len(received) == 1
        assert received[0] is err

    def test_generic_error_callback_receives_exception(self, monkeypatch):
        """error_callback must be called with a generic exception (no NameError)."""
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="o")
        connector = InfluxDbConnector(cfg)
        err = ConnectionResetError(104, "Connection reset by peer")
        connector._client = _FakeInfluxDBClient(query_error=err)

        received = []
        self._run_query_and_collect_threads_with_error_cb(
            connector, lambda e: received.append(e))
        self._fire_clock_once_calls(mock_clock)

        assert len(received) == 1
        assert received[0] is err

    def _run_query_and_collect_threads_with_error_cb(self, connector, error_callback):
        """Like _run_query_and_collect_threads but passes an error_callback."""
        spawned = []
        orig_start = threading.Thread.start

        def patched_start(self_thread):
            orig_start(self_thread)
            spawned.append(self_thread)

        threading.Thread.start = patched_start
        try:
            connector.query(
                "from(bucket:\"b\") |> range(start: -1h)",
                callback=lambda tables: None,
                error_callback=error_callback,
            )
        finally:
            threading.Thread.start = orig_start

        for t in spawned:
            t.join(timeout=5)


class _FakeFluxRecord:
    def __init__(self, t, v):
        self._t = t
        self._v = v

    def get_time(self):
        return self._t

    def get_value(self):
        return self._v


class _FakeFluxTable:
    def __init__(self, records):
        self.records = records


class _FakeHttpResponse:
    def __init__(self, json_data=None, text="", status_error=None):
        self._json_data = json_data
        self.text = text
        self._status_error = status_error

    def raise_for_status(self):
        if self._status_error is not None:
            raise self._status_error

    def json(self):
        if self._json_data is None:
            raise ValueError("No JSON body")
        return self._json_data


class _FakeSession:
    def __init__(self, post_response=None, get_response=None):
        self._post_response = post_response
        self._get_response = get_response
        self.post_calls = []
        self.get_calls = []
        self.closed = False

    def post(self, url, json=None, headers=None, timeout=None):
        self.post_calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return self._post_response

    def get(self, url, headers=None, timeout=None):
        self.get_calls.append({"url": url, "headers": headers, "timeout": timeout})
        return self._get_response

    def close(self):
        self.closed = True


class TestPowerHistoryQueriesAndNormalization:
    def test_build_power_sql_query_structure(self):
        q = build_power_sql_query("power_data", "total_wmin", 10, 300, 2)
        lines = q.splitlines()
        assert lines[0] == 'SELECT "time", "total_wmin"'
        assert lines[1] == 'FROM "power_data"'
        assert lines[2] == "WHERE \"time\" >= now() - INTERVAL '3600 seconds'"
        assert lines[3] == 'ORDER BY "time" ASC'

    def test_build_power_sql_query_escapes_identifiers(self):
        q = build_power_sql_query('my"table', 'my"field', 1, "60", 0)
        assert 'SELECT "time", "my""field"' in q
        assert 'FROM "my""table"' in q
        assert "INTERVAL '60 seconds'" in q

    def test_normalize_flux_tables_matches_sql_rows(self):
        t1 = datetime(2026, 9, 14, 12, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 9, 14, 12, 5, 0, tzinfo=timezone.utc)
        flux_tables = [
            _FakeFluxTable([
                _FakeFluxRecord(t2, 200),
                _FakeFluxRecord(None, 999),
                _FakeFluxRecord(t1, None),
                _FakeFluxRecord(t1, 100),
            ])
        ]
        sql_rows = [
            {"time": "2026-09-14T12:05:00Z", "energy": 200},
            {"time": None, "energy": 999},
            {"time": "2026-09-14T12:00:00", "energy": None},
            {"time": "2026-09-14T12:00:00", "energy": 100},
        ]
        assert normalize_flux_tables(flux_tables) == normalize_sql_rows(sql_rows, "energy")
        assert normalize_sql_rows(sql_rows, "energy") == [
            (t1.timestamp(), 100.0),
            (t2.timestamp(), 200.0),
        ]


class TestInfluxDbV3Connector:
    def _run_and_flush(self, mock_clock, fn):
        spawned = []
        orig_start = threading.Thread.start

        def patched_start(self_thread):
            orig_start(self_thread)
            spawned.append(self_thread)

        threading.Thread.start = patched_start
        try:
            fn()
        finally:
            threading.Thread.start = orig_start

        for t in spawned:
            t.join(timeout=5)
        for cb, _delay, _evt in mock_clock.once_calls:
            cb(0)

    def test_v3_setup_uses_session_and_health_endpoint(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        fake_session = _FakeSession(get_response=_FakeHttpResponse(text="OK"))
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)
        monkeypatch.setattr(influxdb_module.requests, "Session", lambda: fake_session)

        def fail_v2_client(**kwargs):
            raise AssertionError("InfluxDBClient must not be instantiated for v3")

        monkeypatch.setattr(influxdb_module, "InfluxDBClient", fail_v2_client)

        cfg = InfluxDbConfiguration(
            url="http://localhost:8181/",
            token="v3-secret",
            version=3,
            database="powerdb",
        )
        connector = InfluxDbConnector(cfg)
        tray = _FakeTrayIcon()
        connector.update_tray_icon(tray)

        self._run_and_flush(mock_clock, connector.setup)

        assert len(fake_session.get_calls) == 1
        assert fake_session.get_calls[0]["url"] == "http://localhost:8181/health"
        assert fake_session.get_calls[0]["headers"] == {"Authorization": "Bearer v3-secret"}
        assert tray.icon_color == influxdb_module._Colors.COLOR_GREEN

        connector.teardown()
        assert fake_session.closed

    def test_v3_query_power_history_executes_sql_and_normalizes(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        rows = [
            {"time": "2026-09-14T12:00:00Z", "wmin": 100.0},
            {"time": "2026-09-14T12:05:00Z", "wmin": 250.0},
        ]
        fake_session = _FakeSession(post_response=_FakeHttpResponse(json_data=rows))
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(
            url="http://localhost:8181",
            token="v3-secret",
            version=3,
            database="powerdb",
        )
        connector = InfluxDbConnector(cfg)
        connector._session = fake_session
        tray = _FakeTrayIcon()
        connector.update_tray_icon(tray)

        received = []
        self._run_and_flush(
            mock_clock,
            lambda: connector.query_power_history(
                bucket=None,
                measurement="shelly",
                field="wmin",
                n_bars=10,
                bar_duration=300,
                n_buffer=2,
                callback=received.append,
            ),
        )

        assert len(fake_session.post_calls) == 1
        call = fake_session.post_calls[0]
        assert call["url"] == "http://localhost:8181/api/v3/query_sql"
        assert call["headers"] == {"Authorization": "Bearer v3-secret"}
        assert call["json"]["db"] == "powerdb"
        assert call["json"]["format"] == "json"
        assert call["json"]["q"] == build_power_sql_query("shelly", "wmin", 10, 300, 2)
        assert tray.icon_color == influxdb_module._Colors.COLOR_GREEN
        assert len(received) == 1
        assert received[0] == normalize_sql_rows(rows, "wmin")

    def test_v2_query_power_history_executes_flux_and_normalizes(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        t1 = datetime(2026, 9, 14, 12, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 9, 14, 12, 5, 0, tzinfo=timezone.utc)
        tables = [_FakeFluxTable([_FakeFluxRecord(t1, 100.0), _FakeFluxRecord(t2, 250.0)])]
        captured_queries = []

        class _CapturingQueryApi:
            def query(self, flux_query, org=None):
                captured_queries.append((flux_query, org))
                return tables

        class _CapturingClient(_FakeInfluxDBClient):
            def query_api(self):
                return _CapturingQueryApi()

        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)
        cfg = InfluxDbConfiguration(url="http://localhost:8086", token="t", org="myorg", bucket="mybucket")
        connector = InfluxDbConnector(cfg)
        connector._client = _CapturingClient()

        received = []
        self._run_and_flush(
            mock_clock,
            lambda: connector.query_power_history(
                bucket="mybucket",
                measurement="shelly",
                field="wmin",
                n_bars=10,
                bar_duration=300,
                n_buffer=2,
                callback=received.append,
            ),
        )

        assert len(captured_queries) == 1
        flux_query, org = captured_queries[0]
        assert org == "myorg"
        assert flux_query == build_power_flux_query("mybucket", "shelly", "wmin", 10, 300, 2)
        assert received == [[(t1.timestamp(), 100.0), (t2.timestamp(), 250.0)]]

    def test_v3_sql_error_sets_red_icon_and_invokes_error_callback(self, monkeypatch):
        import influxdb as influxdb_module

        mock_clock = _MockClock()
        err = RuntimeError("SQL endpoint failed")
        fake_session = _FakeSession(post_response=_FakeHttpResponse(status_error=err))
        monkeypatch.setattr(influxdb_module, "Clock", mock_clock)

        cfg = InfluxDbConfiguration(
            url="http://localhost:8181",
            token="v3-secret",
            version=3,
            database="powerdb",
        )
        connector = InfluxDbConnector(cfg)
        connector._session = fake_session
        tray = _FakeTrayIcon()
        connector.update_tray_icon(tray)

        errors = []
        self._run_and_flush(
            mock_clock,
            lambda: connector.query_sql("SELECT 1", callback=lambda r: None, error_callback=errors.append),
        )

        assert tray.icon_color == influxdb_module._Colors.COLOR_RED
        assert errors == [err]
