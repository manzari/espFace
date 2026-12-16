# Plan: demo device inside the app

Status: idea, not started. This note fixes the behaviour and the limits. How to build it is up to the session that picks it up.

## Goal

Someone who has only the phone app, with no ESP32, no computer and no network, can open a device and try every dashboard and widget. The device does not exist; the app plays its part. The first users are closed-test testers and store reviewers.

## How a tester gets it

Tap the app name in the title bar of the start page seven times.

- The start page is the first thing a tester sees, and its title is there whether or not any devices are saved.
- A pause of about two seconds between taps resets the count.
- From the fourth tap on, a short message counts down ("3 more taps"), so the tester knows it is working.
- The seventh tap adds "Demo device" to the list. If it is already there, nothing is added twice.
- From then on it is an ordinary entry: tap to connect, stays after an app restart, removed with the normal Remove menu.
- It works in release builds. It is off in white-label builds with a locked device list or a fixed project.

Text for testers:

> Open espFace and tap the name "espFace" at the top seven times. A device called "Demo device" appears in the list. Tap it to connect. Everything in it is simulated, so you can press anything. To get rid of it, open the menu next to it and choose Remove.

## What the demo device shows

- **A realistic dashboard.** Something like a heating or greenhouse controller, with values that move, a chart that fills and a log that scrolls.
- **Every widget type**, spread over a few named pages, each with a sensible value and label.
- **Controls that answer.** Switching the pump changes the readings; a slider moves its line in the chart.
- **A "Try it" page** with buttons for what testers would otherwise never see: confirm and prompt dialogs, each kind of toast, a widget that changes colour or hides, a connection that drops for ten seconds and comes back.
- **Working system pages** on invented data: info, WiFi scan and set, reboot, firmware update progress, and setting a PIN. After a PIN is set, the next connect goes through the real pairing dialog.

Its state lives in memory and resets when the app restarts, so a forgotten PIN never locks a tester out.

## Limits

- **It is a device, not a mock screen.** It speaks protocol v1 as real messages behind the app's `Transport` interface. Session, codec, store and widgets run the same code as with hardware and do not know about the demo.
- **Nothing leaves the phone.** No server, and no request for images, camera or firmware. Map tiles are the one existing exception.
- **It is visibly a demo**, in its name and its connection label, so nobody reports simulated readings as real ones.
- **It only runs while it is open.** No timers once the session closes.
- **App only.** No changes to the protocol, firmware, web renderer or Home Assistant integration. Simulating bad networks stays with `tools/fake-device`.

## Facts that save time

- `transportFactoryProvider` in `apps/mobile/lib/app/providers.dart` is where a transport is chosen per device.
- `_DemoDevice` in `apps/mobile/test/screenshots_test.dart` is already a small scripted device. It could be replaced by this one.
- `tools/fake-device/src/` has the behaviour to copy: `demo-ui.mjs` (every widget type, value checks) and `index.mjs` (dialogs, system commands, simulation).
- That demo UI loads its image from Wikimedia and its camera from a LAN address that does not exist. The app's image and stream widgets only read from a URL, so both need a source inside the app, for example a loopback server.
- `SavedDevice.fromJson` drops records without an address, so the demo entry needs its own marker to survive a restart.
- The device id merges list entries. The Node fake device uses `a1b2c3`; the demo needs a different one.
- The `encrypted-channel` work touches the same session, transport and device-list files. Start after it is committed.

## Left open

- Whether the demo session is encrypted. Plaintext is enough to start, but the system page then shows "Encrypted: no". `apps/mobile/test/support/enc_device.dart` has the device side of the handshake.
- Whether the demo UI is written in Dart or generated from `demo-ui.mjs`. Either way, a test must fail when a widget type in the registry is missing from the demo.
- The theme of the dashboard, and the number and names of the pages.

## Done when

1. On a fresh install in airplane mode, seven taps add the device, and opening it shows a live dashboard.
2. Every type in the widget registry appears on some page with real content: no "unsupported widget", no "image unavailable", no dead camera. Map tiles need internet.
3. Dialogs, toasts, the connection drop, the reboot and PIN pairing all work from inside the app.
4. The entry survives an app restart, Remove removes it, and seven more taps bring it back.
5. Six taps add nothing, and neither do seven in a locked or fixed-project build.
6. Tests cover the gesture, the widget coverage and one full session, and the demo's messages validate against the protocol schema.
7. `docs/site/guide/app.md`, `CHANGELOG.md` and the widget checklist in `CLAUDE.md` mention the demo device.
8. The review notes in `apps/mobile/RELEASE.md` describe the seven taps for Apple and Google. Apple rejects hidden features that the review notes do not disclose, and the demo replaces the current advice to offer the Node fake device or a video.
