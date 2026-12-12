from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_NAME,
    PERCENTAGE,
    EntityCategory,
    UnitOfIrradiance,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_LAST_PUSH,
    ATTR_PUSHED_AT,
    CONF_BAROMETRIC_PRESSURE_OFFSET,
    CONF_STATION_ID,
    DATA_COORDINATORS,
    DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .coordinator import SainlogicWeatherStationCoordinator


@dataclass(frozen=True, kw_only=True)
class WeatherStationSensorDescription(SensorEntityDescription):
    key: str


UV_INDEX_DEVICE_CLASS = getattr(SensorDeviceClass, "UV_INDEX", None)


SENSOR_DESCRIPTIONS: tuple[WeatherStationSensorDescription, ...] = (
    WeatherStationSensorDescription(
        key="dateutc",
        name="Reported At",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    WeatherStationSensorDescription(
        key="indoortempf",
        name="Indoor Temperature",
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="indoorhumidity",
        name="Indoor Humidity",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="tempf",
        name="Outdoor Temperature",
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="humidity",
        name="Outdoor Humidity",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.HUMIDITY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="dewptf",
        name="Dew Point",
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="windchillf",
        name="Wind Chill",
        native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="absbaromin",
        name="Absolute Pressure",
        native_unit_of_measurement=UnitOfPressure.INHG,
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="baromin",
        name="Barometric Pressure",
        native_unit_of_measurement=UnitOfPressure.INHG,
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="pressure_change_3h",
        name="Pressure Change (3h)",
        native_unit_of_measurement=UnitOfPressure.INHG,
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chart-line",
    ),
    WeatherStationSensorDescription(
        key="pressure_trend",
        name="Pressure Trend",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:trending-neutral",
    ),
    WeatherStationSensorDescription(
        key="windspeedmph",
        name="Wind Speed",
        native_unit_of_measurement=UnitOfSpeed.MILES_PER_HOUR,
        device_class=SensorDeviceClass.WIND_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="windgustmph",
        name="Wind Gust",
        native_unit_of_measurement=UnitOfSpeed.MILES_PER_HOUR,
        device_class=SensorDeviceClass.WIND_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="winddir",
        name="Wind Direction",
        native_unit_of_measurement="°",
        icon="mdi:compass",
    ),
    WeatherStationSensorDescription(
        key="windgustmph_10m",
        name="Max Wind Gust (10m)",
        native_unit_of_measurement=UnitOfSpeed.MILES_PER_HOUR,
        device_class=SensorDeviceClass.WIND_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="windspdmph_avg2m",
        name="Avg Wind Speed (2m)",
        native_unit_of_measurement=UnitOfSpeed.MILES_PER_HOUR,
        device_class=SensorDeviceClass.WIND_SPEED,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="winddir_avg2m",
        name="Avg Wind Direction (2m)",
        native_unit_of_measurement="°",
        icon="mdi:compass",
    ),
    WeatherStationSensorDescription(
        key="windgustdir_10m",
        name="Wind Gust Direction (10m)",
        native_unit_of_measurement="°",
        icon="mdi:compass",
    ),
    WeatherStationSensorDescription(
        key="rainin",
        name="Rain (Current)",
        native_unit_of_measurement="in",
        device_class=SensorDeviceClass.PRECIPITATION,
        icon="mdi:weather-rainy",
    ),
    WeatherStationSensorDescription(
        key="dailyrainin",
        name="Rain (Today)",
        native_unit_of_measurement="in",
        device_class=SensorDeviceClass.PRECIPITATION,
        icon="mdi:weather-rainy",
    ),
    WeatherStationSensorDescription(
        key="weeklyrainin",
        name="Rain (This Week)",
        native_unit_of_measurement="in",
        device_class=SensorDeviceClass.PRECIPITATION,
        icon="mdi:weather-rainy",
    ),
    WeatherStationSensorDescription(
        key="monthlyrainin",
        name="Rain (This Month)",
        native_unit_of_measurement="in",
        device_class=SensorDeviceClass.PRECIPITATION,
        icon="mdi:weather-rainy",
    ),
    WeatherStationSensorDescription(
        key="solarradiation",
        name="Solar Radiation",
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
        device_class=SensorDeviceClass.IRRADIANCE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WeatherStationSensorDescription(
        key="UV",
        name="UV",
        device_class=UV_INDEX_DEVICE_CLASS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:weather-sunny-alert",
    ),
)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SainlogicWeatherStationCoordinator = hass.data[DOMAIN][DATA_COORDINATORS][
        entry.entry_id
    ]
    async_add_entities(
        [
            SainlogicWeatherStationSensor(coordinator, entry, description)
            for description in SENSOR_DESCRIPTIONS
        ]
    )


class SainlogicWeatherStationSensor(
    CoordinatorEntity[SainlogicWeatherStationCoordinator], RestoreSensor, SensorEntity
):
    _attr_has_entity_name = True
    entity_description: WeatherStationSensorDescription

    def __init__(
        self,
        coordinator: SainlogicWeatherStationCoordinator,
        entry: ConfigEntry,
        description: WeatherStationSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._entry = entry
        self._restored_native_value: Any = None
        self._restored_attributes: dict[str, Any] = {}
        self._last_reported: tuple[bool, Any] | None = None
        self._attr_unique_id = (
            f"{entry.unique_id}_{_slugify_sensor_key(description.key)}"
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        if (sensor_data := await self.async_get_last_sensor_data()) is not None:
            self._restored_native_value = sensor_data.native_value
            if (
                self.entity_description.native_unit_of_measurement is None
                and sensor_data.native_unit_of_measurement is not None
            ):
                self._attr_native_unit_of_measurement = sensor_data.native_unit_of_measurement

        if (last_state := await self.async_get_last_state()) is not None:
            self._restored_attributes = dict(last_state.attributes)

    @callback
    def _handle_coordinator_update(self) -> None:
        # A fresh station upload does not necessarily change each sensor.
        # Avoid repeated HA state writes for unchanged sensor values.
        available = self.available
        state = (available, self.native_value if available else None)
        if state == self._last_reported:
            return
        self._last_reported = state
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return self.coordinator.has_fresh_data and (
            self.entity_description.key in (self.coordinator.data or {})
            or self._restored_native_value is not None
        )

    @property
    def native_value(self) -> Any:
        # Restored sensor data is useful for HA's restore mechanism, but is not
        # considered live. Do not expose it when no current push exists.
        if not self.coordinator.has_fresh_data:
            return None
        data = self.coordinator.data or {}
        if self.entity_description.key not in data:
            return self._restored_native_value

        value = data[self.entity_description.key]
        if self.entity_description.key == "baromin":
            # Coordinator values are raw. RestoreSensor's native value would
            # already include this calibration and must never be offset again.
            return _apply_barometric_pressure_offset(value, self._entry)
        return value

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.unique_id or self._entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=self._entry.data[CONF_NAME],
        )

    @property
    def icon(self) -> str | None:
        if self.entity_description.key != "pressure_trend":
            return self.entity_description.icon

        trend = self.native_value
        if trend == "rising":
            return "mdi:trending-up"
        if trend == "falling":
            return "mdi:trending-down"
        return "mdi:trending-neutral"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Keep last-upload diagnostics in one entity only, rather than writing
        # changing timestamp attributes onto every measurement sensor.
        if self.entity_description.key != "dateutc":
            return {}
        if not self.coordinator.has_fresh_data:
            return {}
        data = self.coordinator.data or {}
        return {
            ATTR_LAST_PUSH: data.get(ATTR_LAST_PUSH),
            ATTR_PUSHED_AT: data.get(ATTR_PUSHED_AT),
        }


def _slugify_sensor_key(sensor_key: str) -> str:
    return "".join(
        character.lower() if character.isalnum() else "_"
        for character in sensor_key
    )


def _apply_barometric_pressure_offset(value: Any, entry: ConfigEntry) -> Any:
    if not isinstance(value, (int, float)):
        return value

    offset = entry.data.get(
        CONF_BAROMETRIC_PRESSURE_OFFSET,
        DEFAULT_BAROMETRIC_PRESSURE_OFFSET,
    )
    if not isinstance(offset, (int, float)) or not math.isfinite(float(offset)):
        return value

    return round(float(value) + float(offset), 2)
