"""InfluxDB connection widget"""

import threading
from datetime import datetime, timezone
from typing import Callable, Optional

from dateutil.parser import isoparse
from influxdb_client import InfluxDBClient
from influxdb_client.client.exceptions import InfluxDBError
import requests

from kivy import Logger
from kivy.clock import Clock
from kivy.lang import Builder
from kivy.properties import DictProperty

from tray_icon import TrayIcon


SUPPORTED_INFLUXDB_VERSIONS = (2, 3)
DEFAULT_INFLUXDB_VERSION = 2
DEFAULT_REQUEST_TIMEOUT = 10  # seconds


def _normalize_version(raw_version) -> int:
    """Validate and normalize an explicit InfluxDB backend version."""
    if raw_version is None:
        return DEFAULT_INFLUXDB_VERSION
    if isinstance(raw_version, bool):
        raise ValueError(f"Unsupported InfluxDB version: {raw_version!r}")
    if isinstance(raw_version, int) and raw_version in SUPPORTED_INFLUXDB_VERSIONS:
        return raw_version
    if isinstance(raw_version, str):
        stripped = raw_version.strip()
        if stripped in ("2", "3"):
            return int(stripped)
    raise ValueError(f"Unsupported InfluxDB version: {raw_version!r}")


def _quote_sql_identifier(identifier: str) -> str:
    """Quote a SQL identifier using standard double quotes."""
    escaped = str(identifier).replace('"', '""')
    return f'"{escaped}"'


