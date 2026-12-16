// Smoke test against the reference fake device over a real WebSocket.
// Gated: set ESPFACE_FAKE_WS=ws://host.docker.internal:18080/ws (docker) or ws://localhost:18080/ws.
// Encryption cases: ESPFACE_FAKE_WS_NOENC (--pin=1234 --no-enc), ESPFACE_FAKE_WS_REQENC (--pin=1234 --require-enc).
import 'dart:async';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:espface/core/session/session.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/core/transport/ws_transport.dart';
import 'package:espface/features/render/ui_store.dart';
import 'package:espface/features/system/ota.dart';
import 'package:flutter_test/flutter_test.dart';

Future<void> waitFor(bool Function() cond, {Duration timeout = const Duration(seconds: 10), String what = 'condition'}) async {
  final end = DateTime.now().add(timeout);
  while (!cond()) {
    if (DateTime.now().isAfter(end)) throw TimeoutException('timed out waiting for $what');
    await Future<void>.delayed(const Duration(milliseconds: 25));
  }
}

void main() {
  final env = Platform.environment;
  final pin = env['ESPFACE_FAKE_PIN'] ?? '1234';
  encryptionCases(env['ESPFACE_FAKE_WS_NOENC'], env['ESPFACE_FAKE_WS_REQENC'], pin);
  final url = env['ESPFACE_FAKE_WS'];
  if (url == null || url.isEmpty) {
    test('fake device smoke test', () {}, skip: 'ESPFACE_FAKE_WS not set');
    return;
  }
  final tokens = MemoryTokenStore();

  Session connect(UiStore store, {String? id}) => Session(transportFactory: () => WsTransport(Uri.parse(url)), tokens: tokens, store: store, deviceId: id)..start();

  test('hello -> pin auth -> ui -> set switch -> upd echo -> sys info', () async {
    final store = UiStore();
    final s = connect(store);
    await waitFor(() => s.state == ConnState.pin || s.state == ConnState.ready, what: 'hello');
    if (s.state == ConnState.pin) {
      s.submitPin(pin);
      await waitFor(() => s.state == ConnState.ready, what: 'auth');
    }
    expect(store.device!.id, isNotEmpty);
    expect(s.encrypted, isTrue, reason: 'the fake device encrypts by default');
    expect(await tokens.encrypts(store.device!.id), isTrue);
    await waitFor(() => store.widgets.isNotEmpty, what: 'ui');
    expect(store.widgets.keys, containsAll(['pump', 'target', 'tchart', 'term']));
    expect(store.widgets.values.map((w) => w.ty).toSet().length, greaterThanOrEqualTo(25));
    await waitFor(() => store.values.containsKey('pump'), what: 'first upd');
    final before = store.values['pump'] == true;
    var echoes = 0;
    store.listen('v:pump').addListener(() => echoes++);
    expect(s.set('pump', !before), isTrue);
    await waitFor(() => echoes >= 2 && store.values['pump'] == !before, what: 'upd echo');
    s.sys('info');
    await waitFor(() => store.sysInfo != null, what: 'sys info');
    expect(store.sysInfo!.chip, isNotEmpty);
    await waitFor(() => (store.charts['tchart']?['temp']?.isNotEmpty ?? false), timeout: const Duration(seconds: 5), what: 'chart points');
    await waitFor(() => (store.logs['term']?.isNotEmpty ?? false), timeout: const Duration(seconds: 5), what: 'log lines');
    s.page('io');
    await waitFor(() => store.values.containsKey('joy'), what: 'page upd');
    await s.stop();
  });

  test('reconnect with the stored token skips the PIN', () async {
    final store = UiStore();
    final s = connect(store);
    await waitFor(() => s.state == ConnState.ready || s.state == ConnState.pin, what: 'hello');
    expect(s.state, ConnState.ready, reason: 'token from the first test must be accepted');
    await s.stop();
  });

  test('reconnect with a known device id uses psk: no PIN, encrypted', () async {
    final store = UiStore();
    final s = connect(store, id: await _firstId(url, tokens));
    await waitFor(() => s.state == ConnState.ready || s.state == ConnState.pin, what: 'hello');
    expect(s.state, ConnState.ready);
    expect(s.encrypted, isTrue);
    await waitFor(() => store.widgets.isNotEmpty, what: 'ui');
    await s.stop();
  });

  test('a token the device does not know: psk refused, nn, the PIN is asked again', () async {
    final id = await _firstId(url, tokens);
    final other = MemoryTokenStore();
    await other.put(id, 'ffffffffffffffffffffffffffffffff');
    await other.setEncrypts(id, true);
    final store = UiStore();
    final s = Session(transportFactory: () => WsTransport(Uri.parse(url)), tokens: other, store: store, deviceId: id)..start();
    await waitFor(() => s.state == ConnState.pin, what: 'pin after psk refusal');
    expect(await other.get(id), isNull);
    s.submitPin(pin);
    await waitFor(() => s.state == ConnState.ready, what: 'auth');
    expect(s.encrypted, isTrue);
    await s.stop();
  });

  test('OTA push of a random image completes with ota.done ok', () async {
    final store = UiStore();
    final s = connect(store);
    await waitFor(() => s.state == ConnState.ready, what: 'ready');
    final rnd = Random(7);
    final image = Uint8List.fromList(List.generate(20000, (_) => rnd.nextInt(256)));
    final ota = OtaPush(session: s, store: store);
    expect(await ota.run(image), isTrue, reason: ota.error);
    expect(store.ota!.ok, isTrue);
    await s.stop();
  });
}

