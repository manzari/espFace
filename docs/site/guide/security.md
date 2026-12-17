# Security model

## Threat model

espFace is designed for a local network, a BLE radio within reach, or a wired stream. There is no TLS, because a device on a local address cannot hold a certificate a browser accepts. The protocol encrypts the session itself instead: after the first `hello` every message travels in a sealed record, on WebSocket, BLE and serial alike.

What that gives you depends on who is on the path:

| Attacker | Encrypted session | Plaintext session |
|---|---|---|
| Listens only (same WiFi, a mirror port, a BLE sniffer) | Sees that a client talks to the device, and how much. Nothing else. | Reads values, events, the session token and WiFi credentials. |
| Changes traffic, client already paired | Cannot join or read. The token keys the channel and never leaves the client. | Takes over the session. |
| Changes traffic during the first pairing | Can sit in the middle of that one session and try PINs offline against what it saw. | Same, and reads everything. |
| Serves the web page (the page comes over plain http) | Controls the browser client completely. | Same. |

So the channel closes passive listening everywhere and active attacks after pairing. It does not replace a trusted network for the first pairing or for the browser. The app and Home Assistant bring their own code, so the last row does not apply to them.

If you need more, wrap the transport in a VPN.

## Encrypted channel

The client offers a key exchange in its `hello`; a device that knows it answers with `kx` and both sides switch to records ([protocol, section 8](/protocol/#_8-encrypted-channel)). Two methods exist:

- `nn` is an unauthenticated Noise NN exchange (`Noise_NN_25519_ChaChaPoly_SHA256`). It is used for pairing and for devices without a PIN. The PIN answer is computed over the handshake hash, so an answer recorded in one session cannot be replayed into another.
- `psk` is Noise NNpsk0 keyed with the session token. It is used on every reconnect. The token is not sent, and a party that does not know it cannot complete the handshake.

Every record carries a counter. The receiver drops a record that repeats or goes back, so recorded traffic cannot be replayed.

Clients remember per device that it encrypted. If such a device later answers in plaintext, the web renderer and the app stop and ask before they continue, and Home Assistant starts a reauthentication that explains it. Nothing is sent in between. This is what keeps an attacker from simply stripping the offer.

A sketch can refuse plaintext clients:

```cpp
face.requireEncryption();
```

The device then answers a `hello` without a key exchange with err 11 and closes. It also turns off `POST /update`, which is plain http. Clients up to 1.1.0 do not know the channel and cannot connect to such a device. Without this call they keep working in plaintext.

`-DESPFACE_NO_ENC` builds the library without the channel and saves about 7 KB of flash.

## PIN challenge-response

A device with a PIN sends `auth: "pin"`, `ok: false` and a fresh random 16-byte nonce (32 lowercase hex characters) in its `hello`. The client answers with

```text
mac = HMAC-SHA256(key = PIN as UTF-8 bytes, msg = nonce_hex + device_id)
```

where `nonce_hex` is the 32-character string exactly as received, `device_id` is the `id` from the same hello and `mac` is sent as 64 lowercase hex characters. The nonce changes on every hello, so a captured answer is useless for replay.

In an encrypted session the message is `nonce_hex + device_id + h_hex`, where `h_hex` is the handshake hash as 64 lowercase hex characters. Vectors for that are in `protocol/enc/vectors.json`.

Test vector:

| Input | Value |
|---|---|
| PIN | `1234` |
| nonce | `00112233445566778899aabbccddeeff` |
| device id | `a1b2c3` |
| mac | `03cc85f2b0409c8d81d2648f5f68c212d8feea811ba59f01908e213163e596a8` |

A device without a PIN answers `ok:true` to every hello and sends no nonce or token.

## Tokens

After a correct answer the device returns a 32-character hex session token. The client stores it per device id (secure storage in the app, `localStorage` in the web renderer) and sends it in later hellos to skip the PIN. Tokens never expire. They are deleted by `revoke` and by `pin.set`; both also drop every other session. A client whose token was revoked sees the PIN dialog again.

In an encrypted session the token is never sent again after pairing: it keys the `psk` exchange. In a plaintext session it travels in clear in every `hello`.

## Lockout

Five wrong answers trigger a 60 second lockout. The device then refuses `auth` and reports the remaining seconds in `lock`, also in a `hello` during the lockout. Clients show a live countdown.

Each further lockout in a row lasts twice as long: 2, 4, 8, 16 and 32 minutes, then one hour each. A correct PIN, or six hours without a wrong answer, start over at 60 seconds. Guessing a 4-digit PIN over the network then takes about 80 days at worst instead of 33 hours. Clients that reconnect with their token are not affected by a lockout.

## Web pages from other sites

A WebSocket is not covered by the browser's same-origin rule: any web page can try to open `ws://<device>/ws`. The device therefore checks the `Origin` header a browser sends. It accepts

- its own page, where the origin host equals the `Host` header (this includes the captive portal),
- pages on `localhost`, which come from the user's own machine,
- the hosted renderer `https://r.espface.manzari.dev` (compile-time option `ESPFACE_RENDERER_ORIGIN`),
- origins added with `face.allowOrigin("https://panel.example")`.

Any other page gets its socket closed before a message is read, and `POST /update` answers 403 to it. The app, Home Assistant, `curl` and other clients that are not browsers send no origin and are not affected. `face.allowOrigin("*")` turns the check off.

The check does not stop DNS rebinding, where a foreign page makes its own host name resolve to the device: origin and `Host` then match. Many routers block that. A PIN stops it in any case.

## Per-UI PIN

Each UI can have its own PIN: `ui.pin("")` makes a UI open, `ui.pin("9999")` sets another one, and `face.setPin()` applies to the default UI. A common setup is an open provisioning UI on BLE and a PIN-protected main UI on WiFi. See [Concepts](/guide/concepts).

## Capabilities are opt-in

System features only exist when the sketch enables them. OTA is off by default; without `face.enableOta(true)` the device answers OTA commands with err 8 and `POST /update` does not exist. With a PIN set, `POST /update` requires a valid session token. The same applies to PIN management, WiFi provisioning and ntfy.

## What travels in clear

In an encrypted session:

- The two key exchange messages, with the method name.
- The session token once, if the client paired in plaintext before the device got a firmware with the channel. The next connection uses `psk`.
- `POST /update` and its `?tok=`, if you use it. The same upload through the system page goes through the channel.
- The web page itself, and the mDNS announcement.

In a plaintext session, in addition:

- Widget values, events, log lines and chart data.
- The session token, in every `hello`.
- WiFi credentials sent through `wifi.set`.
- OTA images.

The PIN is never sent in either case. A short PIN can be guessed offline from a recorded plaintext pairing, and from an encrypted pairing by whoever sat in the middle of it.

## Recommendations

- Use a PIN on every device that does something physical.
- Call `face.requireEncryption()` once every client you use is 1.2.0 or newer.
- Pair on a network you trust. Pairing is the one moment the channel does not authenticate.
- Keep the device on a trusted or isolated network, or reach it through a VPN.
- Change the PIN to revoke all tokens when a phone is lost.
- Set `setOtaCaCert()` if you download updates or send ntfy over https; otherwise TLS is unverified.
