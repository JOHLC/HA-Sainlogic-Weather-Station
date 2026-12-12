"""Weather Underground-compatible HTTP ingest and optional upstream forwarding."""
from __future__ import annotations

import asyncio
from datetime import datetime
from hmac import compare_digest
import logging
import math
from typing import Any

from aiohttp import ClientError, ClientTimeout, web

from homeassistant.components.http.view import HomeAssistantView
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    ACCEPTED_PAYLOAD_KEYS,
    CONF_BAROMETRIC_PRESSURE_OFFSET,
    CONF_FORWARD_TO_WUNDERGROUND,
    CONF_STATION_ID,
    DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    DATA_COORDINATORS,
    DATA_STATION_INDEX,
    DOMAIN,
    INGEST_NAME,
    INGEST_PATH,
    MAX_ACCEPTED_STATION_TIMESTAMP_SKEW,
    NON_SENSOR_REQUEST_FIELDS,
    REQUEST_FIELD_DATEUTC,
    REQUEST_FIELD_PASSWORD,
    REQUEST_FIELD_STATION_ID,
    SUCCESS_BODY,
    WUNDERGROUND_UPDATE_URL,
)
from .coordinator import (
    SainlogicWeatherStationCoordinator,
    normalize_station_id,
    parse_station_timestamp,
)

_LOGGER = logging.getLogger(__name__)
FORWARD_TIMEOUT = ClientTimeout(total=15)
FORWARD_RETRY_DELAY_SECONDS = 2
FORWARD_ATTEMPTS = 2


class WeatherStationUpdateView(HomeAssistantView):
    url = INGEST_PATH
    name = INGEST_NAME
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, **kwargs: Any) -> web.Response:
        station_id = normalize_station_id(request.query.get(REQUEST_FIELD_STATION_ID))
        if not station_id:
            return web.Response(status=400, text="Missing station ID")

        domain_data = self.hass.data.get(DOMAIN, {})
        entry_id = domain_data.get(DATA_STATION_INDEX, {}).get(station_id)
        if entry_id is None:
            _LOGGER.warning("Received weather push for unknown station ID %s", station_id)
            return web.Response(status=401, text="Invalid station credentials")

        coordinator: SainlogicWeatherStationCoordinator | None = domain_data.get(
            DATA_COORDINATORS, {}
        ).get(entry_id)
        if coordinator is None:
            return web.Response(status=503, text="Station coordinator unavailable")

        configured_station_id = normalize_station_id(
            coordinator.entry.data.get(CONF_STATION_ID)
        )
        configured_password = str(coordinator.entry.data.get(CONF_PASSWORD, "")).strip()
        if not configured_station_id or not configured_password:
            _LOGGER.warning("Station %s ingest credentials not configured", station_id)
            return web.Response(status=503, text="Station credentials not configured")

        request_password = str(request.query.get(REQUEST_FIELD_PASSWORD, "")).strip()
        if station_id != configured_station_id or not compare_digest(
            request_password, configured_password
        ):
            _LOGGER.warning("Rejected weather push for station %s: bad credentials", station_id)
            return web.Response(status=401, text="Invalid station credentials")

        query = dict(request.query.items())
        station_timestamp = parse_station_timestamp(query.get(REQUEST_FIELD_DATEUTC))
        if station_timestamp is None:
            _LOGGER.warning("Rejected weather push for station %s: invalid timestamp", station_id)
            return web.Response(status=400, text="Invalid station timestamp")
        if _timestamp_skew_exceeds_limit(station_timestamp):
            _LOGGER.warning("Rejected weather push for station %s: skewed timestamp %s", station_id, station_timestamp.isoformat())
            return web.Response(status=400, text="Stale station timestamp")
        if _timestamp_replays_previous_push(coordinator, station_timestamp):
            _LOGGER.warning("Rejected weather push for station %s: older timestamp %s", station_id, station_timestamp.isoformat())
            return web.Response(status=409, text="Stale station timestamp")

        coordinator.async_push_update(query, station_timestamp)
        forward_query = _build_wunderground_query(coordinator.entry.data, query)
        if forward_query is not None:
            self.hass.async_create_task(
                _async_forward_to_wunderground(self.hass, station_id, forward_query)
            )

        return web.Response(status=200, text=SUCCESS_BODY, content_type="text/plain")


