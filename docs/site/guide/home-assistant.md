# Home Assistant

The `espface` custom integration connects Home Assistant to espFace devices over WebSocket or, experimentally, over [Bluetooth LE](#bluetooth-experimental). It reads the UI the device describes and turns supported widgets into entities. Values arrive as push updates, so nothing is polled except the optional system info.

It is a fourth client next to the app, the web renderer and the fake device, and speaks the same protocol v1. It identifies itself as `client:"hub"` in `hello`. Firmware built with espFace 1.1.0 or newer counts such sessions in `face.hubs()`; 1.0.0 treats them like an app.

## Install

The integration needs Home Assistant 2026.10 or newer.

- **HACS**: open HACS, choose **Custom repositories** in the menu and add `https://github.com/manzari/espFace-homeassistant` with the type **Integration**. Download **espFace** and restart Home Assistant. HACS then offers updates whenever that repository changes.
- **Manual**: copy `custom_components/espface` from that repository (or `integrations/homeassistant/custom_components/espface` from the monorepo) into the `custom_components` folder of your Home Assistant configuration, so that `config/custom_components/espface/manifest.json` exists. Restart Home Assistant.

## Add a device

Devices on the same network announce `_espface._tcp` over mDNS. Home Assistant shows them under **Settings → Devices & services** as discovered; confirm to add one. A device whose protocol version is newer than the integration understands is not offered.

To add a device by address, choose **Add integration → espFace** and enter the host (IP address or `name.local`) and the port, 80 unless the sketch changed it. When Home Assistant has a Bluetooth adapter or proxy that can connect, the dialog first asks for **Network** or **Bluetooth**; see [Bluetooth](#bluetooth-experimental).

Each device becomes one config entry, identified by the device id from `hello`, whichever way it is reached. When a known device shows up at a new address, discovery updates the stored host and port. **Reconfigure** on the entry changes them by hand.

### PIN pairing

If the device has a PIN, the flow asks for it once. Home Assistant computes the HMAC from the device's nonce, receives a session token and stores only the token in the config entry. The PIN itself is not stored.

A wrong PIN shows the number of attempts left. After five wrong attempts the device refuses PINs for 60 seconds and the form shows the remaining seconds.

Tokens do not expire. A PIN change on the device (`sys pin.set`) or `sys revoke` deletes all tokens; Home Assistant then shows a reauthentication request for the entry. Enter the PIN again there. The integration does not retry with the old token in a loop.

## Bluetooth (experimental)

::: warning Experimental
The Bluetooth transport has been tested against simulated devices only, not yet against real radios. Use the network where you can.
:::

Home Assistant reaches a device with [BLE](/guide/transports#ble) enabled through its own [Bluetooth integration](https://www.home-assistant.io/integrations/bluetooth/): a local adapter or an ESPHome Bluetooth proxy, whichever can open a connection. Passive-only scanners do not count.

### Adding a Bluetooth device

- **Discovery**: a device that advertises the espFace service shows up as discovered. Home Assistant connects for a moment to read the name and the device id (the same info characteristic scanners use), so a device that is already configured is not offered again. Confirm, then enter the PIN if the device has one.
- **By hand**: **Add integration → espFace → Bluetooth** lists the espFace devices Home Assistant currently hears that are not configured yet.

A device is one entry, either over the network or over Bluetooth. Adding it the other way aborts with "already configured" and leaves the entry as it is, and network discovery never touches a Bluetooth entry. To switch, delete the entry and add the device again. **Reconfigure** on a Bluetooth entry picks another Bluetooth address for the same device; it checks the device id and asks for the PIN only when the stored token no longer works.

### Connection

- A device that is out of range when Home Assistant starts leaves the entry in retry. The next advertisement Home Assistant hears from it loads the entry.
- When the link drops, the entities become unavailable and Home Assistant reconnects as soon as the device advertises again. It does not keep connecting in between.
- A dead link is detected by the Bluetooth link layer (supervision timeout) or a failed write, as in the app. There are no pings over Bluetooth.

### Bluetooth limits

- **Two centrals.** The device accepts `ESPFACE_BLE_MAX_CONN` (2) Bluetooth connections and Home Assistant holds one of them all the time, so one phone remains over Bluetooth. The session also counts against `ESPFACE_MAX_CLIENTS`.
- **Proxy slots.** An ESPHome proxy has few connection slots (three by default), and every espFace device keeps one busy.
- **Firmware.** Use firmware newer than espFace 1.1.0. Up to 1.1.0 the device sends Bluetooth packets that are 2 bytes too long, and its Bluetooth stack cuts them, so a message that does not fit one packet arrives damaged. That includes nearly every `ui`.
- **Throughput.** Data moves in packets of the negotiated MTU, at least 18 bytes of payload each. A large `ui` takes noticeably longer than over Wi-Fi, more so through a proxy. Messages to the device are capped at 2048 bytes as on every transport; a message from the device larger than 64 KiB is dropped.
- **Images and streams** with a relative `src` have no host to resolve against, so their entities are unavailable. Absolute `http`/`https` and `data:` sources work.
- **Device registry**: no link to a web page; the Bluetooth address is the device connection.
- **Firmware updates** work through `ota.url` as described below, provided the device has Wi-Fi to download the image.
- **No encryption.** espFace does not pair or bond over Bluetooth; the same [security model](/guide/security) as on the network applies.

## Entities

Entities are created from the `ui` message and named after the widget label (`lbl`), or the widget id when there is no label. The unique id is `<device id>_<widget id>`, so renaming a label in the sketch keeps the entity and its history. Widgets that become several entities (`flags`, `chart`) use `<device id>_<widget id>-<option or series>`.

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
| `flags` | one switch per option | named "label option"; empty options get none; with `ro`: one binary sensor per option |
| `color` | light (RGB) | with `ro`: sensor with the color as `#rrggbb` |
| `datetime` | datetime, date or time, after `mode` | with `ro`: timestamp, date or time sensor |
| `chart` | one sensor per series | named "label series label", unit from `unit`, state class measurement |
| `image` | image | |
| `stream` | camera | MJPEG |
| `log` | event | see [Events](#events) |

`table`, `map`, `clock`, `joystick`, `dpad`, `textblock` and the layout types (`page`, `group`, `row`, `header`, `spacer`) get no entity.

Details:

- A device class is set only where the unit names one quantity: °C, °F and K (temperature), V and mV (voltage), A and mA (current), W and kW (power), Wh and kWh (energy, state class total), hPa, mbar and Pa (pressure), lx (illuminance), dBm (signal strength), Hz (frequency). `%` and every other unit get none. The [`ha` hint](#the-ha-hint) sets one explicitly.
- A numeric sensor that receives a string shows unknown. A text value longer than 255 characters, or one that breaks the text entity's length or pattern, also shows unknown.
- Select options must be unique in Home Assistant. Repeated option labels get a numeric suffix, for example `Auto`, `Auto 2`.
- Entities are not optimistic. A command is sent as `set` or `ev`, and the state changes when the device echoes the accepted value. A value the device rejects (`err` 7) is logged and the entity keeps the device's value.
- `flags`: switching one option sends the device's last mask with that one bit changed.
- `color`: the light is on when the value is not black. Brightness is the largest channel and the color is the value at full brightness, so `0x402010` is brightness 64 with color (255, 128, 64). A color set without a brightness keeps the current brightness: (10, 200, 30) at brightness 255 is stored as (13, 255, 38). Turning off sends 0. Turning on without a color restores the last color that was not black, or white if Home Assistant has not seen one since it started.
- `datetime` values follow the web renderer: unix seconds in `datetime` mode, local midnight in unix seconds in `date` mode, seconds since local midnight in `time` mode. "Local" is Home Assistant's time zone, which it sends to the device in `time`.
- `chart` sensors take the newest point of their series and write their state at most once per second; a faster series shows the newest value when the second is over. Chart points are not replayed on connect, so a series stays unknown until the device sends its next point.
- `image` and `stream` resolve `src` like the web renderer: a relative path against `http://<host>:<port>/`, or an absolute `http`/`https` URL. An image may also be a `data:` URL. Home Assistant fetches images and the MJPEG stream itself, so the source must be reachable from Home Assistant, not only from a browser. Without a usable `src` the entity is unavailable. A `prop` that changes `src` makes the image entity report a new image. A device added over Bluetooth has no host, so a relative `src` is not usable there.
- `prop` messages update name, unit, range, step, options and sources live. `vis:false` makes an entity unavailable; `dis:true` makes control entities (switch, number, select, text, button, light, datetime, date, time) unavailable while sensors keep reporting.
- When the device sends a new `ui` (rebuild, reboot or reconnect), entities for new widgets are added and entities whose widget is gone or changed type are removed, including their registry entries.
- All entities are unavailable while the device is disconnected. The integration reconnects with the same backoff as the other clients: 500 ms doubling per attempt with ±25 % jitter, at most 30 s.

### The `ha` hint

A sketch can tell Home Assistant how to map a widget with the `ha` prop: `.ha(deviceClass, stateClass)`, `.haCategory(cat)` and `.haHide()` in the library (see the firmware README). Drawing clients ignore it.

```cpp
ui.gauge("hum", "Humidity", 0, 100, "%").ha("humidity", "measurement");
ui.gauge("bat", "Battery", 0, 100, "%").ha("battery").haCategory("diag");
ui.led("door", "Front door").ha("door");
ui.button("flush", "Flush").haHide();
```

- `dc`, the device class, uses Home Assistant's names. It is applied only where it fits: a binary sensor, switch, button or event class on that platform; a sensor or number class only on numeric entities and only together with a unit Home Assistant accepts for that class (`humidity` needs `%`, `temperature` needs °C, °F or K). A class that does not fit is ignored and logged at debug level, so Home Assistant never warns about the entity. A fitting class takes precedence over the class derived from the unit.
- `sc`, the state class (`measurement`, `total`, `total_increasing`), applies to numeric sensors when the device class allows it.
- `cat` puts the entity under the device's configuration (`config`) or diagnostic (`diag`) entities. Home Assistant does not allow `config` on sensors and binary sensors, so it is dropped there.
- `hide` creates no entity for the widget, for every entity it would have had.
- A `prop` that changes `ha` takes effect at once. The entity keeps its entity id and registry settings (name, area, enabled state); with `hide` it is removed, and it comes back when the hint no longer hides it.

## Events

Event entities fire when the device sends something that is not a value:

| Entity | Event types | Attributes | From |
|---|---|---|---|
| Notification | `info`, `warn`, `err` | `message` | `face.toast()` |
| one per `log` widget, named after it | `line` | `message`, `color` | `face.log(logId, msg, color)` |
| Console (diagnostic, disabled by default) | `line` | `message`, `color` | `face.log(msg)` without a log widget |
| Dialog | `confirm`, `prompt`, `closed` | `dialog_id`, `title`, `message`, `default`, `timeout` | `ui.confirm()`, `ui.prompt()` |

- Lines the device replays when Home Assistant connects (the history of `log` widgets) never fire. Only lines sent after the connection was set up do.
- A dialog that is open when Home Assistant connects fires once. A reconnect does not fire it again; if it was answered or timed out while Home Assistant was away, `closed` fires after the reconnect.
- `closed` fires whenever the device closes a dialog: answered in any client, timed out, or closed by the sketch. It carries the same attributes as the dialog it closes.
- Notification, log and console entities fire at most 10 events in a burst and then 1 per second each; the rest is dropped, so a chatty sketch cannot flood Home Assistant's state machine and recorder. The next event that fires carries `dropped`, the number of events skipped. Dialog events are not limited.

### Answering a dialog

Home Assistant never answers a dialog on its own. The action `espface.answer_dialog` answers one:

| Field | Required | Meaning |
|---|---|---|
| `device_id` | yes | the espFace device |
| `ok` | yes | `true` confirms (OK), `false` cancels |
| `value` | no | the answer to a `prompt`; a confirmed prompt without `value` sends the dialog's default |
| `dialog_id` | no | which dialog; default is the newest open one |

The action fails with a message when the device is not connected or has no such open dialog. Example, confirming the sketch's `flush` dialog whenever it opens:

```yaml
automation:
  - alias: Confirm boiler flush
    triggers:
      - trigger: state
        entity_id: event.boiler_dialog
        not_from: [unavailable, unknown]
    conditions:
      - condition: template
        value_template: >
          {{ trigger.to_state.attributes.event_type == 'confirm'
             and trigger.to_state.attributes.dialog_id == 'flush' }}
    actions:
      - action: espface.answer_dialog
        data:
          device_id: "{{ device_id('event.boiler_dialog') }}"
          dialog_id: flush
          ok: true
```

## Firmware updates

When the sketch sets a GitHub repository (`face.setRepo("owner/repo")`) and the device has the `info` capability, the device gets a firmware update entity. It is **disabled by default**: enabling it is the opt-in to contact GitHub, and while it is disabled Home Assistant sends no request.

Once enabled, Home Assistant asks `https://api.github.com/repos/<owner>/<repo>/releases/latest` when the entity is added and every 6 hours. GitHub sees the repository name, Home Assistant's user agent and your public IP address; no credentials and nothing else about the device are sent. The entity compares the device's firmware version from `hello` with the release tag the same way the web renderer does, and links the release page.

Installing needs the `otaurl` capability and a release asset whose name ends in `.bin` (the first one is used). Install sends `sys ota.url` with that asset's download URL; the device downloads the image from GitHub itself, so it needs internet access, and reports progress, which the entity shows. A failure reported by the device (`ota.done` with `ok:false`, or `err` 10) shows as an error with the device's message. Without `otaurl` the entity only reports new versions.

GitHub errors and rate limits are logged once at debug level; the entity keeps the last result until a later check succeeds.

## Device and diagnostics

The device registry entry carries the device name, `espFace` as manufacturer, the firmware version from `hello` and a link to `http://<host>:<port>/`. A device added over Bluetooth has no link; its Bluetooth address is a device connection instead.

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

The diagnostics download of the config entry contains the UI model, the last values, the newest chart points, open dialogs, the OTA state and `hello`. The session token and the values of `secret` text fields are redacted.

## Limits

- **One client slot.** Home Assistant stays connected and holds one of the device's sessions all the time. The limit is `ESPFACE_MAX_CLIENTS`, default 4, counted across all transports. With Home Assistant connected, three apps or browser tabs remain. A device that is full answers `err` 9; Home Assistant keeps retrying with backoff.
- **Firmware built with espFace 1.0.0 only delivers values of the first page.** From espFace 1.1.0 on, the device sends the values of every page when the client asks with `{"t":"page","all":true}`. Firmware built with 1.0.0 answers that request with `err` 6. The integration then keeps working with what arrives, and if the UI has more than one page it opens a repair issue asking for a firmware update. Entities for widgets on other pages stay unknown until then. The issue disappears after the device has been updated and reconnects. The version Home Assistant shows for the device is the sketch's own (`face.setVersion()`), which is the library version only when the sketch sets none.
- **Secret text fields are not exposed.** The device sends the value of a `text` widget with `secret` in clear, and Home Assistant would store it in its history, so such widgets get no entity.
- **Events are rate limited** to a burst of 10, then 1 per second per entity (see [Events](#events)). Log history and chart history are not imported.
- **No transport encryption.** The protocol has none (see [Security model](/guide/security)). The PIN never travels in clear, but the session token and every value do. Keep devices and Home Assistant on a trusted network.

## Development

The integration lives in `integrations/homeassistant/` with its own README. Everything runs in Docker:

```sh
integrations/homeassistant/scripts/test.sh            # ruff, client unit tests, HA tests, client against fake devices
integrations/homeassistant/scripts/test.sh hassfest   # Home Assistant's manifest and translation checks
```

The protocol client in `custom_components/espface/client/` has no Home Assistant imports, so it can later be published as its own Python package. Its Bluetooth transport uses `bleak` types; finding and connecting the device through Home Assistant's Bluetooth stack happens in `ble.py` outside it.
