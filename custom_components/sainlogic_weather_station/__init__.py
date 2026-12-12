from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_STATION_ID,
    DATA_COORDINATORS,
    DATA_STATION_INDEX,
    DATA_VIEW_REGISTERED,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import SainlogicWeatherStationCoordinator, normalize_station_id
from .views import WeatherStationUpdateView

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _get_domain_data(hass: HomeAssistant) -> dict[str, Any]:
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data.setdefault(DATA_COORDINATORS, {})
    domain_data.setdefault(DATA_STATION_INDEX, {})
    domain_data.setdefault(DATA_VIEW_REGISTERED, False)
    return domain_data


def _async_register_view(hass: HomeAssistant) -> None:
    domain_data = _get_domain_data(hass)
    if domain_data[DATA_VIEW_REGISTERED]:
        return

    hass.http.register_view(WeatherStationUpdateView(hass))
    domain_data[DATA_VIEW_REGISTERED] = True


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    _get_domain_data(hass)
    _async_register_view(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = _get_domain_data(hass)
    _async_register_view(hass)

    coordinator = SainlogicWeatherStationCoordinator(hass, entry)
    domain_data[DATA_COORDINATORS][entry.entry_id] = coordinator

    station_id = normalize_station_id(entry.data[CONF_STATION_ID])
    domain_data[DATA_STATION_INDEX][station_id] = entry.entry_id

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        coordinator.async_shutdown_watchdog()
        domain_data[DATA_COORDINATORS].pop(entry.entry_id, None)
        if domain_data[DATA_STATION_INDEX].get(station_id) == entry.entry_id:
            domain_data[DATA_STATION_INDEX].pop(station_id, None)
        raise

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    domain_data = _get_domain_data(hass)
    coordinator = domain_data[DATA_COORDINATORS].pop(entry.entry_id, None)
    if coordinator is not None:
        coordinator.async_shutdown_watchdog()

    station_id = normalize_station_id(entry.data[CONF_STATION_ID])
    if domain_data[DATA_STATION_INDEX].get(station_id) == entry.entry_id:
        domain_data[DATA_STATION_INDEX].pop(station_id, None)

    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version < 2:
        data = dict(entry.data)
        data.pop("observed_sensor_keys", None)
        hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True