def _to_unix_timestamp(value) -> float:
    """Convert a datetime, ISO-8601 string, or numeric epoch value to Unix seconds."""
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        dt = isoparse(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    raise ValueError(f"Unsupported timestamp value: {value!r}")


def build_power_flux_query(bucket, measurement, field, n_bars, bar_duration,
                           n_buffer):
    """Build the Flux query string for power history data.

    :param bucket: InfluxDB bucket name.
    :param measurement: InfluxDB measurement name.
    :param field: InfluxDB field name holding cumulative energy values.
    :param n_bars: Number of bars to cover.
    :param bar_duration: Duration of each bar in seconds (int or numeric string).
    :param n_buffer: Extra bars to fetch beyond *n_bars* for boundary accuracy.
    :return: Flux query string.
    """
    time_range = (n_bars + n_buffer) * int(bar_duration)
    lines = [
        f'from(bucket: "{bucket}")',
        f'  |> range(start: -{time_range}s)',
        f'  |> filter(fn: (r) => r._measurement == "{measurement}")',
        f'  |> filter(fn: (r) => r._field == "{field}")',
        f'  |> sort(columns: ["_time"])',
    ]
    return '\n'.join(lines)


def build_power_sql_query(measurement, field, n_bars, bar_duration, n_buffer):
    """Build the InfluxDB 3 SQL query string for power history data.

    :param measurement: InfluxDB measurement/table name.
    :param field: InfluxDB field/column name holding cumulative energy values.
    :param n_bars: Number of bars to cover.
    :param bar_duration: Duration of each bar in seconds (int or numeric string).
    :param n_buffer: Extra bars to fetch beyond *n_bars* for boundary accuracy.
    :return: SQL query string.
    """
    time_range = (n_bars + n_buffer) * int(bar_duration)
    quoted_field = _quote_sql_identifier(field)
    quoted_measurement = _quote_sql_identifier(measurement)
    lines = [
        f'SELECT "time", {quoted_field}',
        f'FROM {quoted_measurement}',
        f"WHERE \"time\" >= now() - INTERVAL '{time_range} seconds'",
        'ORDER BY "time" ASC',
    ]
    return '\n'.join(lines)


def normalize_flux_tables(tables) -> list:
    """Normalize InfluxDB 2 FluxTable results into sorted (timestamp, value) pairs."""
    points = []
    for table in tables:
        for record in table.records:
            t = record.get_time()
            v = record.get_value()
            if t is not None and v is not None:
                points.append((_to_unix_timestamp(t), float(v)))
    points.sort(key=lambda p: p[0])
    return points


def normalize_sql_rows(rows, field: str) -> list:
    """Normalize InfluxDB 3 SQL JSON rows into sorted (timestamp, value) pairs."""
    points = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        t = row.get("time")
        v = row.get(field)
        if t is not None and v is not None:
            points.append((_to_unix_timestamp(t), float(v)))
    points.sort(key=lambda p: p[0])
    return points


class InfluxDbConfiguration(object):
    """Configuration for InfluxDB 2.x and 3.x access"""

    @staticmethod
    def from_json_cfg(config: Optional[dict]):
        if config is None:
            return None

        cfg = config.get("influxdb", None)
        if cfg is None:
            return None

        version = _normalize_version(cfg.get("version", DEFAULT_INFLUXDB_VERSION))

        url = cfg.get("url", None)
        if not url:
            raise ValueError("InfluxDB URL must be provided!")

        token = cfg.get("token", None)
        if not token:
            raise ValueError("InfluxDB token must be provided!")

        org = cfg.get("org", None)
        bucket = cfg.get("bucket", None)
        database = cfg.get("database", None)

        return InfluxDbConfiguration(
            url=url,
            token=token,
            org=org,
            bucket=bucket,
            version=version,
            database=database,
        )

    def __init__(self, url: str, token: str, org: Optional[str] = None,
                 bucket: Optional[str] = None,
                 version: int = DEFAULT_INFLUXDB_VERSION,
                 database: Optional[str] = None):
        version = _normalize_version(version)
        if not url:
            raise ValueError("InfluxDB URL must be provided!")
        if not token:
            raise ValueError("InfluxDB token must be provided!")
        if version == 2 and not org:
            raise ValueError("InfluxDB org must be provided!")
        if version == 3 and not database:
            raise ValueError("InfluxDB database must be provided!")

        self._url = url
        self._token = token
        self._org = org
        self._bucket = bucket
        self._version = version
        self._database = database

    def url(self) -> str:
        return self._url

    def token(self) -> str:
        return self._token

    def org(self) -> Optional[str]:
        return self._org

    def bucket(self) -> Optional[str]:
        return self._bucket

    def version(self) -> int:
        return self._version

    def database(self) -> Optional[str]:
        return self._database


class _Colors:
    COLOR_GREY = [77 / 256, 77 / 256, 76 / 256, 1]
    COLOR_GREEN = [0 / 256, 163 / 256, 86 / 256, 1]
    COLOR_RED = [228 / 256, 5 / 256, 41 / 256, 1]


HEALTH_CHECK_INTERVAL = 60  # seconds between periodic health re-checks


class InfluxDbConnector(object):
    """Manages the InfluxDB client lifecycle and executes Flux or SQL queries"""

    def __init__(self, cfg: InfluxDbConfiguration):
        if cfg is None:
            raise ValueError("Configuration must be provided!")
        self._cfg = cfg
        self._client = None
        self._session = None
        self._tray_icon = None
        self._health_event = None

    def version(self) -> int:
        return self._cfg.version()

    def setup(self):
        """Open the client and verify connectivity"""
        if self._cfg.version() == 3:
            self._session = requests.Session()
        else:
            self._client = InfluxDBClient(
                url=self._cfg.url(),
                token=self._cfg.token(),
                org=self._cfg.org()
            )
        self._check_health()
        self._health_event = Clock.schedule_interval(
            lambda dt: self._check_health(), HEALTH_CHECK_INTERVAL
        )

    def teardown(self):
        """Close the client"""
        if self._health_event is not None:
            self._health_event.cancel()
            self._health_event = None
        closed_any = False
        if self._client is not None:
            closed_any = True
            try:
                self._client.close()
            except Exception as e:
                Logger.warning("InfluxDB: Error closing client: %s", str(e))
            self._client = None
        if self._session is not None:
            closed_any = True
            try:
                self._session.close()
            except Exception as e:
                Logger.warning("InfluxDB: Error closing session: %s", str(e))
            self._session = None
        if closed_any:
            self._schedule_icon_color(_Colors.COLOR_GREY)

    def update_tray_icon(self, tray_icon=None):
        if tray_icon:
            self._tray_icon = tray_icon

    def _v3_headers(self) -> dict:
        return {"Authorization": f"Bearer {self._cfg.token()}"}

    def query(self, flux_query: str, callback: Callable[[list], None],
              error_callback: Optional[Callable[[Exception], None]] = None) -> None:
        """Execute a Flux query in a background thread.

        :param flux_query: Flux query string to execute.
        :param callback: Called on the Kivy main thread with a list of FluxTable results.
        :param error_callback: Optional callback called on the Kivy main thread with the exception.
        """
        if self._client is None:
            Logger.warning("InfluxDB: Cannot query, client is not connected.")
            return

        def _run():
            try:
                query_api = self._client.query_api()
                tables = query_api.query(flux_query, org=self._cfg.org())
                self._schedule_icon_color(_Colors.COLOR_GREEN)
                Clock.schedule_once(lambda dt: callback(tables))
            except InfluxDBError as e:
                Logger.error("InfluxDB: Query error: %s", str(e))
                self._schedule_icon_color(_Colors.COLOR_RED)
                if error_callback:
                    Clock.schedule_once(lambda dt, _e=e: error_callback(_e))
            except Exception as e:
                Logger.error("InfluxDB: Unexpected query error: %s", str(e))
                self._schedule_icon_color(_Colors.COLOR_RED)
                if error_callback:
                    Clock.schedule_once(lambda dt, _e=e: error_callback(_e))

        threading.Thread(target=_run, daemon=True).start()

    def query_sql(self, sql_query: str, callback: Callable[[list], None],
                  error_callback: Optional[Callable[[Exception], None]] = None,
                  database: Optional[str] = None) -> None:
        """Execute an InfluxDB 3 SQL query in a background thread.

        :param sql_query: SQL query string to execute.
        :param callback: Called on the Kivy main thread with a list of row dicts.
        :param error_callback: Optional callback called on the Kivy main thread with the exception.
        :param database: Optional database override; defaults to the configured database.
        """
        if self._session is None:
            Logger.warning("InfluxDB: Cannot query SQL, session is not connected.")
            return

        db = database or self._cfg.database()
        if not db:
            Logger.warning("InfluxDB: Cannot query SQL, database is not configured.")
            return

        endpoint = f"{self._cfg.url().rstrip('/')}/api/v3/query_sql"
        payload = {"db": db, "q": sql_query, "format": "json"}
        headers = self._v3_headers()

        def _run():
            try:
                response = self._session.post(
                    endpoint,
                    json=payload,
                    headers=headers,
                    timeout=DEFAULT_REQUEST_TIMEOUT,
                )
                response.raise_for_status()
                rows = response.json()
                self._schedule_icon_color(_Colors.COLOR_GREEN)
                Clock.schedule_once(lambda dt: callback(rows))
            except Exception as e:
                Logger.error("InfluxDB: SQL query error: %s", str(e))
                self._schedule_icon_color(_Colors.COLOR_RED)
                if error_callback:
                    Clock.schedule_once(lambda dt, _e=e: error_callback(_e))

        threading.Thread(target=_run, daemon=True).start()

    def query_power_history(self, bucket: Optional[str], measurement: str,
                            field: str, n_bars: int, bar_duration,
                            n_buffer: int,
                            callback: Callable[[list], None],
                            error_callback: Optional[Callable[[Exception], None]] = None,
                            database: Optional[str] = None) -> None:
        """Query power history using the configured InfluxDB backend version.

        Delivers normalized, sorted ``(unix_timestamp, float_value)`` pairs to
        *callback* on the Kivy main thread.
        """
        if self._cfg.version() == 3:
            db = database or self._cfg.database() or bucket
            if not db:
                Logger.warning("InfluxDB: 'database' must be configured for InfluxDB 3 power history queries.")
                return
            sql_query = build_power_sql_query(
                measurement, field, n_bars, bar_duration, n_buffer
            )
            self.query_sql(
                sql_query,
                lambda rows: callback(normalize_sql_rows(rows, field)),
                error_callback,
                database=db,
            )
        else:
            if not bucket:
                Logger.warning("InfluxDB: 'bucket' must be configured for InfluxDB 2 power history queries.")
                return
            flux_query = build_power_flux_query(
                bucket, measurement, field, n_bars, bar_duration, n_buffer
            )
            self.query(
                flux_query,
                lambda tables: callback(normalize_flux_tables(tables)),
                error_callback,
            )

    def _check_health(self):
        if self._cfg.version() == 3:
            endpoint = f"{self._cfg.url().rstrip('/')}/health"
            headers = self._v3_headers()

            def _run_v3():
                try:
                    response = self._session.get(
                        endpoint, headers=headers, timeout=DEFAULT_REQUEST_TIMEOUT
                    )
                    response.raise_for_status()
                    status = None
                    try:
                        body = response.json()
                        if isinstance(body, dict):
                            status = body.get("status")
                    except ValueError:
                        status = response.text.strip()
                    if status is None or str(status).lower() in ("pass", "ok"):
                        Logger.info("InfluxDB: Connected to %s (v3 health OK)", self._cfg.url())
                        self._schedule_icon_color(_Colors.COLOR_GREEN)
                    else:
                        Logger.warning("InfluxDB: Health check returned status: %s", status)
                        self._schedule_icon_color(_Colors.COLOR_RED)
                except Exception as e:
                    Logger.error("InfluxDB: Health check failed: %s", str(e))
                    self._schedule_icon_color(_Colors.COLOR_RED)

            threading.Thread(target=_run_v3, daemon=True).start()
            return

        def _run():
            try:
                health = self._client.health()
                if health.status == "pass":
                    Logger.info("InfluxDB: Connected to %s (status: %s)", self._cfg.url(), health.status)
                    self._schedule_icon_color(_Colors.COLOR_GREEN)
                else:
                    Logger.warning("InfluxDB: Health check returned status: %s", health.status)
                    self._schedule_icon_color(_Colors.COLOR_RED)
            except Exception as e:
                Logger.error("InfluxDB: Health check failed: %s", str(e))
                self._schedule_icon_color(_Colors.COLOR_RED)

        threading.Thread(target=_run, daemon=True).start()

    def _schedule_icon_color(self, color):
        if self._tray_icon:
            Clock.schedule_once(lambda dt: self._tray_icon.setter('icon_color')(self._tray_icon, color))


Builder.load_string("""
<InfluxDbWidget>:
    label: 'Influx'
    icon: 'assets/influxdb_icon_64px.png'
""")


class InfluxDbWidget(TrayIcon):
    """InfluxDB widget that manages the connector lifecycle and reacts to configuration changes"""

    conf = DictProperty(None, allownone=True)

    def __init__(self, **kwargs):
        self._connector = None

        super(InfluxDbWidget, self).__init__(**kwargs)

        self.bind(conf=self._on_conf)

    def query(self, flux_query: str, callback: Callable[[list], None],
              error_callback: Optional[Callable[[Exception], None]] = None) -> None:
        """Execute a Flux query against the configured InfluxDB instance.

        Results are delivered to *callback* on the Kivy main thread as a list
        of FluxTable objects.  If the connector is not yet available (no
        configuration, or configuration error), a warning is logged and no
        callback is invoked.

        :param flux_query: Flux query string.
        :param callback: Called with query results on the main thread.
        :param error_callback: Optional; called with the exception on the main thread.
        """
        if self._connector is None:
            Logger.warning("InfluxDB: No active connector, query skipped.")
            return
        self._connector.query(flux_query, callback, error_callback)

    def query_power_history(self, bucket: Optional[str], measurement: str,
                            field: str, n_bars: int, bar_duration,
                            n_buffer: int,
                            callback: Callable[[list], None],
                            error_callback: Optional[Callable[[Exception], None]] = None,
                            database: Optional[str] = None) -> None:
        """Query power history through the active InfluxDB connector.

        Results are delivered to *callback* on the Kivy main thread as sorted
        ``(unix_timestamp, float_value)`` pairs regardless of backend version.
        """
        if self._connector is None:
            Logger.warning("InfluxDB: No active connector, query skipped.")
            return
        self._connector.query_power_history(
            bucket,
            measurement,
            field,
            n_bars,
            bar_duration,
            n_buffer,
            callback,
            error_callback,
            database=database,
        )

    def teardown(self):
        """Stop the InfluxDB connector if active"""
        if self._connector is not None:
            self._connector.teardown()
            self._connector = None

    def _on_conf(self, _instance, conf):
        if self._connector is not None:
            self._connector.teardown()
            self._connector = None

        if not conf:
            self.icon_color = _Colors.COLOR_GREY
            return

        try:
            cfg = {"influxdb": conf}
            influx_cfg = InfluxDbConfiguration.from_json_cfg(cfg)

            if influx_cfg is None:
                Logger.warning("InfluxDB: Missing configuration, not connecting.")
                self.icon_color = _Colors.COLOR_GREY
                return

            connector = InfluxDbConnector(influx_cfg)
            connector.update_tray_icon(self)
            connector.setup()
            self._connector = connector

        except ValueError as e:
            Logger.error("InfluxDB: Configuration error: %s", str(e))
            self.icon_color = _Colors.COLOR_RED
