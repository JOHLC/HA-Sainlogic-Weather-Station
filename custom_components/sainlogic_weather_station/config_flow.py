from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_BAROMETRIC_PRESSURE_OFFSET,
    CONF_FORWARD_TO_WUNDERGROUND,
    CONF_STATION_ID,
    CONF_WUNDERGROUND_API_KEY,
    DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    DOMAIN,
)
from .coordinator import normalize_station_id


class SainlogicWeatherStationConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return await self._async_handle_flow_step("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        return await self._async_handle_flow_step(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def _async_handle_flow_step(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        existing_entry=None,
    ) -> FlowResult:
        errors: dict[str, str] = {}
        defaults = dict(existing_entry.data) if existing_entry else {}

        if user_input is not None:
            normalized_input = _normalize_user_input(user_input)
            station_id = normalized_input[CONF_STATION_ID]
            password = normalized_input[CONF_PASSWORD]

            if not station_id:
                errors[CONF_STATION_ID] = "station_id_required"
            elif not password:
                errors[CONF_PASSWORD] = "password_required"
            elif existing_entry and station_id != normalize_station_id(
                existing_entry.data.get(CONF_STATION_ID)
            ):
                errors[CONF_STATION_ID] = "station_id_mismatch"

            defaults.update(user_input)

            if not errors:
                await self.async_set_unique_id(station_id)
                if existing_entry:
                    self._abort_if_unique_id_mismatch()
                    return self.async_update_reload_and_abort(
                        existing_entry,
                        data_updates={**existing_entry.data, **normalized_input},
                    )

                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=normalized_input[CONF_NAME], data=normalized_input
                )

        return self.async_show_form(
            step_id=step_id, data_schema=_build_schema(defaults), errors=errors
        )


def _build_schema(current_data: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_NAME, default=current_data.get(CONF_NAME, "JT-WS1")): str,
            vol.Required(CONF_STATION_ID, default=current_data.get(CONF_STATION_ID, "")): str,
            vol.Required(CONF_PASSWORD, default=current_data.get(CONF_PASSWORD, "")): str,
            vol.Optional(
                CONF_BAROMETRIC_PRESSURE_OFFSET,
                default=float(current_data.get(
                    CONF_BAROMETRIC_PRESSURE_OFFSET,
                    DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
                )),
            ): vol.Coerce(float),
            vol.Optional(
                CONF_FORWARD_TO_WUNDERGROUND,
                default=current_data.get(CONF_FORWARD_TO_WUNDERGROUND, False),
            ): bool,
            vol.Optional(
                CONF_WUNDERGROUND_API_KEY,
                default=current_data.get(CONF_WUNDERGROUND_API_KEY, ""),
            ): str,
        }
    )


def _normalize_user_input(user_input: dict[str, Any]) -> dict[str, Any]:
    station_id = normalize_station_id(user_input.get(CONF_STATION_ID))
    return {
        CONF_NAME: str(user_input.get(CONF_NAME, "")).strip() or station_id or "JT-WS1",
        CONF_STATION_ID: station_id,
        CONF_PASSWORD: str(user_input.get(CONF_PASSWORD, "")).strip(),
        CONF_BAROMETRIC_PRESSURE_OFFSET: float(user_input.get(
            CONF_BAROMETRIC_PRESSURE_OFFSET, DEFAULT_BAROMETRIC_PRESSURE_OFFSET
        )),
        CONF_FORWARD_TO_WUNDERGROUND: bool(user_input.get(CONF_FORWARD_TO_WUNDERGROUND, False)),
        CONF_WUNDERGROUND_API_KEY: str(user_input.get(CONF_WUNDERGROUND_API_KEY, "")).strip(),
    }
