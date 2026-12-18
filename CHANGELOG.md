# Changelog

All notable changes to espFace are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html), with one house rule: version numbers never contain the
digit 4 (0.3.0 is followed by 0.5.0, 1.3.x by 1.5.0).

Component notes shown by registries: [`firmware/CHANGELOG.md`](firmware/CHANGELOG.md) (Arduino library, PlatformIO),
the mobile app's store notes in `apps/mobile/`.

## [Unreleased]

### Mobile app
- Version 1.3.1, build 3 (Android versionCodes 30 to 33), an app-only release: firmware, web renderer, fake device and
  Home Assistant integration stay at 1.2.0.
- Demo devices. Seven taps on the app name on the start page add "Demo greenhouse" and "Demo boiler" under "Demo".
  The app plays both itself: they speak protocol v1 over the encrypted channel behind the `Transport` interface,
  so session, codec, store and widgets run the same code as with hardware. The greenhouse shows every widget
  type, with a camera that pans and tilts, a bed plan and a "Try it" page for dialogs, toasts, prop changes and a
  connection loss. The boiler is the first page of the fake device's demo UI. System pages work on invented data,
  including reboot, both firmware updates, PIN pairing and the lockout. Nothing leaves the phone except map
  tiles; image and camera come from a server on the loopback address that runs only while the device is open.
  State is kept in memory and starts over with the app or when the entry is removed. Off in builds with a locked
  device list or a fixed project.
- Store and landing page screenshots are rendered from the demo devices, with a fixed clock and seed, so a second
  run writes the same files.
- The `clock` widget takes the time from the store's clock instead of asking the system itself.
- CI validates every message the demo devices send in their tests against the protocol schema.

## [1.2.0] - 2026-12-17

### Protocol
- Optional common widget prop `ha` with `dc`, `sc`, `cat` and `hide`: a hint that tells an automation hub which
  device class, state class and entity category a widget maps to, or to create no entity for it. Drawing clients
  ignore it; it may also arrive in `prop`.
- Encrypted channel as a v1 addition (PROTOCOL.md section 8). A client offers a key exchange in `hello` (`kx`), the
  device answers with the new `kx` message, and every later message travels in sealed records on all transports:
  a WebSocket binary frame, a BLE message, or a `~` line in base64 on a stream. Two methods: `nn`
  (`Noise_NN_25519_ChaChaPoly_SHA256`) for pairing and devices without a PIN, with the PIN answer bound to the
  handshake hash, and `psk` (`Noise_NNpsk0`) keyed with the session token for reconnects, so the token is no longer
  sent. `err` 11 "encryption required". Devices and clients without the channel keep working with each other and
  with the new ones. Test vectors for the primitives, both handshakes and the records are in
  `protocol/enc/vectors.json`, generated and checked by `protocol/enc/gen.mjs`.
- The PIN lockout may grow: 60 s is the first one, and `lock` reports whatever the device chose.

### Firmware
- Fixed: BLE packets fit the ATT value limit (payload MTU-5 instead of MTU-3). A full packet was 2 bytes longer
  than a notification can carry and the BLE stack truncates it, which corrupts a device message longer than one
  packet (507 bytes at MTU 512).
- `.ha(deviceClass, stateClass)`, `.haCategory("config"|"diag")` and `.haHide()` on a widget and on `ui.prop(id)`
  send the `ha` hint.
- Fixed: `tools/ci-build.sh` keeps a fork platform (ESP32-C6 on pioarduino) in its own PlatformIO core directory.
  In a shared one the fork was picked for every board afterwards, which inflated the esp32dev builds until the
  BleOnly example no longer fitted, and broke the C6 toolchain install.
- Encrypted channel on WebSocket, BLE and stream transports, OTA data included. Older clients keep working in
  plaintext; `face.requireEncryption()` refuses them and switches the plain-http `POST /update` off.
  `ClientInfo::encrypted` tells which kind a session is. About 7 KB of flash, and `-DESPFACE_NO_ENC` leaves it
  out. The footprint budget of the Minimal example went from 122383 to 129750 bytes for it.
- Web origin check. The WebSocket upgrade and `POST /update` are refused for a web page that is not the device's
  own, on localhost, or the hosted renderer, so a web site open in a browser on the same network can no longer
  talk to the device. `face.allowOrigin()` adds origins, `"*"` turns the check off. Clients that are not browsers
  are not affected. **A self-hosted renderer page now needs `face.allowOrigin("https://your.host")` in the sketch.**