Future<String> _firstId(String url, MemoryTokenStore tokens) async {
  for (final k in tokens.tokens.keys) {
    return k;
  }
  throw StateError('no token stored yet');
}

void encryptionCases(String? noenc, String? reqenc, String pin) {
  Session open(String url, MemoryTokenStore tokens, UiStore store, {String? id}) =>
      Session(transportFactory: () => WsTransport(Uri.parse(url)), tokens: tokens, store: store, deviceId: id, backoff: (_) => const Duration(milliseconds: 50))..start();

  Future<void> pair(Session s) async {
    await waitFor(() => s.state == ConnState.pin || s.state == ConnState.ready, what: 'hello');
    if (s.state == ConnState.pin) {
      s.submitPin(pin);
      await waitFor(() => s.state == ConnState.ready, what: 'auth');
    }
  }

  test('no-enc device: plaintext fallback, token reuse, no encryption flag', () async {
    final tokens = MemoryTokenStore();
    final store = UiStore();
    final s = open(noenc!, tokens, store);
    await pair(s);
    expect(s.encrypted, isFalse);
    final id = store.device!.id;
    expect(await tokens.encrypts(id), isFalse);
    await waitFor(() => store.widgets.isNotEmpty, what: 'ui');
    await s.stop();
    final s2 = open(noenc, tokens, UiStore(), id: id);
    await waitFor(() => s2.state == ConnState.ready || s2.state == ConnState.pin, what: 'hello');
    expect(s2.state, ConnState.ready);
    expect(s2.encrypted, isFalse);
    await s2.stop();
  }, skip: (noenc ?? '').isEmpty ? 'ESPFACE_FAKE_WS_NOENC not set' : null);

  test('no-enc device after it encrypted before: downgrade, then plaintext on request', () async {
    final tokens = MemoryTokenStore();
    final probe = open(noenc!, tokens, UiStore());
    await pair(probe);
    final id = probe.store.device!.id;
    await probe.stop();
    await tokens.setEncrypts(id, true);
    final s = open(noenc, tokens, UiStore(), id: id);
    await waitFor(() => s.state == ConnState.downgrade, what: 'downgrade');
    expect(s.encrypted, isFalse);
    await s.allowPlaintext();
    expect(await tokens.encrypts(id), isFalse);
    await pair(s);
    expect(s.state, ConnState.ready);
    await s.stop();
  }, skip: (noenc ?? '').isEmpty ? 'ESPFACE_FAKE_WS_NOENC not set' : null);

  test('require-enc device: pairs over the channel and reconnects with psk', () async {
    final tokens = MemoryTokenStore();
    final store = UiStore();
    final s = open(reqenc!, tokens, store);
    await pair(s);
    expect(s.encrypted, isTrue);
    final id = store.device!.id;
    await waitFor(() => store.widgets.isNotEmpty, what: 'ui');
    await s.stop();
    final s2 = open(reqenc, tokens, UiStore(), id: id);
    await waitFor(() => s2.state == ConnState.ready || s2.state == ConnState.pin, what: 'hello');
    expect(s2.state, ConnState.ready);
    expect(s2.encrypted, isTrue);
    await s2.stop();
  }, skip: (reqenc ?? '').isEmpty ? 'ESPFACE_FAKE_WS_REQENC not set' : null);
}
