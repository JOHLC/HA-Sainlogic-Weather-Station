from __future__ import annotations

from asyncio import Lock, Task, timeout
from datetime import datetime, timedelta
import math
from typing import Any, Final, cast

import aiohttp

from homeassistant.components.weather import Forecast, WeatherEntity, WeatherEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_NAME,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_LAST_PUSH,
    ATTR_PUSHED_AT,
    CONF_BAROMETRIC_PRESSURE_OFFSET,
    CONF_STATION_ID,
    CONF_WUNDERGROUND_API_KEY,
    DATA_COORDINATORS,
    DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    DOMAIN,
    MANUFACTURER,
    MODEL,
    WUNDERGROUND_API_CURRENT_URL,
    WUNDERGROUND_API_FORECAST_URL,
)
from .coordinator import SainlogicWeatherStationCoordinator

WUNDERGROUND_FORECAST_TIMEOUT = 30
DEFAULT_FORECAST_CACHE = timedelta(minutes=30)
FORECAST_ERROR_BACKOFF = timedelta(minutes=10)
SUNNY_MIN_ELEVATION_DEGREES = 5.0
FORECAST_ATTRIBUTE_KEYS: Final[tuple[str, ...]] = (
    "forecast",
    "forecast_temperature_high",
    "forecast_temperature_low",
    "forecast_icon_code",
    "forecast_icon_code_extended",
    "forecast_phrase",
    "forecast_narrative",
    "forecast_precipitation_probability",
    "forecast_qpf",
    "forecast_thunder_category",
)
APPARENT_TEMPERATURE_ATTRIBUTE_KEYS: Final[tuple[str, ...]] = (
    "apparent_temperature_source",
    "station_feelslike_temperature",
    "station_heat_index_temperature",
    "station_wind_chill_temperature",
)
WUNDERGROUND_HEADERS = {
    "Accept-Encoding": "gzip",
    "User-Agent": (
        "Home Assistant sainlogic_weather_station custom integration"
    ),
}
WUNDERGROUND_ICON_CONDITION_MAP: dict[str, list[int]] = {
    "clear-night": [31, 33],
    "cloudy": [26, 27, 28],
    "exceptional": [0, 1, 2, 19, 21, 22, 36, 43],
    "fog": [20],
    "hail": [17],
    "lightning-rainy": [3, 4, 37, 38, 47],
    "partlycloudy": [29, 30],
    "pouring": [40],
    "rainy": [9, 11, 12, 39, 45],
    "snowy": [13, 14, 15, 16, 41, 42, 46],
    "snowy-rainy": [5, 6, 7, 8, 10, 18, 25, 35],
    "sunny": [32, 34],
    "windy": [23, 24],
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SainlogicWeatherStationCoordinator = hass.data[DOMAIN][DATA_COORDINATORS][
        entry.entry_id
    ]
    async_add_entities([SainlogicWeatherStationWeather(coordinator, entry)])


class SainlogicWeatherStationWeather(
    CoordinatorEntity[SainlogicWeatherStationCoordinator], RestoreEntity, WeatherEntity
):
    _attr_has_entity_name = True
    _attr_name = "Weather"

    def __init__(
        self,
        coordinator: SainlogicWeatherStationCoordinator,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.unique_id}_weather"
        self._restored_state: str | None = None
        self._restored_attributes: dict[str, Any] = {}
        self._forecast_attribute_cache: dict[str, Any] = {}
        self._forecast_refresh_task: Task[None] | None = None
        self._session = async_get_clientsession(coordinator.hass)
        self._forecast_payload_cache: dict[str, Any] | None = None
        self._forecast_cache: list[Forecast] | None = None
        self._forecast_twice_daily_cache: list[Forecast] | None = None
        self._forecast_cache_expires_at: datetime | None = None
        self._forecast_geocode: tuple[float, float] | None = None
        self._forecast_fetch_lock = Lock()
        self._next_forecast_retry_at: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            self._restored_state = last_state.state
            self._restored_attributes = dict(last_state.attributes)
            self._forecast_attribute_cache = {
                key: value
                for key, value in self._restored_attributes.items()
                if key in FORECAST_ATTRIBUTE_KEYS
            }

        self._async_schedule_forecast_attribute_refresh()

    async def async_will_remove_from_hass(self) -> None:
        if self._forecast_refresh_task is not None:
            self._forecast_refresh_task.cancel()
            self._forecast_refresh_task = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_schedule_forecast_attribute_refresh()
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return (
            self.coordinator.has_fresh_data
            and (self.coordinator.data or {}).get("tempf") is not None
        )

    @property
    def supported_features(self) -> WeatherEntityFeature:
        if not self._wunderground_api_key:
            return WeatherEntityFeature(0)
        return (
            WeatherEntityFeature.FORECAST_DAILY
            | WeatherEntityFeature.FORECAST_TWICE_DAILY
        )

    @property
    def condition(self) -> str:
        if self.coordinator.data is None:
            return self._restored_state or "clear-night"

        data = self.coordinator.data or {}
        temperature = _first_value(data, "tempf") or 0.0
        humidity = _first_value(data, "humidity") or 0.0
        dew_point = _first_value(data, "dewptf")
        # Accumulated rainfall/lightning counts do not prove current activity.
        raining = self.coordinator.is_raining
        hailing = self.coordinator.is_hailing
        recent_lightning = self.coordinator.has_recent_lightning
        rain_rate = _first_value(data, "rainratein") or 0.0
        wind_speed = _first_value(data, "windspeedmph") or 0.0
        solar_radiation = _first_value(data, "solarradiation") or 0.0
        uv_index = _first_value(data, "UV") or 0.0
        cloud_coverage = self.cloud_coverage
        visibility = self.native_visibility
        is_daytime = _is_daytime(self.hass)
        sun_elevation = _sun_elevation(self.hass)
        dew_point_spread = (
            temperature - dew_point if dew_point is not None else None
        )
        solar_cloud_ratio = _solar_cloud_ratio(solar_radiation, sun_elevation)
        saturated_low_clouds = (
            dew_point_spread is not None
            and dew_point_spread <= 4
            and humidity >= 85
            and wind_speed <= 8
            and (visibility is None or visibility > 0.5)
        )

        if recent_lightning:
            local_condition = "lightning-rainy" if raining else "lightning"
        elif hailing:
            local_condition = "hail"
        elif visibility is not None and visibility <= 0.5:
            local_condition = "fog"
        elif raining:
            if temperature <= 32:
                # The rain gauge does not identify precipitation type.
                local_condition = "snowy"
            else:
                local_condition = "pouring" if rain_rate >= 0.3 else "rainy"
        elif wind_speed >= 25:
            if cloud_coverage is not None and cloud_coverage >= 40:
                local_condition = "windy-variant"
            else:
                local_condition = "windy"
        elif cloud_coverage is not None:
            if cloud_coverage >= 85:
                local_condition = "cloudy"
            elif cloud_coverage >= 40:
                local_condition = "partlycloudy"
            else:
                local_condition = "partlycloudy" if is_daytime else "clear-night"
        elif is_daytime:
            if saturated_low_clouds:
                local_condition = (
                    "partlycloudy"
                    if solar_cloud_ratio is not None and solar_cloud_ratio >= 0.9
                    else "cloudy"
                )
            elif (
                solar_cloud_ratio is not None
                and uv_index >= 6
                and solar_cloud_ratio >= 0.85
            ):
                local_condition = "sunny"
            elif (
                solar_cloud_ratio is not None
                and solar_cloud_ratio >= 0.55
            ) or uv_index >= 3 or solar_radiation >= 250:
                local_condition = "partlycloudy"
            elif (
                solar_cloud_ratio is not None
                and solar_cloud_ratio < 0.55
            ) or uv_index > 0 or solar_radiation > 25:
                local_condition = "cloudy"
            else:
                local_condition = "cloudy"
        else:
            local_condition = "clear-night"

        return local_condition

    @property
    def native_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "temperature")
        return _first_value(self.coordinator.data or {}, "tempf")

    @property
    def native_temperature_unit(self) -> str:
        if self.coordinator.data is None:
            return str(
                self._restored_attributes.get(
                    "temperature_unit", UnitOfTemperature.FAHRENHEIT
                )
            )
        return UnitOfTemperature.FAHRENHEIT

    @property
    def humidity(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "humidity")
        return _first_value(self.coordinator.data or {}, "humidity")

    @property
    def native_dew_point(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "dew_point")
        return _first_value(self.coordinator.data or {}, "dewptf")

    @property
    def native_apparent_temperature(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "apparent_temperature")
        return _calculate_local_apparent_temperature(self.coordinator.data or {})

    @property
    def native_pressure(self) -> float | None:
        if self.coordinator.data is None:
            # Restored pressure is already adjusted, so never calibrate twice.
            return _restored_float(self._restored_attributes, "pressure")
        return _apply_barometric_pressure_offset(
            _first_value(self.coordinator.data or {}, "baromin"),
            self._entry,
        )

    @property
    def native_pressure_unit(self) -> str:
        if self.coordinator.data is None:
            return str(
                self._restored_attributes.get("pressure_unit", UnitOfPressure.INHG)
            )
        return UnitOfPressure.INHG

    @property
    def native_precipitation_unit(self) -> str:
        if self.coordinator.data is None:
            return str(self._restored_attributes.get("precipitation_unit", "in"))
        return "in"

    @property
    def native_wind_speed(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "wind_speed")
        return _first_value(self.coordinator.data or {}, "windspeedmph")

    @property
    def native_wind_gust_speed(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "wind_gust_speed")
        return _first_value(self.coordinator.data or {}, "windgustmph")

    @property
    def native_wind_speed_unit(self) -> str:
        if self.coordinator.data is None:
            return str(
                self._restored_attributes.get(
                    "wind_speed_unit", UnitOfSpeed.MILES_PER_HOUR
                )
            )
        return UnitOfSpeed.MILES_PER_HOUR

    @property
    def wind_bearing(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "wind_bearing")
        return _first_value(self.coordinator.data or {}, "winddir")

    @property
    def uv_index(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "uv_index")
        return _first_value(self.coordinator.data or {}, "UV")

    @property
    def cloud_coverage(self) -> int | None:
        if self.coordinator.data is None:
            return _restored_int(self._restored_attributes, "cloud_coverage")
        return _first_int(self.coordinator.data or {}, "cloudcover", "cloud_coverage")

    @property
    def native_visibility(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "visibility")
        return _first_value(self.coordinator.data or {}, "visibility", "visibilitymi")

    @property
    def native_visibility_unit(self) -> str:
        if self.coordinator.data is None:
            return str(self._restored_attributes.get("visibility_unit", "mi"))
        return "mi"

    @property
    def ozone(self) -> float | None:
        if self.coordinator.data is None:
            return _restored_float(self._restored_attributes, "ozone")
        return _first_value(self.coordinator.data or {}, "ozone")

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.unique_id or self._entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=self._entry.data[CONF_NAME],
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            attributes = {
                key: value
                for key, value in self._restored_attributes.items()
                if key
                in {
                    ATTR_LAST_PUSH,
                    ATTR_PUSHED_AT,
                    *FORECAST_ATTRIBUTE_KEYS,
                    *APPARENT_TEMPERATURE_ATTRIBUTE_KEYS,
                }
            }
            attributes.update(self._forecast_attribute_cache)
            return attributes

        attributes = {
            ATTR_LAST_PUSH: self.coordinator.data.get(ATTR_LAST_PUSH),
            ATTR_PUSHED_AT: self.coordinator.data.get(ATTR_PUSHED_AT),
        }
        attributes.update(self._forecast_attribute_cache)
        attributes.update(_build_apparent_temperature_attributes(self.coordinator.data))
        return attributes

    async def async_forecast_daily(self) -> list[Forecast] | None:
        if not self._wunderground_api_key:
            return None
        await self._async_ensure_forecast()
        return self._forecast_cache

    async def async_forecast_twice_daily(self) -> list[Forecast] | None:
        if not self._wunderground_api_key:
            return None
        await self._async_ensure_forecast()
        return self._forecast_twice_daily_cache

    async def _async_ensure_forecast(self) -> bool:
        """Fetch at most once per expiry; back off on error and deduplicate callers.

        Returns True only when new caches were installed.
        """
        if not self._wunderground_api_key:
            return False
        if self._forecast_cache_is_valid():
            return False
        if self._forecast_retry_is_pending():
            return False
        async with self._forecast_fetch_lock:
            if self._forecast_cache_is_valid() or self._forecast_retry_is_pending():
                return False
            payload = await self._async_fetch_forecast_payload()
            if payload is None:
                self._next_forecast_retry_at = dt_util.utcnow() + FORECAST_ERROR_BACKOFF
                return False
            self._set_forecast_caches(payload)
            self._next_forecast_retry_at = None
            return True

    def _forecast_cache_is_valid(self) -> bool:
        return (
            self._forecast_cache is not None
            and self._forecast_cache_expires_at is not None
            and self._forecast_cache_expires_at > dt_util.utcnow()
        )

    def _forecast_retry_is_pending(self) -> bool:
        return (
            self._next_forecast_retry_at is not None
            and self._next_forecast_retry_at > dt_util.utcnow()
        )

    @callback
    def _async_schedule_forecast_attribute_refresh(self) -> None:
        if not self._wunderground_api_key:
            return
        if self._forecast_cache_is_valid() or self._forecast_retry_is_pending():
            return
        if self._forecast_refresh_task is not None and not self._forecast_refresh_task.done():
            return
        self._forecast_refresh_task = self.hass.async_create_task(
            self._async_refresh_forecast_attributes()
        )

    async def _async_refresh_forecast_attributes(self) -> None:
        try:
            refreshed = await self._async_ensure_forecast()
            if refreshed:
                self.async_write_ha_state()
                # HA forecast data is obtained via subscription, not state attrs.
                await self.async_update_listeners(("daily", "twice_daily"))
        finally:
            self._forecast_refresh_task = None

    @callback
    def _update_forecast_attribute_cache(self, forecast: list[Forecast] | None) -> None:
        self._forecast_attribute_cache = _build_forecast_summary_attributes(forecast)

    @callback
    def _set_forecast_caches(self, payload: dict[str, Any]) -> None:
        self._forecast_payload_cache = payload
        self._forecast_cache = _build_daily_forecast(payload)
        self._forecast_twice_daily_cache = _build_twice_daily_forecast(payload)
        self._update_forecast_attribute_cache(self._forecast_cache)

    @property
    def _wunderground_api_key(self) -> str:
        return str(self._entry.data.get(CONF_WUNDERGROUND_API_KEY, "")).strip()

    async def _async_fetch_forecast_payload(self) -> dict[str, Any] | None:
        api_key = self._wunderground_api_key
        if not api_key:
            return None

        geocode = await self._async_get_forecast_geocode(api_key)
        if geocode is None:
            return None

        params = {
            "geocode": f"{geocode[0]},{geocode[1]}",
            "format": "json",
            "apiKey": api_key,
            "units": "e",
            "language": _language_code(self.hass),
        }

        try:
            async with timeout(WUNDERGROUND_FORECAST_TIMEOUT):
                async with self._session.get(
                    WUNDERGROUND_API_FORECAST_URL,
                    params=params,
                    headers=WUNDERGROUND_HEADERS,
                ) as response:
                    if response.status == 204:
                        return None
                    if response.status >= 400:
                        _log_wunderground_http_error(
                            "daily forecast",
                            self._entry.data[CONF_STATION_ID],
                            response.status,
                            await response.text(),
                        )
                        return None

                    payload = await response.json()
                    if _response_errors(payload):
                        return None

                    self._forecast_cache_expires_at = _cache_expiration(response)
                    return payload
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            _log_wunderground_fetch_error(
                "daily forecast",
                self._entry.data[CONF_STATION_ID],
                err,
            )
            return None

    async def _async_get_forecast_geocode(
        self, api_key: str
    ) -> tuple[float, float] | None:
        if self._forecast_geocode is not None:
            return self._forecast_geocode

        params = {
            "stationId": self._entry.data[CONF_STATION_ID],
            "format": "json",
            "apiKey": api_key,
            "units": "e",
        }

        try:
            async with timeout(WUNDERGROUND_FORECAST_TIMEOUT):
                async with self._session.get(
                    WUNDERGROUND_API_CURRENT_URL,
                    params=params,
                    headers=WUNDERGROUND_HEADERS,
                ) as response:
                    if response.status < 400:
                        payload = await response.json()
                        if not _response_errors(payload):
                            observations = payload.get("observations") or []
                            if observations:
                                latitude = observations[0].get("lat")
                                longitude = observations[0].get("lon")
                                if isinstance(latitude, (int, float)) and isinstance(
                                    longitude, (int, float)
                                ):
                                    self._forecast_geocode = (
                                        float(latitude),
                                        float(longitude),
                                    )
                                    return self._forecast_geocode
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            _log_wunderground_fetch_error(
                "station geocode",
                self._entry.data[CONF_STATION_ID],
                err,
            )

        self._forecast_geocode = (
            float(self.hass.config.latitude),
            float(self.hass.config.longitude),
        )
        return self._forecast_geocode


