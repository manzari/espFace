# Home Assistant

The `espface` custom integration connects Home Assistant to espFace devices over WebSocket. It reads the UI the device describes and turns supported widgets into entities. Values arrive as push updates, so nothing is polled except the optional system info.

It is a fourth client next to the app, the web renderer and the fake device, and speaks the same protocol v1. It identifies itself as `client:"hub"` in `hello`. Firmware built with espFace 1.1.0 or newer counts such sessions in `face.hubs()`; 1.0.0 treats them like an app.

## Install

The integration needs Home Assistant 2026.10 or newer.

- **HACS**: open HACS, choose **Custom repositories** in the menu and add `https://github.com/manzari/espFace-homeassistant` with the type **Integration**. Download **espFace** and restart Home Assistant. HACS then offers updates whenever that repository changes.
- **Manual**: copy `custom_components/espface` from that repository (or `integrations/homeassistant/custom_components/espface` from the monorepo) into the `custom_components` folder of your Home Assistant configuration, so that `config/custom_components/espface/manifest.json` exists. Restart Home Assistant.

## Add a device

Devices on the same network announce `_espface._tcp` over mDNS. Home Assistant shows them under **Settings → Devices & services** as discovered; confirm to add one. A device whose protocol version is newer than the integration understands is not offered.

To add a device by address, choose **Add integration → espFace** and enter the host (IP address or `name.local`) and the port, 80 unless the sketch changed it.

Each device becomes one config entry, identified by the device id from `hello`. When a known device shows up at a new address, discovery updates the stored host and port. **Reconfigure** on the entry changes them by hand.

### PIN pairing

If the device has a PIN, the flow asks for it once. Home Assistant computes the HMAC from the device's nonce, receives a session token and stores only the token in the config entry. The PIN itself is not stored.

A wrong PIN shows the number of attempts left. After five wrong attempts the device refuses PINs for 60 seconds and the form shows the remaining seconds.

Tokens do not expire. A PIN change on the device (`sys pin.set`) or `sys revoke` deletes all tokens; Home Assistant then shows a reauthentication request for the entry. Enter the PIN again there. The integration does not retry with the old token in a loop.

## Entities

Entities are created from the `ui` message and named after the widget label (`lbl`), or the widget id when there is no label. The unique id is `<device id>_<widget id>`, so renaming a label in the sketch keeps the entity and its history.

| Widget | Entity | Notes |
|---|---|---|
| `gauge`, `progress` | sensor | numeric, state class measurement, unit from `unit` |
| `label`, `display` with `unit` | sensor | numeric, state class measurement |
| `label`, `display` without `unit` | sensor | text, shows whatever the device sends |
| `switch` | switch | with `ro`: binary sensor |
| `led` | binary sensor | with `rgb`: on when the color is not black, color in the `rgb_color` attribute |
| `slider` | number | slider mode, `min`, `max`, `step`, `unit`; with `ro`: sensor |
| `number` | number | box mode; with `ro`: sensor |
| `select` | select | with `ro`: enum sensor |
| `text`, `textarea` | text | max length is `maxlen`, at most 255; `re` becomes the pattern; with `ro`: sensor |
| `button` | button | sends `ev`; a `hold` button sends press, then release 200 ms later |

Other widget types (`chart`, `log`, `table`, `joystick`, `dpad`, `color`, `flags`, `datetime`, `clock`, `map`, `image`, `stream` and the layout types) get no entity in this version.

Details:

- A device class is set only where the unit names one quantity: °C, °F and K (temperature), V and mV (voltage), A and mA (current), W and kW (power), Wh and kWh (energy, state class total), hPa, mbar and Pa (pressure), lx (illuminance), dBm (signal strength), Hz (frequency). `%` and every other unit get none.
- A numeric sensor that receives a string shows unknown. A text value longer than 255 characters, or one that breaks the text entity's length or pattern, also shows unknown.
- Select options must be unique in Home Assistant. Repeated option labels get a numeric suffix, for example `Auto`, `Auto 2`.
- Entities are not optimistic. A command is sent as `set` or `ev`, and the state changes when the device echoes the accepted value. A value the device rejects (`err` 7) is logged and the entity keeps the device's value.
- `prop` messages update name, unit, range, step and options live. `vis:false` makes an entity unavailable; `dis:true` makes switches, numbers, selects, texts and buttons unavailable while sensors keep reporting.
- When the device sends a new `ui` (rebuild, reboot or reconnect), entities for new widgets are added and entities whose widget is gone or changed type are removed, including their registry entries.
- All entities are unavailable while the device is disconnected. The integration reconnects with the same backoff as the other clients: 500 ms doubling per attempt with ±25 % jitter, at most 30 s.

### Device and diagnostics

The device registry entry carries the device name, `espFace` as manufacturer, the firmware version from `hello` and a link to `http://<host>:<port>/`.

With the `info` capability the integration requests `sys info` every 60 seconds. The chip becomes the device model, the MAC address a device connection, and these diagnostic sensors appear:

| Sensor | Enabled by default |
|---|---|
| Wi-Fi signal (dBm) | yes |
| IP address | yes |
| Last boot (timestamp from uptime) | yes |
| Free heap | no |
| Reset reason | no |
| Connected clients | no |

With the `reboot` capability there is a restart button.

The diagnostics download of the config entry contains the UI model, the last values and `hello`. The session token and the values of `secret` text fields are redacted.

## Limits

- **One client slot.** Home Assistant stays connected and holds one of the device's sessions all the time. The limit is `ESPFACE_MAX_CLIENTS`, default 4, counted across all transports. With Home Assistant connected, three apps or browser tabs remain. A device that is full answers `err` 9; Home Assistant keeps retrying with backoff.
- **Firmware built with espFace 1.0.0 only delivers values of the first page.** From espFace 1.1.0 on, the device sends the values of every page when the client asks with `{"t":"page","all":true}`. Firmware built with 1.0.0 answers that request with `err` 6. The integration then keeps working with what arrives, and if the UI has more than one page it opens a repair issue asking for a firmware update. Entities for widgets on other pages stay unknown until then. The issue disappears after the device has been updated and reconnects. The version Home Assistant shows for the device is the sketch's own (`face.setVersion()`), which is the library version only when the sketch sets none.
- **Secret text fields and dialogs are not exposed.** The device sends the value of a `text` widget with `secret` in clear, and Home Assistant would store it in its history, so such widgets get no entity. Dialogs (`dlg`) are never answered by Home Assistant; answer them in the app or browser. Toasts, log lines and chart points are ignored.
- **No transport encryption.** The protocol has none (see [Security model](/guide/security)). The PIN never travels in clear, but the session token and every value do. Keep devices and Home Assistant on a trusted network.

## Development

The integration lives in `integrations/homeassistant/` with its own README. Everything runs in Docker:

```sh
integrations/homeassistant/scripts/test.sh            # ruff, client unit tests, HA tests, client against fake devices
integrations/homeassistant/scripts/test.sh hassfest   # Home Assistant's manifest and translation checks
```

The protocol client in `custom_components/espface/client/` has no Home Assistant imports, so it can later be published as its own Python package.
