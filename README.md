# Sainlogic Weather Station for Home Assistant

Receive Weather Underground-compatible uploads from a Sainlogic weather station on your local network. The integration creates sensor and weather entities and marks stale readings unavailable after 20 minutes without a fresh upload.

## Installation

1. In HACS (Home Assistant Marketplace), add `https://github.com/JOHLC/HA-Sainlogic-Weather-Station` as a custom repository with the **Integration** category.
2. Install **Sainlogic Weather Station** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Sainlogic Weather Station**. Enter the station ID and upload password. Existing manual installations can keep their config entries.
4. Route uploads to Home Assistant using the option below that matches your station.

## Route station uploads

Check the station or its companion app for a **custom upload server** setting. The station must send a Weather Underground-compatible GET request to `/weatherstation/updateweatherstation.php` with the station ID and upload password you entered in Home Assistant.

- **If you can set the upload URL**, enter the full address of your Home Assistant endpoint, for example `http://homeassistant.local:8123/weatherstation/updateweatherstation.php`. Use the hostname, protocol, and port your station can actually reach. If the app has separate server and path fields, enter those parts separately.
- **If the upload destination is fixed**, entering the credentials in Home Assistant alone won’t redirect uploads. The maintainer’s station needed a local DNS rewrite for its upload hostname. A DNS rewrite changes where that hostname resolves. The receiving server or reverse proxy still needs to accept the protocol, port, and path the station already uses. On routers that support it, a destination NAT rule limited to the station’s traffic can instead redirect the destination address and port. Neither method rewrites the URL path or satisfies certificate validation for a fixed HTTPS hostname.

Router, DNS, and proxy configuration are managed by the network owner and are outside this project’s support scope. For device-specific guidance, search for [local DNS rewrite for a weather station upload hostname](https://www.google.com/search?q=local+DNS+rewrite+weather+station+upload+hostname) or [destination NAT for a single LAN device](https://www.google.com/search?q=destination+NAT+redirect+traffic+from+one+LAN+device), adding your router or DNS server model. Scope any redirect to the station where possible. If you enable forwarding, Home Assistant itself must still reach the real Weather Underground server.

**Verify the route** by waiting for the station’s next upload and checking that a station reading updates in Home Assistant. The endpoint returns `success` to the uploader when it accepts an observation.

## Optional Weather Underground services

Enable forwarding to mirror accepted uploads to Weather Underground using the configured station credentials. Supply a Weather Underground API key for the optional five-day forecast. Local observations work independently of both options. A barometric pressure calibration offset can be configured in inches of mercury.

## Support

When [reporting an issue](https://github.com/JOHLC/HA-Sainlogic-Weather-Station/issues), include the integration version, Home Assistant version and station model. Redact passwords, API keys and upload URLs containing credentials. The integration is available under the [MIT License](LICENSE).
