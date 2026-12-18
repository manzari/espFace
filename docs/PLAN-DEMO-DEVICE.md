# Plan: demo devices inside the app

Status: built on 2026-12-17 in `apps/mobile/lib/features/demo/`, first shipped in app 1.3.1. This note fixed the behaviour and the limits before the work; what follows is the plan as decided. Where the build differs:

- The device ids are `de3000000001` (greenhouse) and `de3000000002` (boiler), not `demo_green`. The schema wants `^[0-9a-f]{6,12}$` in `hello`, and twelve hex digits cannot collide with firmware's six.
- The boiler's pump switch is two columns wide instead of one. At one column the app has no room for its label.
- Toasts are held back while a device makes up for the time it was not open, so opening one does not show old alarms.
- How the app describes it is in `apps/mobile/README.md` ("Demo devices").

## Goal

Someone who has only the phone app, with no ESP32, no computer and no network, can open a device and try every dashboard and widget. The devices do not exist; the app plays their part. The first users are closed-test testers and store reviewers.

## How a tester gets them

Tap the app name in the title bar of the start page seven times. There is no visible entry point.

- The start page is the first thing a tester sees, and its title is there whether or not any devices are saved.
- A pause of about two seconds between taps resets the count.
- From the fourth tap on, a short message counts down ("3 more taps"), so the tester knows it is working.
- The seventh tap adds two devices, "Demo greenhouse" and "Demo boiler", in the group "Demo", and says so in a message. A device that is already in the list is left alone, and a missing one is added again.
- From then on each is an ordinary entry: tap to connect, stays after an app restart, removed with the normal Remove menu.
- It works in release builds. It is off in white-label builds with a locked device list or a fixed project.

Text for testers:

> Open espFace and tap the name "espFace" at the top seven times. Two devices appear under "Demo": "Demo greenhouse" and "Demo boiler". Tap one to connect. Everything in them is simulated, so you can press anything. To get rid of one, open the menu next to it and choose Remove. If you set a PIN and forget it, remove the device and tap seven times again.

## The two devices

| | Demo greenhouse | Demo boiler |
|---|---|---|
| Role | The full tour | A small dashboard, the size of a typical sketch |
| Widgets | Every type in the widget registry | The Boiler page of `tools/fake-device/src/demo-ui.mjs` |
| Pages (suggested) | Climate, Beds, Schedule, Try it | Boiler, Setup |
| Extras | Camera with pan and tilt, bed plan, site map | None |

The boiler copies the fake device's first page on purpose: the web pictures on the landing page come from the Node fake device, and the phone pictures next to them should show the same dashboard.

Both devices:

- **Look as if they have been running.** On connect the chart already holds the last ten minutes and the log a few lines. After that, values move, the chart fills and the log scrolls.
- **Answer their controls.** Switching the pump changes the readings; a slider moves its line in the chart. Bad values are refused the way firmware refuses them.
- **Have working system pages** on invented data:
  - Info, WiFi scan and join. Nothing changes on the phone.
  - Reboot. The connection closes and comes back, and the uptime starts again.
  - Firmware update. By URL it accepts any http(s) address and downloads nothing. Upload accepts any file and discards it. Both show progress and end in a reboot.
  - PIN and revoke. After a PIN is set, the next connect goes through the real pairing dialog, and five wrong PINs lock it for a minute, as on firmware. Setting the PIN does not close the session, so the dialog appears when the device is opened again or after a reboot.
  - Release check. The demo publishes no repository, so this section stays greyed out.
- **Use the encrypted channel**, like current firmware. The system page shows "Encrypted: yes".
- **Keep their own state in memory.** A PIN on one does not affect the other. The state resets when the app restarts and when the entry is removed, so a forgotten PIN never locks a tester out.

The greenhouse also has a **"Try it" page** with buttons for what testers would otherwise never see:

- A confirm dialog and a prompt dialog.
- One toast per level: info, warn, err.
- A widget that changes colour, one that hides and comes back, and one that is disabled.
- A connection loss. The device refuses connections for ten seconds. The app's normal reconnect brings it back, after about fifteen seconds because of the backoff.

