# Sainlogic Weather Station for Home Assistant

Receive Weather Underground-compatible uploads from a Sainlogic weather station on your local network. The integration creates sensor and weather entities and marks stale readings unavailable after 20 minutes without a fresh upload.

## Installation

1. In HACS (Home Assistant Marketplace), add `https://github.com/JOHLC/HA-Sainlogic-Weather-Station` as a custom repository with the **Integration** category.
2. Install **Sainlogic Weather Station** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Sainlogic Weather Station**. Enter the station ID and upload password. Existing manual installations can keep their config entries.
4. Configure the station or its local upload relay to send Weather Underground-compatible GET requests to Home Assistant at `/weatherstation/updateweatherstation.php`. Use the same station ID and upload password. The endpoint returns `success` for an accepted upload.

## Optional Weather Underground services

Enable forwarding to mirror accepted uploads to Weather Underground using the configured station credentials. Supply a Weather Underground API key for the optional five-day forecast. Local observations work independently of both options. A barometric pressure calibration offset can be configured in inches of mercury.

## Support

When [reporting an issue](https://github.com/JOHLC/HA-Sainlogic-Weather-Station/issues), include the integration version, Home Assistant version and station model. Redact passwords, API keys and upload URLs containing credentials. The integration is available under the [MIT License](LICENSE).