def _first_value(data: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return None


def _first_int(data: dict[str, Any], *keys: str) -> int | None:
    value = _first_value(data, *keys)
    if value is None:
        return None
    return int(round(value))


def _restored_float(attributes: dict[str, Any], key: str) -> float | None:
    value = attributes.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _restored_int(attributes: dict[str, Any], key: str) -> int | None:
    value = _restored_float(attributes, key)
    if value is None:
        return None
    return int(round(value))


def _response_errors(payload: dict[str, Any] | None) -> bool:
    if not isinstance(payload, dict):
        return True

    errors = payload.get("errors")
    return bool(errors)


def _build_daily_forecast(payload: dict[str, Any]) -> list[Forecast]:
    period_indexes = [0, 2, 4, 6, 8]
    if _daypart_value(payload, "temperature", 0) is None:
        period_indexes[0] += 1

    daily_forecasts: list[Forecast] = []
    max_temps = payload.get("temperatureMax") or []
    min_temps = payload.get("temperatureMin") or []
    calendar_day_max_temps = payload.get("calendarDayTemperatureMax") or []
    calendar_day_min_temps = payload.get("calendarDayTemperatureMin") or []
    valid_times = payload.get("validTimeUtc") or []
    daily_qpf = payload.get("qpf") or []
    daily_qpf_snow = payload.get("qpfSnow") or []

    for forecast_day, period in enumerate(period_indexes):
        if forecast_day >= len(valid_times):
            break

        temperature_max = _list_value(max_temps, forecast_day)
        temperature_min = _list_value(min_temps, forecast_day)
        calendar_day_temperature_max = _list_value(calendar_day_max_temps, forecast_day)
        calendar_day_temperature_min = _list_value(calendar_day_min_temps, forecast_day)
        icon_code = _daypart_value(payload, "iconCode", period)
        icon_code_extend = _daypart_value(payload, "iconCodeExtend", period)
        narrative = _daypart_value(payload, "narrative", period)
        precip_chance = _daypart_value(payload, "precipChance", period)
        wx_phrase_long = _daypart_value(payload, "wxPhraseLong", period)
        qpf = _list_value(daily_qpf, forecast_day)
        if qpf is None:
            qpf = _daypart_value(payload, "qpf", period)
        qpf_snow = _list_value(daily_qpf_snow, forecast_day)
        if qpf_snow is None:
            qpf_snow = _daypart_value(payload, "qpfSnow", period)
        snow_range = _daypart_value(payload, "snowRange", period)
        thunder_category = _daypart_value(payload, "thunderCategory", period)
        wind_phrase = _daypart_value(payload, "windPhrase", period)
        qualifier_phrase = _daypart_value(payload, "qualifierPhrase", period)

        forecast_entry: dict[str, Any] = {
            "datetime": dt_util.utc_from_timestamp(valid_times[forecast_day]).isoformat(),
            "condition": _wunderground_iconcode_to_condition(icon_code),
            "native_precipitation": qpf,
            "precipitation_probability": precip_chance,
            "native_temperature": (
                calendar_day_temperature_max
                if calendar_day_temperature_max is not None
                else temperature_max
            ),
            "native_templow": (
                calendar_day_temperature_min
                if calendar_day_temperature_min is not None
                else temperature_min
            ),
            "wind_bearing": _daypart_value(payload, "windDirectionCardinal", period),
            "native_wind_speed": _daypart_value(payload, "windSpeed", period),
            "uv_index": _daypart_value(payload, "uvIndex", period),
            "humidity": _daypart_value(payload, "relativeHumidity", period),
        }

        _set_if_not_none(forecast_entry, "temperatureMax", temperature_max)
        _set_if_not_none(forecast_entry, "temperatureMin", temperature_min)
        _set_if_not_none(
            forecast_entry,
            "calendarDayTemperatureMax",
            calendar_day_temperature_max,
        )
        _set_if_not_none(
            forecast_entry,
            "calendarDayTemperatureMin",
            calendar_day_temperature_min,
        )
        _set_if_not_none(forecast_entry, "iconCode", icon_code)
        _set_if_not_none(forecast_entry, "iconCodeExtend", icon_code_extend)
        _set_if_not_none(forecast_entry, "narrative", narrative)
        _set_if_not_none(forecast_entry, "precipChance", precip_chance)
        _set_if_not_none(forecast_entry, "wxPhraseLong", wx_phrase_long)
        _set_if_not_none(forecast_entry, "qpf", qpf)
        _set_if_not_none(forecast_entry, "qpfSnow", qpf_snow)
        _set_if_not_none(forecast_entry, "snowRange", snow_range)
        _set_if_not_none(forecast_entry, "thunderCategory", thunder_category)
        _set_if_not_none(forecast_entry, "windPhrase", wind_phrase)
        _set_if_not_none(forecast_entry, "qualifierPhrase", qualifier_phrase)

        daily_forecasts.append(cast(Forecast, forecast_entry))

    return daily_forecasts


def _build_twice_daily_forecast(payload: dict[str, Any]) -> list[Forecast]:
    valid_times = payload.get("validTimeUtc") or []
    daypart = payload.get("daypart")
    if not isinstance(daypart, list) or not daypart:
        return []

    daypart_values = daypart[0]
    if not isinstance(daypart_values, dict):
        return []

    temperatures = daypart_values.get("temperature")
    if not isinstance(temperatures, list):
        return []

    twice_daily_forecasts: list[Forecast] = []

    for period in range(len(temperatures)):
        temperature = _daypart_value(payload, "temperature", period)
        if temperature is None:
            continue

        day_index = period // 2
        if day_index >= len(valid_times):
            break

        day_or_night = _daypart_value(payload, "dayOrNight", period)
        is_daytime = str(day_or_night).upper() != "N"
        forecast_datetime = dt_util.utc_from_timestamp(valid_times[day_index])
        if not is_daytime:
            forecast_datetime += timedelta(hours=12)

        icon_code = _daypart_value(payload, "iconCode", period)
        forecast_entry: dict[str, Any] = {
            "datetime": forecast_datetime.isoformat(),
            "is_daytime": is_daytime,
            "condition": _wunderground_iconcode_to_condition(icon_code),
            "native_precipitation": _daypart_value(payload, "qpf", period),
            "precipitation_probability": _daypart_value(payload, "precipChance", period),
            "native_temperature": temperature,
            "wind_bearing": _daypart_value(payload, "windDirectionCardinal", period),
            "native_wind_speed": _daypart_value(payload, "windSpeed", period),
            "uv_index": _daypart_value(payload, "uvIndex", period),
            "humidity": _daypart_value(payload, "relativeHumidity", period),
        }

        _set_if_not_none(forecast_entry, "iconCode", icon_code)
        _set_if_not_none(
            forecast_entry,
            "iconCodeExtend",
            _daypart_value(payload, "iconCodeExtend", period),
        )
        _set_if_not_none(
            forecast_entry,
            "narrative",
            _daypart_value(payload, "narrative", period),
        )
        _set_if_not_none(
            forecast_entry,
            "wxPhraseLong",
            _daypart_value(payload, "wxPhraseLong", period),
        )
        _set_if_not_none(
            forecast_entry,
            "thunderCategory",
            _daypart_value(payload, "thunderCategory", period),
        )

        twice_daily_forecasts.append(cast(Forecast, forecast_entry))

    return twice_daily_forecasts


def _daypart_value(payload: dict[str, Any], field: str, period: int) -> Any:
    dayparts = payload.get("daypart")
    if not isinstance(dayparts, list) or not dayparts:
        return None
    values = dayparts[0].get(field)
    if not isinstance(values, list) or period >= len(values):
        return None
    return values[period]


def _list_value(values: list[Any], index: int) -> Any:
    if index >= len(values):
        return None
    return values[index]


def _set_if_not_none(target: dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        target[key] = value


def _build_forecast_summary_attributes(
    forecast: list[Forecast] | None,
) -> dict[str, Any]:
    if not forecast:
        return {}

    next_forecast = forecast[0]
    attributes: dict[str, Any] = {"forecast": _build_legacy_forecast_attribute(forecast)}

    _set_if_not_none(
        attributes,
        "forecast_temperature_high",
        next_forecast.get("calendarDayTemperatureMax", next_forecast.get("temperature")),
    )
    _set_if_not_none(
        attributes,
        "forecast_temperature_low",
        next_forecast.get("calendarDayTemperatureMin", next_forecast.get("templow")),
    )
    _set_if_not_none(attributes, "forecast_icon_code", next_forecast.get("iconCode"))
    _set_if_not_none(
        attributes,
        "forecast_icon_code_extended",
        next_forecast.get("iconCodeExtend"),
    )
    _set_if_not_none(attributes, "forecast_phrase", next_forecast.get("wxPhraseLong"))
    _set_if_not_none(attributes, "forecast_narrative", next_forecast.get("narrative"))
    _set_if_not_none(
        attributes,
        "forecast_precipitation_probability",
        next_forecast.get(
            "precipChance",
            next_forecast.get("precipitation_probability"),
        ),
    )
    _set_if_not_none(
        attributes,
        "forecast_qpf",
        next_forecast.get("qpf", next_forecast.get("precipitation")),
    )
    _set_if_not_none(
        attributes,
        "forecast_thunder_category",
        next_forecast.get("thunderCategory"),
    )
    return attributes


def _build_legacy_forecast_attribute(forecast: list[Forecast]) -> list[dict[str, Any]]:
    legacy_forecast: list[dict[str, Any]] = []

    for entry in forecast:
        legacy_entry: dict[str, Any] = {}

        _set_if_not_none(legacy_entry, "datetime", entry.get("datetime"))
        _set_if_not_none(legacy_entry, "condition", entry.get("condition"))
        _set_if_not_none(
            legacy_entry,
            "temperature",
            entry.get("temperature", entry.get("native_temperature")),
        )
        _set_if_not_none(
            legacy_entry,
            "templow",
            entry.get("templow", entry.get("native_templow")),
        )
        _set_if_not_none(
            legacy_entry,
            "precipitation_probability",
            entry.get("precipitation_probability"),
        )
        _set_if_not_none(
            legacy_entry,
            "precipitation",
            entry.get("precipitation", entry.get("native_precipitation")),
        )
        _set_if_not_none(
            legacy_entry,
            "detailed_description",
            entry.get("detailed_description", entry.get("narrative")),
        )

        if legacy_entry:
            legacy_forecast.append(legacy_entry)

    return legacy_forecast


def _build_apparent_temperature_attributes(data: dict[str, Any]) -> dict[str, Any]:
    attributes: dict[str, Any] = {"apparent_temperature_source": "computed_local"}

    _set_if_not_none(
        attributes,
        "station_feelslike_temperature",
        _first_value(data, "feelslikef"),
    )
    _set_if_not_none(
        attributes,
        "station_heat_index_temperature",
        _first_value(data, "heatindexf"),
    )
    _set_if_not_none(
        attributes,
        "station_wind_chill_temperature",
        _first_value(data, "windchillf"),
    )

    return attributes


def _calculate_local_apparent_temperature(
    data: dict[str, Any],
) -> float | None:
    temperature = _first_value(data, "tempf")
    humidity = _first_value(data, "humidity")
    wind_speed = _first_value(data, "windspdmph_avg2m", "windspeedmph")

    if temperature is None:
        return None

    if wind_speed is not None and temperature <= 50 and wind_speed > 3:
        return _round_temperature(
            _calculate_wind_chill_f(temperature, wind_speed)
        )

    if humidity is not None and temperature >= 80 and humidity >= 40:
        return _round_temperature(
            max(temperature, _calculate_heat_index_f(temperature, humidity))
        )

    return _round_temperature(temperature)


def _calculate_wind_chill_f(temperature_f: float, wind_speed_mph: float) -> float:
    wind_factor = math.pow(wind_speed_mph, 0.16)
    return min(
        temperature_f,
        35.74
        + (0.6215 * temperature_f)
        - (35.75 * wind_factor)
        + (0.4275 * temperature_f * wind_factor)
    )


def _calculate_heat_index_f(temperature_f: float, humidity: float) -> float:
    heat_index = (
        -42.379
        + 2.04901523 * temperature_f
        + 10.14333127 * humidity
        - 0.22475541 * temperature_f * humidity
        - 0.00683783 * temperature_f * temperature_f
        - 0.05481717 * humidity * humidity
        + 0.00122874 * temperature_f * temperature_f * humidity
        + 0.00085282 * temperature_f * humidity * humidity
        - 0.00000199 * temperature_f * temperature_f * humidity * humidity
    )

    if humidity < 13 and 80 <= temperature_f <= 112:
        heat_index -= ((13 - humidity) / 4) * math.sqrt(
            (17 - abs(temperature_f - 95.0)) / 17
        )
    elif humidity > 85 and 80 <= temperature_f <= 87:
        heat_index += ((humidity - 85) / 10) * ((87 - temperature_f) / 5)

    return heat_index
def _round_temperature(value: float) -> float:
    return round(value, 1)


def _cache_expiration(response: aiohttp.ClientResponse) -> datetime:
    cache_control = response.headers.get("Cache-Control", "")
    for directive in cache_control.split(","):
        directive = directive.strip().lower()
        if not directive.startswith("max-age="):
            continue
        _, _, seconds = directive.partition("=")
        if seconds.isdigit():
            return dt_util.utcnow() + timedelta(seconds=max(300, int(seconds)))
    return dt_util.utcnow() + DEFAULT_FORECAST_CACHE


def _coerce_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _solar_cloud_ratio(
    solar_radiation: float,
    sun_elevation: float | None,
) -> float | None:
    if solar_radiation <= 0 or sun_elevation is None or sun_elevation <= 0:
        return None

    clear_sky_irradiance = 1100.0 * math.sin(math.radians(sun_elevation))
    if clear_sky_irradiance <= 75:
        return None

    return solar_radiation / clear_sky_irradiance


def _apply_barometric_pressure_offset(
    value: float | None,
    entry: ConfigEntry,
) -> float | None:
    if value is None:
        return None

    offset = entry.data.get(
        CONF_BAROMETRIC_PRESSURE_OFFSET,
        DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    )
    if not isinstance(offset, (int, float)) or not math.isfinite(float(offset)):
        return value

    return round(value + float(offset), 2)


def _wunderground_iconcode_to_condition(icon_code: Any) -> str | None:
    if not isinstance(icon_code, int):
        return None
    for condition, icon_codes in WUNDERGROUND_ICON_CONDITION_MAP.items():
        if icon_code in icon_codes:
            return condition
    return None


def _language_code(hass: HomeAssistant) -> str:
    language = getattr(hass.config, "language", None)
    if isinstance(language, str) and "-" in language:
        return language
    return "en-US"


def _log_wunderground_fetch_error(kind: str, station_id: str, err: BaseException) -> None:
    import logging

    logging.getLogger(__name__).warning(
        "Weather Underground %s fetch failed for station %s: %s",
        kind,
        station_id,
        err,
    )


def _log_wunderground_http_error(
    kind: str,
    station_id: str,
    status: int,
    body: str,
) -> None:
    import logging

    logging.getLogger(__name__).warning(
        "Weather Underground %s request returned HTTP %s for station %s: %s",
        kind,
        status,
        station_id,
        body.strip(),
    )


def _is_daytime(hass: HomeAssistant) -> bool:
    sun_state = hass.states.get("sun.sun")
    if sun_state is None:
        return True
    return sun_state.state == "above_horizon"


def _sun_elevation(hass: HomeAssistant) -> float | None:
    sun_state = hass.states.get("sun.sun")
    if sun_state is None:
        return None

    elevation = sun_state.attributes.get("elevation")
    if isinstance(elevation, (int, float)):
        return float(elevation)
    return None