## Limits

- **They are devices, not mock screens.** They speak protocol v1 as real messages behind the app's `Transport` interface. Session, codec, store and widgets run the same code as with hardware and do not know about the demo.
- **Nothing leaves the phone.** No server outside the app, and no request for images, camera or firmware. Map tiles are the one exception: the `map` widget loads them as it does for any device.
- **They are visibly a demo.** The name starts with "Demo", the project is "Demo", the list shows "Simulated" where an address would be, and the connection label says "Demo". Nobody should report simulated readings as real ones.
- **They only run while open.** No timers and no listening socket once the session closes.
- **They stay encrypted.** The app remembers per device id that a device encrypted. A later version that answers in plaintext would show every existing demo entry the downgrade warning.
- **App only.** No changes to the protocol, firmware, web renderer or Home Assistant integration. Simulating bad networks stays with `tools/fake-device`.

## Screenshots

The store and landing-page screenshots come from the demo devices in the same piece of work.

- `_DemoDevice` in `apps/mobile/test/screenshots_test.dart` is deleted. Every scene that opens a device opens a demo device through the app's normal transport path.
- The demo takes its clock and its random seed from outside. With both fixed, two runs write identical files.
- The device, controls and system scenes use the boiler. The inputs scene uses the greenhouse. The PIN scene uses the boiler with a PIN set.
- The list scene keeps invented entries next to the two demo devices, without the old "Boiler" and "Greenhouse". An entry in the list needs no device behind it.
- Regenerate both sets: `apps/mobile/scripts/screenshots.sh` (store) and `apps/mobile/scripts/promo-shots.sh` (`promo/images/phone-*.jpg`).

## Decisions and why

- **Seven taps only.** The demo is a testing aid, not a feature for ordinary users. The cost is that Apple and Google must be told about it in the review notes on every submission.
- **Encrypted.** Testers without hardware then exercise the app's key exchange and record code on real phones. Starting in plaintext and switching later would have been possible; the other direction is not.
- **Two devices.** One shows everything, one shows what a normal sketch looks like, and together they fill the device list and a group.
- **Written in Dart, not generated from `demo-ui.mjs`.** The greenhouse does not exist there, the image and camera sources differ, and the app build must not need Node. A test keeps the greenhouse complete (see "Done when").
- **No release check in the demo.** It would be a second way for the demo to reach the internet.

## Facts that save time

Choosing the transport:

- `transportFactoryProvider` in `apps/mobile/lib/app/providers.dart` builds a transport per device and `TransportKind`.
- A record without an address has no `candidates`, and `TransportChooser.create` throws on an empty list. The demo needs a kind of its own, or a path around the chooser.
- The connection chip (`device_screen.dart`) and the Connection section (`system_page.dart`) print `TransportKind.label` and `Transport.label`. A kind labelled "Demo" marks the demo in both without touching either screen.
- The list subtitle is `SavedDevice.addressSummary`, which is empty without an address.

The list entry:

- `SavedDevice.fromJson` drops records without an address, so a demo entry needs its own marker to survive a restart.
- The device id is the list key, the merge key for discovered devices and the token-store key. Firmware ids are six lowercase hex digits from the MAC and the Node fake device uses `a1b2c3`. An id with a non-hex character, such as `demo_green`, cannot collide.
- The hello's `name` and `proj` overwrite the list entry on every connect (`SavedDevice.learn`), so they must match what the seventh tap wrote.
- `grouped()` hides entries whose project differs from a fixed project, which is why the gesture is off in those builds.

State and lifetime:

- `sessionProvider` is `autoDispose` and the session asks for a fresh transport on every connect. Device state (values, PIN, tokens, lockout) must live outside both to survive a reconnect.
- Reconnect delays are 0.5, 1, 2, 4, 8 s with ±25 % jitter and reset only when a connection opens. A ten-second outage therefore ends at about 15 s.
- Remove clears the app's "this device encrypts" flag but keeps its token. "Forget pairing" removes the token.

Encrypted channel:

- After an app restart the app still holds a token and offers `psk`, but the demo has forgotten the token. The demo must refuse that key exchange the way `onKx` in `tools/fake-device/src/index.mjs` does. The app then drops the token and retries with `nn` by itself.
- `apps/mobile/test/support/enc_device.dart` has the device side of the handshake. It is written apart from the client code on purpose, to cross-check it. Leave it in `test/` and write the demo's responder in `lib/` on the primitives of `lib/core/proto/enc.dart`. `protocol/enc/vectors.json` has both handshakes with fixed keys to test it against.
- The crypto in `enc.dart` is synchronous pure Dart, so it runs inside `testWidgets` without `runAsync`.
- The app side of the `encrypted-channel` branch is committed there but not merged. `main` has no `Inbound` and no `sendRecord`. Branch from `encrypted-channel` or wait for the merge.

Behaviour to copy from `tools/fake-device/src/`:

- `index.mjs` has hello, auth and lockout, page filtering, the 100 ms `upd` flush, dialogs, every `sys` command, OTA and the simulation.
- `demo-ui.mjs` has `validValue` per widget type. Its header says it uses every widget type, but `label` is missing.

Image and camera:

- The fake device's UI loads its image from Wikimedia and its camera from a LAN address that does not exist. The app's `image` and `stream` widgets only read from a URL (`media.dart`), so both need a source inside the app, for example a server on the loopback address.
- With a loopback server the port is only known once it listens, so `src` is filled in when the `ui` message is built.
- Android already allows cleartext HTTP in the manifest. iOS asks for no local-network permission for loopback.
- The `stream` widget looks for JPEG frames, and `dart:ui` can only encode PNG. Ship a few small JPEG frames as assets. The artwork must be our own or generated, with no third-party licence.
- `flutter_test` answers every `HttpClient` request with status 400. A test or screenshot that shows the image or the camera has to lift that override and use `runAsync`.

Schema check:

- The app has no JSON Schema validator. Firmware solves this by writing its D→C messages to a `.jsonl` file that CI checks with `cd protocol && node test/validate.mjs --d2c <file>`. The `flutter` job in `.forgejo/workflows/ci.yml` already installs Node 22, so the same step fits there. Log the messages before they are sealed.

## Left to the session that builds it

- The exact widgets, labels and values on each page.
- The artwork for the bed plan and the camera frames.
- How the entry is marked in storage and how the transport is chosen.

## Done when

1. On a fresh install in airplane mode, seven taps add both devices under "Demo". Opening either shows a live dashboard with a filled chart, and its system page says "Encrypted: yes".
2. The greenhouse shows every type in the widget registry with real content: no "unsupported widget", no "image unavailable", no "Stream unavailable". Map tiles need internet.
3. Dialogs, toasts, the connection loss, the reboot, both firmware updates, PIN pairing and the wrong-PIN lockout all work from inside the app.
4. Both entries survive an app restart. After a restart, a device that had a PIN connects without asking for it.
5. Remove removes one device and resets it. Seven more taps bring it back and do not duplicate the other.
6. Six taps add nothing, and neither do seven in a locked or fixed-project build.
7. Tests cover:
   - the gesture;
   - the widget coverage: the test fails when a type in `widgetRegistry` is missing from the greenhouse;
   - one full encrypted session per device, with PIN pairing, a reconnect and the refused `psk` after a reset;
   - that no timer and no socket is left after the session closes.
8. CI validates the D→C messages of both devices against the protocol schema.
9. `_DemoDevice` is gone, the store and promo screenshots are regenerated from the demo devices, and a second run changes no file.
10. `docs/site/guide/app.md`, `CHANGELOG.md` and the widget checklist in `CLAUDE.md` (step 4, mobile) mention the demo devices. The screenshot notes in `apps/mobile/README.md` and `apps/mobile/RELEASE.md` no longer describe a scripted test device.
11. The review notes in `apps/mobile/RELEASE.md` describe the seven taps for Apple and Google. Apple rejects hidden features that the review notes do not disclose, and the demo replaces the current advice to offer the Node fake device or a video.