- The PIN lockout grows: each further lockout in a row lasts twice as long, from 60 s up to one hour. A correct
  PIN or six hours without a wrong answer start over.
- Fixed: a session opened in the same `loop()` pass in which the millisecond counter ticked was closed at once
  with "auth timeout". It hit the first connection to a PIN device now and then, on every transport.

### Web renderer
- Encrypted channel, with X25519 and ChaCha20-Poly1305 in the bundle (about 2 KB gzipped) because device pages are
  plain http, where Web Crypto is not available. The system page shows whether the connection is encrypted. A
  device that encrypted before and now answers in plaintext gets a "Connection is not encrypted" dialog instead of
  a session. The page itself still loads over http, so this protects a browser session against listeners only.

### Mobile app
- Version 1.2.0, build 2 (Android versionCodes 20 to 23). The app had no release 1.1.0.
- Fixed: BLE packets fit the ATT value limit (payload MTU-5 instead of MTU-3); a full packet to the device was
  2 bytes too long.
- Encrypted channel on WiFi, BLE, USB serial and Bluetooth Classic. The app remembers that a device encrypts and
  asks before it talks to that device in plaintext again.
- On iOS the channel takes X25519, ChaCha20-Poly1305, SHA-256 and HMAC from the system (CryptoKit); the Dart
  implementation is for the other platforms and is not part of the iOS build.

### Fake device
- Some demo widgets carry `ha` hints, and `prop` passes `ha` through.
- Reference implementation of the encrypted channel, on by default. `--no-enc` behaves like a device without it,
  `--require-enc` refuses plaintext clients. `--drop-every` does not count the `kx` answer.
- The PIN lockout grows like the firmware's.

### Home Assistant
- Entities for more widgets: `flags` (a switch per option), `color` (RGB light), `datetime` (datetime, date or
  time), `chart` (a sensor per series), `image` (image) and `stream` (MJPEG camera).
- Event entities for toasts, dialogs, `log` widgets and the device console. Log history replayed on connect fires
  no events, and events are limited to a burst of 10, then 1 per second per entity.
- Action `espface.answer_dialog` answers a confirm or prompt dialog from an automation. The integration still never
  answers one on its own.
- The `ha` hint sets device class, state class and category of an entity, or hides it.
- Firmware update entity for sketches that name a GitHub repository: latest release as the available version,
  install through `ota.url`. It is disabled by default and contacts GitHub only once enabled.
- Encrypted channel, used whenever the device has it. The config entry records it, and a device that encrypted
  before and now answers in plaintext is not connected to: a reauthentication explains it and asks first.

## [1.1.0] - 2026-12-02

### Protocol
- `hello.client` accepts `"hub"` for automation controllers that stay connected permanently (Home Assistant).
  Devices treat unknown values as `app`, so 1.0.0 devices accept it.
- `{"t":"page","all":true}` asks the device for the values of every page, answered by a full `upd` of all widgets;
  a later `page` with `id` returns to per-page filtering. A device without it answers `err` 6 with `ref:"page"`.

### Firmware
- `ClientInfo.isHub` and `face.hubs()`: hub sessions among `face.clients()`, so a sketch can count the people
  watching as `clients() - hubs()`.
- `page` with `all:true` is supported.
- The device serves the web renderer from its own flash (about 60 KB gzipped), so `http://<ip>/` and the captive
  portal work without internet. `ESPFACE_EMBED_WEB`, `ESPFACE_RENDERER_HOST`, `setRendererHost()` and the
  `EmbeddedWeb` example are gone; the hosted `/r/1/` stays for devices flashed with 1.0.0.
- Fixed: the http/WebSocket server now brings up the network stack before opening its socket; `face.begin()` before
  `wifi().autoConnect()` boot-looped on the ESP32-C6 (lwIP assert).
- `reboot`, `pin.set` and `revoke` honour the `reboot` and `pin` capabilities, so `core().removeCap()` can switch
  them off at runtime (err 8, clients hide the page); `POST /update` answers 404 while `ota` is withdrawn.

### Fake device
- Supports `hello` `client:"hub"` and `page` with `all:true`. The `--no-page-all` knob answers `page all` with
  `err` 6 like a 1.0.0 device, so clients can test their fallback.