def _timestamp_skew_exceeds_limit(station_timestamp: datetime) -> bool:
    return abs(dt_util.utcnow() - station_timestamp) > MAX_ACCEPTED_STATION_TIMESTAMP_SKEW


def _timestamp_replays_previous_push(
    coordinator: SainlogicWeatherStationCoordinator,
    station_timestamp: datetime,
) -> bool:
    previous = (coordinator.data or {}).get(REQUEST_FIELD_DATEUTC)
    return isinstance(previous, datetime) and station_timestamp < previous


def _build_wunderground_query(
    entry_data: dict[str, Any], request_query: dict[str, str]
) -> dict[str, str] | None:
    if not entry_data.get(CONF_FORWARD_TO_WUNDERGROUND):
        return None

    station_id = normalize_station_id(entry_data.get(CONF_STATION_ID))
    password = str(entry_data.get(CONF_PASSWORD, "")).strip()
    if not station_id or not password:
        _LOGGER.warning("Weather Underground forwarding enabled without station credentials")
        return None

    allowed_keys = ACCEPTED_PAYLOAD_KEYS | NON_SENSOR_REQUEST_FIELDS
    forward_query: dict[str, str] = {}
    for key, value in request_query.items():
        if key not in allowed_keys:
            continue
        if key in ACCEPTED_PAYLOAD_KEYS and key != REQUEST_FIELD_DATEUTC:
            try:
                if not math.isfinite(float(value)):
                    continue
            except (TypeError, ValueError):
                continue
        forward_query[key] = value
    forward_query[REQUEST_FIELD_STATION_ID] = station_id
    forward_query[REQUEST_FIELD_PASSWORD] = password
    _apply_forward_barometric_pressure_offset(forward_query, entry_data)
    return forward_query


def _apply_forward_barometric_pressure_offset(
    forward_query: dict[str, str], entry_data: dict[str, Any]
) -> None:
    raw_pressure = forward_query.get("baromin")
    if raw_pressure is None:
        return
    try:
        pressure = float(raw_pressure)
        offset = float(entry_data.get(
            CONF_BAROMETRIC_PRESSURE_OFFSET, DEFAULT_BAROMETRIC_PRESSURE_OFFSET
        ))
    except (TypeError, ValueError):
        return
    if not (math.isfinite(pressure) and math.isfinite(offset)):
        forward_query.pop("baromin", None)
        return
    forward_query["baromin"] = f"{pressure + offset:.2f}"


async def _async_forward_to_wunderground(
    hass: HomeAssistant, station_id: str, query: dict[str, str]
) -> None:
    session = async_get_clientsession(hass)
    for attempt in range(1, FORWARD_ATTEMPTS + 1):
        try:
            async with session.get(
                WUNDERGROUND_UPDATE_URL, params=query, timeout=FORWARD_TIMEOUT
            ) as response:
                body = (await response.text()).strip()
                if response.status == 429 or response.status >= 500:
                    if attempt < FORWARD_ATTEMPTS:
                        _LOGGER.debug("WU temporary HTTP %s for %s; retrying", response.status, station_id)
                        await asyncio.sleep(FORWARD_RETRY_DELAY_SECONDS)
                        continue
                if response.status >= 400:
                    _LOGGER.warning(
                        "Weather Underground forward returned HTTP %s for station %s: %s",
                        response.status, station_id, body[:200]
                    )
                    return
                if body and not body.lower().startswith("success"):
                    _LOGGER.warning(
                        "Weather Underground forward rejected station %s: %s",
                        station_id, body[:200]
                    )
                    return
                _LOGGER.debug("Forwarded weather push for station %s", station_id)
                return
        except (ClientError, TimeoutError) as err:
            if attempt >= FORWARD_ATTEMPTS:
                _LOGGER.warning("Weather Underground forwarding failed for %s: %s", station_id, err)
                return
            _LOGGER.debug("WU forwarding attempt %s failed for %s: %s", attempt, station_id, err)
            await asyncio.sleep(FORWARD_RETRY_DELAY_SECONDS)
