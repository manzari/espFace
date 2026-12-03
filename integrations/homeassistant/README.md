# espFace for Home Assistant

Custom integration `espface`: connects Home Assistant to espFace devices and turns their widgets into entities. User documentation: [docs/site/guide/home-assistant.md](../../docs/site/guide/home-assistant.md), published at https://espface.manzari.dev/docs/guide/home-assistant.

```
custom_components/espface/
  client/        protocol client without Home Assistant imports (codec, HMAC, session, backoff, aiohttp transport,
                 BLE transport and framer on bleak types, src resolution, GitHub release parsing)
  ble.py         Home Assistant's Bluetooth manager behind client.BleLink: device lookup, advertisement wait, connect
  entity.py      widget-to-entity mapping (widget_specs), the `ha` hint, base entity classes
  device.py      runtime object per config entry: session, entity diff, events, device registry, repair issue
  config_flow.py zeroconf, Bluetooth discovery, manual host or Bluetooth device, PIN, reauth, reconfigure
  services.py    the espface.answer_dialog action (services.yaml, icons.json)
  sensor.py ...  one module per entity platform
tests/
  client/        unit tests against protocol/vectors and an in-memory device (tests/fakes.py, tests/ble_fakes.py)
  ha/            pytest-homeassistant-custom-component tests, same in-memory device, HA's Bluetooth manager with a mock adapter
  fake_device/   the client against tools/fake-device over real WebSockets (skipped unless ESPFACE_FAKE_WS* is set)
```

Config entries carry `transport` (`ws` or `ble`; entries without it are WebSocket) and either `host`/`port` or `address`. The Bluetooth transport is experimental and covered only by fakes: `tests/ble_fakes.py` stands in for the GATT client and the radio, so MTU negotiation, proxies and real disconnect timing are untested.

## Publishing

HACS installs from a repository with `custom_components/` at its root. `tools/release/split-ha.sh push` exports `custom_components/espface`, `hacs.json`, the root `LICENSE` and `README.hacs.md` (as `README.md`) to `git.hauptstadt.monster/manzari/espFace-homeassistant`, which is synced to https://github.com/manzari/espFace-homeassistant. Steps: `docs/RELEASE.md` section 9.

## Tests

Everything runs in Docker (`docker/ha-test.Dockerfile`: Python 3.14.10, Home Assistant 2026.10.4, pytest-homeassistant-custom-component 0.13.375, ruff 0.17.6; `aiousbwatcher` and `serialx` are pinned in `requirements-test.txt` because the `bluetooth` dependency pulls in HA's `usb` component). From this directory:

```sh
scripts/test.sh                 # ruff, client unit tests, HA tests, fake-device tests
scripts/test.sh unit            # one group: lint | unit | ha | fake | hassfest
scripts/test.sh ha -k reauth    # extra arguments go to pytest
scripts/test.sh hassfest        # Home Assistant's validator from ghcr.io/home-assistant/hassfest
```

`scripts/test.sh fake` starts five fake devices on the Docker network `espface-ha` (PIN, `--drop-every 8`, `--max-clients 1`, `--flaky-auth`, `--no-page-all`) and removes them afterwards.

## Try it in a local Home Assistant

Run from the repository root. The integration folder is mounted read-only into a throwaway Home Assistant; the configuration lives in the Docker volume `espface-ha-config`.

```sh
docker network create espface-try
docker build -f docker/fake-device.Dockerfile -t espface-fake .
docker run -d --rm --network espface-try --name espface-try-fake espface-fake --pin=1234
docker run -d --rm --network espface-try --name espface-try-ha -p 8123:8123 \
  -v espface-ha-config:/config \
  -v "$PWD/integrations/homeassistant/custom_components/espface":/config/custom_components/espface:ro \
  ghcr.io/home-assistant/home-assistant:2026.10.4
```

Open http://localhost:8123, finish onboarding, then **Settings → Devices & services → Add integration → espFace** with host `espface-try-fake`, port `8080` and PIN `1234`. The fake device does not announce itself over mDNS, so discovery needs a real device on the same network as Home Assistant.

Clean up with `docker rm -f espface-try-ha espface-try-fake; docker network rm espface-try; docker volume rm espface-ha-config`.
