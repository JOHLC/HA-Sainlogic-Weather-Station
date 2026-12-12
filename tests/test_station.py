"""Weather station upload and config entry regression tests."""

from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components import sainlogic_weather_station as integration
from custom_components.sainlogic_weather_station.const import (
    CONF_FORWARD_TO_WUNDERGROUND, DATA_COORDINATORS, DATA_STATION_INDEX, DOMAIN,
)
from custom_components.sainlogic_weather_station.views import WeatherStationUpdateView, _build_wunderground_query


class StationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entry = Mock(entry_id="entry", data={"station_id": "TEST", "password": "example"})
        self.coordinator = Mock(entry=self.entry, data={})
        self.hass = Mock(data={DOMAIN: {
            DATA_STATION_INDEX: {"TEST": "entry"}, DATA_COORDINATORS: {"entry": self.coordinator},
        }}, config_entries=AsyncMock())
        self.view = WeatherStationUpdateView(self.hass)
        self.query = {"ID": "test", "PASSWORD": "example", "dateutc": "now", "tempf": "68"}

    async def test_local_observation(self):
        response = await self.view.get(Mock(query=self.query))
        self.assertEqual((response.status, response.text), (200, "success\n"))
        self.coordinator.async_push_update.assert_called_once()
        self.hass.async_create_task.assert_not_called()

    async def test_rejected_uploads_do_not_replace_observation(self):
        for change, status in (({"PASSWORD": "incorrect"}, 401), ({"dateutc": "invalid"}, 400),
                               ({"dateutc": "2000-01-01T00:00:00Z"}, 400)):
            with self.subTest(change=change):
                response = await self.view.get(Mock(query={**self.query, **change}))
                self.assertEqual(response.status, status)
        self.coordinator.data = {"dateutc": datetime.now(UTC)}
        earlier = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        self.assertEqual((await self.view.get(Mock(query={**self.query, "dateutc": earlier}))).status, 409)
        self.coordinator.async_push_update.assert_not_called()

    def test_optional_forward_filters_fields(self):
        self.assertIsNone(_build_wunderground_query(self.entry.data, self.query))
        data = {**self.entry.data, CONF_FORWARD_TO_WUNDERGROUND: True}
        result = _build_wunderground_query(data, {**self.query, "humidity": "nan", "extra": "unused"})
        self.assertEqual(result["tempf"], "68")
        self.assertEqual(result["ID"], "TEST")
        self.assertNotIn("extra", result)
        self.assertNotIn("humidity", result)

    async def test_setup_and_unload_keep_shared_view(self):
        self.hass.data = {}
        with patch.object(integration, "SainlogicWeatherStationCoordinator", return_value=self.coordinator):
            await integration.async_setup(self.hass, {})
            self.assertTrue(await integration.async_setup_entry(self.hass, self.entry))
        self.hass.http.register_view.assert_called_once()
        self.hass.config_entries.async_unload_platforms.side_effect = [False, True]
        self.assertFalse(await integration.async_unload_entry(self.hass, self.entry))
        self.coordinator.async_shutdown_watchdog.assert_not_called()
        self.assertTrue(await integration.async_unload_entry(self.hass, self.entry))
        self.coordinator.async_shutdown_watchdog.assert_called_once()
        self.assertEqual(self.hass.data[DOMAIN][DATA_STATION_INDEX], {})
