"""Push-based weather station observation coordinator."""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    ACCEPTED_PAYLOAD_KEYS,
    ATTR_LAST_PUSH,
    ATTR_PUSHED_AT,
    NON_SENSOR_REQUEST_FIELDS,
    RECENT_LIGHTNING_WINDOW,
    RECENT_PRECIPITATION_WINDOW,
    REQUEST_FIELD_DATEUTC,
    STATION_STALE_AFTER,
)

_LOGGER = logging.getLogger(__name__)
PRESSURE_TREND_WINDOW = timedelta(hours=3)
PRESSURE_TREND_STEADY_THRESHOLD = 0.03


def normalize_station_id(value: str | None) -> str:
    return (value or "").strip().upper()


class SainlogicWeatherStationCoordinator(DataUpdateCoordinator[dict[str, Any] | None]):
    """Hold the newest accepted push and expire it without polling."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{entry.title} weather station",
            always_update=True,
        )
        self.entry = entry
        self.station_name = entry.data[CONF_NAME]
        self.station_id = normalize_station_id(entry.unique_id or entry.entry_id)
        self._pressure_history: list[tuple[datetime, float]] = []
        self._cancel_stale_timer: CALLBACK_TYPE | None = None
        self.last_received_at: datetime | None = None
        self._last_rain_increment: datetime | None = None
        self._last_hail_increment: datetime | None = None
        self._last_lightning_increment: datetime | None = None

    @property
    def has_fresh_data(self) -> bool:
        """Return whether any observation has been received and is still current."""
        return self.last_update_success and self.data is not None and self.last_received_at is not None

    @property
    def is_raining(self) -> bool:
        """Use a reported rain rate when present; otherwise recent accumulation changes."""
        if not self.has_fresh_data:
            return False
        data = self.data or {}
        rate = data.get("rainratein")
        if isinstance(rate, (int, float)):
            return rate > 0
        return self._is_recent(self._last_rain_increment, RECENT_PRECIPITATION_WINDOW)

    @property
    def is_hailing(self) -> bool:
        if not self.has_fresh_data:
            return False
        data = self.data or {}
        rate = data.get("hailratein")
        if isinstance(rate, (int, float)):
            return rate > 0
        return self._is_recent(self._last_hail_increment, RECENT_PRECIPITATION_WINDOW)

    @property
    def has_recent_lightning(self) -> bool:
        return self.has_fresh_data and self._is_recent(
            self._last_lightning_increment, RECENT_LIGHTNING_WINDOW
        )

    @staticmethod
    def _is_recent(timestamp: datetime | None, window: timedelta) -> bool:
        return timestamp is not None and dt_util.utcnow() - timestamp <= window

    @callback
    def async_push_update(
        self,
        query: dict[str, str],
        station_timestamp: datetime | None = None,
    ) -> None:
        """Accept one validated upload and notify all entities."""
        received_at = dt_util.utcnow()
        observation_time = station_timestamp or coerce_station_timestamp(
            query.get(REQUEST_FIELD_DATEUTC)
        )
        previous = self.data or {}
        payload = dict(previous)
        # Instantaneous rates must not survive an upload that omits them.
        payload.pop("rainratein", None)
        payload.pop("hailratein", None)
        updates: dict[str, float] = {}

        for key, raw_value in query.items():
            if key in NON_SENSOR_REQUEST_FIELDS or key == REQUEST_FIELD_DATEUTC:
                continue
            if key not in ACCEPTED_PAYLOAD_KEYS or raw_value is None:
                continue
            parsed = _parse_value(key, raw_value)
            if parsed is not None:
                updates[key] = parsed
                payload[key] = parsed

        self._record_recent_events(previous, updates, received_at)
        payload[REQUEST_FIELD_DATEUTC] = observation_time
        payload[ATTR_PUSHED_AT] = observation_time.isoformat()
        payload[ATTR_LAST_PUSH] = received_at.isoformat()
        self._update_pressure_trend(payload, observation_time, updates)

        self.last_received_at = received_at
        self.async_set_updated_data(payload)
        self._async_reset_stale_timer()

    @callback
    def _record_recent_events(
        self,
        previous: dict[str, Any],
        updates: dict[str, float],
        received_at: datetime,
    ) -> None:
        """Counters cannot by themselves prove that an event is occurring."""
        if "rainratein" in updates:
            self._last_rain_increment = (
                received_at if updates["rainratein"] > 0 else None
            )
        elif _counter_increased(
            previous, updates, ("dailyrainin", "rainin", "hourlyrainin")
        ):
            self._last_rain_increment = received_at

        if "hailratein" in updates:
            self._last_hail_increment = (
                received_at if updates["hailratein"] > 0 else None
            )
        elif _counter_increased(previous, updates, ("hailin",)):
            self._last_hail_increment = received_at

        if _counter_increased(
            previous, updates, ("lightning_day", "lightning_strike_count", "lightning")
        ):
            self._last_lightning_increment = received_at

    @callback
    def _update_pressure_trend(
        self,
        payload: dict[str, Any],
        station_timestamp: datetime,
        updates: dict[str, float],
    ) -> None:
        pressure = updates.get("baromin")
        if pressure is not None:
            self._pressure_history.append((station_timestamp, pressure))

        history_cutoff = station_timestamp - PRESSURE_TREND_WINDOW
        self._pressure_history = [
            item for item in self._pressure_history if item[0] >= history_cutoff
        ]
        if len(self._pressure_history) < 2:
            payload.pop("pressure_change_3h", None)
            payload.pop("pressure_trend", None)
            return

        oldest_timestamp, oldest_pressure = self._pressure_history[0]
        newest_timestamp, newest_pressure = self._pressure_history[-1]
        if newest_timestamp <= oldest_timestamp:
            return

        change = newest_pressure - oldest_pressure
        payload["pressure_change_3h"] = round(change, 2)
        payload["pressure_trend"] = _pressure_trend_label(change)

    @callback
    def _async_reset_stale_timer(self) -> None:
        self.async_shutdown_watchdog()
        self._cancel_stale_timer = async_call_later(
            self.hass, STATION_STALE_AFTER, self._async_mark_stale
        )

    @callback
    def _async_mark_stale(self, _now: datetime) -> None:
        self._cancel_stale_timer = None
        if self.last_update_success:
            self.async_set_update_error(
                UpdateFailed("No station push received within the freshness window")
            )

    @callback
    def async_shutdown_watchdog(self) -> None:
        if self._cancel_stale_timer is not None:
            self._cancel_stale_timer()
            self._cancel_stale_timer = None


def _counter_increased(
    previous: dict[str, Any],
    updates: dict[str, float],
    keys: tuple[str, ...],
) -> bool:
    """Only count positive deltas from explicitly reported counters."""
    for key in keys:
        current = updates.get(key)
        prior = previous.get(key)
        if current is not None and isinstance(prior, (float, int)) and current > prior:
            return True
    return False


def _parse_value(key: str, value: str) -> float | None:
    value = value.strip()
    if not value:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        _LOGGER.debug("Ignoring non-numeric payload value for %s", key)
        return None
    if not math.isfinite(number):
        _LOGGER.debug("Ignoring non-finite payload value for %s", key)
        return None
    return number


def parse_station_timestamp(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    value = value.strip()
    if value.lower() == "now":
        return dt_util.utcnow()

    parsed = dt_util.parse_datetime(value)
    if parsed is not None:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt_util.UTC)
        return dt_util.as_utc(parsed)

    _LOGGER.debug("Unable to parse station timestamp: %s", value)
    return None


def coerce_station_timestamp(value: str | None) -> datetime:
    return parse_station_timestamp(value) or dt_util.utcnow()


def _pressure_trend_label(change: float) -> str:
    if change >= PRESSURE_TREND_STEADY_THRESHOLD:
        return "rising"
    if change <= -PRESSURE_TREND_STEADY_THRESHOLD:
        return "falling"
    return "steady"
