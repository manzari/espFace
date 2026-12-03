# espFace for Home Assistant

Custom integration `espface` for [espFace](https://espface.manzari.dev) devices. An ESP32 sketch describes its controls with the espFace library; this integration reads that description and turns the widgets into Home Assistant entities. Devices are found over mDNS, paired with their PIN, and push their values over one WebSocket on the local network. There is no cloud service.

## Install

Needs Home Assistant 2026.10 or newer.

- **HACS**: open HACS, choose **Custom repositories** in the menu, add `https://github.com/manzari/espFace-homeassistant` with the type **Integration**, then download **espFace** and restart Home Assistant.
- **Manual**: copy `custom_components/espface` into the `custom_components` folder of your Home Assistant configuration and restart.

Discovered devices then appear under **Settings → Devices & services**. To add one by address, choose **Add integration → espFace** and enter host and port. A device with a PIN asks for it once; Home Assistant stores the session token, not the PIN.

Bluetooth LE through Home Assistant's Bluetooth adapters and ESPHome proxies is experimental: so far it has been tested against simulated devices only.

## Entities

| Widget | Entity |
|---|---|
| `gauge`, `progress`, `label`, `display` | sensor |
| `switch` | switch (read-only: binary sensor) |
| `led` | binary sensor |
| `slider`, `number` | number (read-only: sensor) |
| `select` | select (read-only: sensor) |
| `text`, `textarea` | text (read-only: sensor) |
| `button` | button |
| `flags` | one switch per option (read-only: binary sensors) |
| `color` | RGB light (read-only: sensor) |
| `datetime` | datetime, date or time (read-only: sensor) |
| `chart` | one sensor per series |
| `image` | image |
| `stream` | camera (MJPEG) |
| `log` | event |

Toasts and dialogs become events too, and the action `espface.answer_dialog` answers a dialog from an automation. A sketch can set the device class, state class and category of an entity, or hide it, with the `ha` hint. With the device's `info` and `reboot` capabilities there are diagnostic sensors (Wi-Fi signal, IP address, last boot and more) and a restart button. A sketch that names its GitHub repository gets a firmware update entity; it is disabled by default and contacts GitHub only once enabled.

## Limits

- Home Assistant stays connected and holds one of the device's client slots (`ESPFACE_MAX_CLIENTS`, default 4).
- Firmware built with espFace 1.0.0 only delivers the values of the first page; rebuild it with espFace 1.1.0 or newer.
- `secret` text fields get no entity. Home Assistant answers a dialog only through `espface.answer_dialog`.
- Events are limited to a burst of 10, then 1 per second per entity. Log history replayed on connect fires no events.
- The protocol has no transport encryption. Keep devices and Home Assistant on a trusted network.

Full documentation: <https://espface.manzari.dev/docs/guide/home-assistant>

## Source

This repository is generated from `integrations/homeassistant/` of the espFace monorepo, <https://git.hauptstadt.monster/manzari/espFace> (mirror: <https://github.com/manzari/espFace>). Development, tests and the changelog live there; commits here are written by its `tools/release/split-ha.sh`.

License: MIT.
