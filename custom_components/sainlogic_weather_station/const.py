from __future__ import annotations

from datetime import timedelta
from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "sainlogic_weather_station"
NAME: Final = "Sainlogic Weather Station"

PLATFORMS: Final[list[Platform]] = [Platform.SENSOR, Platform.WEATHER]

CONF_STATION_ID: Final = "station_id"
CONF_BAROMETRIC_PRESSURE_OFFSET: Final = "barometric_pressure_offset"
CONF_FORWARD_TO_WUNDERGROUND: Final = "forward_to_wunderground"
CONF_WUNDERGROUND_API_KEY: Final = "wunderground_api_key"
DEFAULT_BAROMETRIC_PRESSURE_OFFSET: Final = 0.0

DATA_COORDINATORS: Final = "coordinators"
DATA_STATION_INDEX: Final = "station_index"
DATA_VIEW_REGISTERED: Final = "view_registered"

ATTR_LAST_PUSH: Final = "last_push"
ATTR_PUSHED_AT: Final = "pushed_at"
MAX_ACCEPTED_STATION_TIMESTAMP_SKEW: Final = timedelta(hours=6)
STATION_STALE_AFTER: Final = timedelta(minutes=20)
RECENT_PRECIPITATION_WINDOW: Final = timedelta(minutes=10)
RECENT_LIGHTNING_WINDOW: Final = timedelta(minutes=30)

INGEST_PATH: Final = "/weatherstation/updateweatherstation.php"
INGEST_NAME: Final = "sainlogic_weather_station:updateweatherstation"
SUCCESS_BODY: Final = "success\n"
WUNDERGROUND_UPDATE_URL: Final = (
    "https://rtupdate.wunderground.com/weatherstation/updateweatherstation.php"
)
WUNDERGROUND_API_CURRENT_URL: Final = (
    "https://api.weather.com/v2/pws/observations/current"
)
WUNDERGROUND_API_FORECAST_URL: Final = (
    "https://api.weather.com/v3/wx/forecast/daily/5day"
)

REQUEST_FIELD_STATION_ID: Final = "ID"
REQUEST_FIELD_PASSWORD: Final = "PASSWORD"
REQUEST_FIELD_ACTION: Final = "action"
REQUEST_FIELD_REALTIME: Final = "realtime"
REQUEST_FIELD_RTFREQ: Final = "rtfreq"
REQUEST_FIELD_DATEUTC: Final = "dateutc"

NON_SENSOR_REQUEST_FIELDS: Final[frozenset[str]] = frozenset(
    {
        REQUEST_FIELD_STATION_ID,
        REQUEST_FIELD_PASSWORD,
        REQUEST_FIELD_ACTION,
        REQUEST_FIELD_REALTIME,
        REQUEST_FIELD_RTFREQ,
    }
)

DEFAULT_SENSOR_KEYS: Final[tuple[str, ...]] = (
    REQUEST_FIELD_DATEUTC,
    "indoortempf",
    "indoorhumidity",
    "tempf",
    "humidity",
    "dewptf",
    "windchillf",
    "absbaromin",
    "baromin",
    "windspeedmph",
    "windgustmph",
    "winddir",
    "windgustmph_10m",
    "windspdmph_avg2m",
    "winddir_avg2m",
    "windgustdir_10m",
    "rainin",
    "dailyrainin",
    "weeklyrainin",
    "monthlyrainin",
    "solarradiation",
    "UV",
)

WEATHER_ONLY_KEYS: Final[tuple[str, ...]] = (
    "rainratein",
    "hourlyrainin",
    "eventrainin",
    "lightning_day",
    "lightning",
    "lightning_strike_count",
    "hailin",
    "hailratein",
    "cloudcover",
    "cloud_coverage",
    "visibility",
    "visibilitymi",
    "ozone",
    "feelslikef",
    "heatindexf",
)

ACCEPTED_PAYLOAD_KEYS: Final[frozenset[str]] = frozenset(
    (*DEFAULT_SENSOR_KEYS, *WEATHER_ONLY_KEYS)
)

MANUFACTURER: Final = "Sainlogic"
MODEL: Final = "Weather Station FT0310"