### Home Assistant
- New custom integration `espface` in `integrations/homeassistant/`: mDNS discovery, PIN pairing with a stored
  token, reauthentication after `revoke` or a PIN change, and push updates over one WebSocket per device.
- Entities for `gauge`, `progress`, `label`, `display`, `switch`, `led`, `slider`, `number`, `select`, `text`,
  `textarea` and `button`, plus diagnostic sensors and a restart button from `sys`. `secret` text fields get no
  entity, and dialogs are never answered.
- A device built with espFace 1.0.0 only delivers first-page values; the integration raises a repair issue for it.
- Installs through HACS as a custom repository, `https://github.com/manzari/espFace-homeassistant`, which
  `tools/release/split-ha.sh` exports from the monorepo.

## [1.0.0] - 2026-10-14

First public release. Protocol v1 is stable; the hosted web renderer at `/r/1/` is frozen
(see [`web/RENDERER-VERSIONING.md`](web/RENDERER-VERSIONING.md)).

### Protocol (`protocol/`)
- `PROTOCOL.md` v1: JSON messages over WebSocket, BLE (chunked) and line-framed streams; `hello`, `auth`, `time`,
  `ui`, `upd`, `set`, `ev`, `pts`, `log`, `toast`, `prop`, `dlg`, `page`, `sys`, `err`.
- 30 widget types, pages, groups and rows; HMAC-SHA256 PIN pairing with session tokens and lockout.
- JSON Schema (draft 2020-12) and test vectors shared by firmware, web renderer and app.
- Client limits, auth timeout, dialog and set-echo rules.

### Firmware library (`firmware/`, Arduino and PlatformIO name `espFace`)
- Core: `begin`/`loop`, UI builder with pages, rows and groups, `upd`/`set`/`ev`, per-UI PIN auth, persisted inputs
  in NVS, `prop` show/hide, device dialogs, client clock, active-page filtering, multiple UIs, callbacks, `face.delay`.
- All 30 widgets including joystick, dpad, hold button, log with history replay, table, map, stream, clock, charts.
- Transports: WebSocket (esp_http_server), NimBLE with chunking, UART/USB CDC streams, Bluetooth Classic SPP.
- System: captive portal and WiFi provisioning, OTA (push, `ota.url`, `POST /update`), device info, reboot reason,
  NTP, direct ntfy notifications, PIN change, bootstrap page loading the hosted renderer.
- Hardening: client limit, reconnect handling, RAM soak tests, ESP32/S2/S3/C3/C6 build matrix, footprint budget in CI.
- Examples: Minimal, FullDemo, EmbeddedWeb, Notify, BleOnly, SerialOnly, Provisioning, BtClassic.

### Web renderer (`web/`, served at `/r/1/`)
- Preact renderer for every widget, pages, rows, dialogs, toasts, charts and logs, pairing dialog, theme settings.
- System pages: WiFi, OTA push, info, opt-in release check, reboot, PIN change, console.
- Reconnect with jittered exponential backoff, token resume, lockout countdown, bounded buffers.
- Hosted site: landing page `/`, connect page `/connect/`, WebSerial flash page `/flash/`, docs `/docs/`.
- Renderer version shown on the system page.

### Mobile app (`apps/mobile/`)
- Flutter app for Android and iOS over WiFi, BLE, USB serial and Bluetooth Classic, with mDNS discovery, QR scan,
  pairing, native rendering of all widgets, system pages and white-label flavour. See the app's own release notes.

### Tools and docs
- Fake device (`tools/fake-device/`) with network fault knobs for client tests.
- Documentation site (`docs/site/`, VitePress) with guides, widget catalogue and generated API reference.
- Forgejo Actions CI for protocol, firmware (native + chip matrix), web, docs and app; tag-triggered release workflow.

[Unreleased]: https://git.hauptstadt.monster/manzari/espFace/compare/v1.2.0...main
[1.2.0]: https://git.hauptstadt.monster/manzari/espFace/compare/v1.1.0...v1.2.0
[1.1.0]: https://git.hauptstadt.monster/manzari/espFace/releases/tag/v1.1.0
[1.0.0]: https://git.hauptstadt.monster/manzari/espFace/releases/tag/v1.0.0
