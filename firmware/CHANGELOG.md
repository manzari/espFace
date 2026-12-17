# espFace library changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Version numbers never contain the digit 4.
Project-wide notes: https://git.hauptstadt.monster/manzari/espFace/src/branch/main/CHANGELOG.md

## [Unreleased]

## [1.2.0] - 2026-12-17

### Fixed
- BLE packets fit the ATT value limit (payload MTU-5 instead of MTU-3). A full packet was 2 bytes longer than a
  notification can carry and NimBLE truncates it, which corrupted a device message longer than one packet
  (507 bytes at MTU 512).
- A session opened in the same `loop()` pass in which the millisecond counter ticked was closed at once with
  "auth timeout". It hit the first connection to a PIN device now and then, on every transport.

### Added
- Encrypted channel (protocol v1 addition, PROTOCOL.md section 8). A client that asks for it in `hello` gets a
  Noise handshake (X25519, ChaCha20-Poly1305, SHA-256) and every later frame sealed, on WebSocket, BLE and stream
  transports alike, OTA data included. A reconnect is keyed with the session token, which is then never sent;
  first pairing and devices without a PIN use an unauthenticated exchange. Older clients keep working in
  plaintext. `face.requireEncryption()` refuses them (`err` 11) and switches the plain-http `POST /update` off.
  `ClientInfo::encrypted` reports the kind of session to `onConnect`. `-DESPFACE_NO_ENC` builds without it.
  Flash: about 7 KB (Minimal on esp32dev: 6804 bytes).
- Hub hints: `.ha(deviceClass, stateClass)`, `.haCategory("config"|"diag")` and `.haHide()` on a widget, and the
  same calls on `ui.prop(id)`, send the new optional `ha` prop (protocol v1 addition). Automation hubs such as the
  Home Assistant integration use it for the entity's device class, state class and category, or create no entity;
  the apps and the web renderer ignore it.
- `face.allowOrigin(origin)`: one more web origin that may open the WebSocket and use `POST /update`.

### Changed
- Web origin check: the WebSocket upgrade and `POST /update` are refused for a web page that is not the device's
  own, on localhost, or the hosted renderer (`ESPFACE_RENDERER_ORIGIN`). A web site open in a browser on the same
  network can no longer talk to the device. Clients that are not browsers are not affected. A self-hosted renderer
  page needs `face.allowOrigin("https://your.host")`; `"*"` turns the check off.
- The PIN lockout grows: each further lockout in a row lasts twice as long, from 60 s up to one hour. A correct
  PIN or six hours without a wrong answer start over.

## [1.1.0] - 2026-12-02

### Added
- Hub clients: a `hello` with `client:"hub"` (an automation controller such as Home Assistant) sets
  `ClientInfo.isHub`, and `face.hubs()` counts those sessions, so people watching are `clients() - hubs()`.
- `{"t":"page","all":true}`: the session gets the values of every page, starting with a full `upd`, until it sends
  `page` with an `id` again.

### Fixed
- The WebSocket server initialised the network stack itself before opening its socket. Without this `begin()`
  before `wifi().autoConnect()` asserted in lwIP (`xQueueSemaphoreTake`) and boot-looped, seen on the ESP32-C6.

### Changed
- The web renderer is always served from flash at `/r/1/` (about 60 KB gzipped, no RAM; browsers revalidate it by
  ETag). The bootstrap page loads it from the device, so the web UI and the captive portal work without internet.
  `ESPFACE_EMBED_WEB` and the `EmbeddedWeb` example are gone, it is the default now.
- `reboot`, `pin.set` and `revoke` honour the `reboot` and `pin` capabilities: `core().removeCap("pin")` /
  `removeCap("reboot")` switch them off at runtime (err 8, clients hide the page), `addCap` restores them.
  `POST /update` answers 404 while the `ota` capability is withdrawn (`enableOta(false)`).

### Removed
- `ESPFACE_RENDERER_HOST` and `EspFace::setRendererHost()`: the bootstrap page no longer loads anything from a host
  (the setter never had an effect in 1.0.0).

## [1.0.0] - 2026-10-14

First public release, protocol v1.

### Added
- UI builder: pages, groups, rows and 30 widget types (label, button with hold, switch, slider, number with spin,
  text, textarea, select, flags, color, datetime, joystick, dpad, gauge, progress, display, led, chart, log, table,
  image, stream, clock, map, textblock, header, spacer, group, page, row).
- Values and events (`upd`, `set`, `ev`), chart points, logs with history replay, toasts, device dialogs, `prop`
  updates (show/hide, labels, ranges), persisted inputs in NVS, multiple UIs, connect/disconnect/reboot callbacks.
- PIN pairing with HMAC-SHA256, session tokens and lockout.
- Transports: WebSocket, NimBLE (chunked, MTU 512, 2 centrals), UART/USB CDC streams, Bluetooth Classic SPP
  (`ESPFACE_BT_CLASSIC`), `face.enableWs(false)`, `face.logTo()`.
- System features: captive portal and WiFi provisioning, OTA push, `ota.url` and `POST /update`, device info and
  reboot reason, NTP helper, direct ntfy notifications, PIN change, bootstrap page loading the renderer from
  `ESPFACE_RENDERER_HOST` (default `https://espface.manzari.dev`, `/r/1/`).
- Supported chips: ESP32, ESP32-S2, ESP32-S3, ESP32-C3 (ESP32-C6 on the pioarduino platform).
- Examples: Minimal, FullDemo, EmbeddedWeb, Notify, BleOnly, SerialOnly, Provisioning, BtClassic.
