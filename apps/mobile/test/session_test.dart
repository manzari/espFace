import 'dart:convert';
import 'dart:typed_data';

import 'package:espface/core/proto/enc.dart';
import 'package:espface/core/proto/hmac.dart';
import 'package:espface/core/proto/primitives.dart';
import 'package:espface/core/proto/primitives_os.dart';
import 'package:espface/core/session/session.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/core/transport/transport.dart';
import 'package:espface/features/render/ui_store.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/enc_device.dart';
import 'support/fake_transport.dart';
import 'support/vectors.dart';

class _NoPrimitives implements Primitives {
  @override
  dynamic noSuchMethod(Invocation i) => throw const OsCryptoUnavailable('test');
}

void main() {
  late FakeTransport t;
  late MemoryTokenStore tokens;
  late UiStore store;
  late Session s;
  var created = 0;

  setUp(() {
    created = 0;
    tokens = MemoryTokenStore();
    store = UiStore();
    s = Session(
      transportFactory: () {
        created++;
        return t = FakeTransport();
      },
      tokens: tokens,
      store: store,
      deviceId: 'a1b2c3',
      backoff: (_) => const Duration(milliseconds: 10),
    );
  });

  tearDown(() => s.dispose());

  test('system primitives missing: no hello leaves, in plaintext or otherwise, and the reason is kept', () async {
    final saved = primitives;
    primitives = _NoPrimitives();
    addTearDown(() => primitives = saved);
    final errors = <Object?>{};
    s.addListener(() => errors.add(s.lastError));
    s.start();
    await settle();
    expect(t.sent, isEmpty);
    expect(s.state, isNot(ConnState.ready));
    expect(errors.whereType<OsCryptoUnavailable>(), isNotEmpty);
  });

  test('open device: hello ok -> ready, time sent', () async {
    s.start();
    await settle();
    expect(t.last('hello')!.keys, containsAll(['t', 'v', 'client', 'kx']));
    expect(t.last('hello')!.containsKey('tok'), isFalse);
    expect(s.encrypted, isFalse);
    t.receive(vectorMsg('device hello no auth'));
    await settle();
    expect(s.state, ConnState.ready);
    expect(t.last('time')!['unix'], isA<int>());
    expect(store.device!.name, 'Boiler');
    expect(store.hasCap('wifi'), isTrue);
  });

  test('pin flow with the reference hmac, token stored and reused', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    expect(s.state, ConnState.pin);
    s.submitPin('1234');
    expect(t.last('auth')!['mac'], hmacPin('1234', '00112233445566778899aabbccddeeff', 'a1b2c3'));
    t.receive(vectorMsg('device auth ok'));
    await settle();
    expect(s.state, ConnState.ready);
    expect(await tokens.get('a1b2c3'), '0123456789abcdef0123456789abcdef');
    expect(t.last('time'), isNotNull);

    t.drop();
    await settle();
    expect(s.state, ConnState.offline);
    await Future<void>.delayed(const Duration(milliseconds: 30));
    await settle();
    expect(created, 2);
    expect(t.last('hello')!['tok'], '0123456789abcdef0123456789abcdef');
    t.receive(vectorMsg('device hello pin accepted by token'));
    await settle();
    expect(s.state, ConnState.ready);
  });

  test('pin entered before the nonce is known triggers a fresh hello', () async {
    s.start();
    await settle();
    s.submitPin('1234');
    expect(t.ofType('hello').length, 2);
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    expect(t.last('auth'), isNotNull);
  });

  test('wrong pin: attempts left, new hello for a fresh nonce', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    s.submitPin('0000');
    t.receive(vectorMsg('device auth wrong with attempts left'));
    await settle();
    expect(s.state, ConnState.pin);
    expect(s.authLeft, 3);
    expect(t.ofType('hello').length, 2);
  });

  test('rejected token is forgotten', () async {
    await tokens.put('a1b2c3', 'deadbeefdeadbeefdeadbeefdeadbeef');
    s.start();
    await settle();
    expect(t.last('hello')!['tok'], 'deadbeefdeadbeefdeadbeefdeadbeef');
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    expect(await tokens.get('a1b2c3'), isNull);
    expect(s.state, ConnState.pin);
  });

  test('token known only under the real id is retried once', () async {
    await tokens.put('a1b2c3', '0123456789abcdef0123456789abcdef');
    s.deviceId = null;
    s.start();
    await settle();
    expect(t.last('hello')!.containsKey('tok'), isFalse);
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    expect(t.last('hello')!['tok'], '0123456789abcdef0123456789abcdef');
  });

  test('lockout from hello and from auth', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello locked out'));
    await settle();
    expect(s.state, ConnState.locked);
    expect(s.lockUntil!.isAfter(DateTime.now().add(const Duration(seconds: 30))), isTrue);
    t.drop();
    await settle();
    expect(s.state, ConnState.locked, reason: 'a drop while locked keeps the locked state');
  });

  test('auth lock', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello pin required with nonce'));
    await settle();
    s.submitPin('1');
    t.receive(vectorMsg('device auth locked'));
    await settle();
    expect(s.state, ConnState.locked);
  });

  test('active page is re-sent after reconnect', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello no auth'));
    t.receive(vectorMsg('ui full showcase'));
    await settle();
    s.page('setup');
    expect(t.last('page')!['id'], 'setup');
    t.drop();
    await Future<void>.delayed(const Duration(milliseconds: 30));
    await settle();
    t.receive(vectorMsg('device hello no auth'));
    await settle();
    expect(t.last('page')!['id'], 'setup');
  });

  test('set/ev/dlg/sys helpers encode and update the store', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello no auth'));
    await settle();
    s.set('pump', true);
    expect(store.values['pump'], isTrue);
    expect(t.last('set'), {'t': 'set', 'id': 'pump', 'v': true});
    s.ev('horn', 1);
    expect(t.last('ev'), {'t': 'ev', 'id': 'horn', 'v': 1});
    t.receive(vectorMsg('dlg confirm'));
    await settle();
    expect(store.dialogs.length, 1);
    s.dlg('d1', true);
    expect(store.dialogs, isEmpty);
    expect(t.last('dlg'), {'t': 'dlg', 'id': 'd1', 'ok': true});
    s.sys('info');
    expect(t.last('sys'), {'t': 'sys', 'cmd': 'info'});
  });

  test('stop closes the transport and stops reconnecting', () async {
    s.start();
    await settle();
    await s.stop();
    expect(t.closed, isTrue);
    await Future<void>.delayed(const Duration(milliseconds: 30));
    expect(created, 1);
    expect(s.state, ConnState.stopped);
  });

  test('err messages become toasts, unknown messages are ignored', () async {
    s.start();
    await settle();
    t.receive(vectorMsg('device hello no auth'));
    t.receive({'t': 'err', 'code': 7, 'msg': 'bad value', 'ref': 'set'});
    t.receive({'t': 'hologram', 'x': 1});
    t.receiveRaw('not json');
    await settle();
    expect(store.toasts.single.msg, 'bad value (set) [7]');
    expect(s.state, ConnState.ready);
  });

  group('encrypted channel', () {
    const tok = '0123456789abcdef0123456789abcdef';
    late DeviceEnd dev;
    setUp(() => dev = DeviceEnd());

    Future<void> accept({String? token}) async {
      t.receive(dev.answer(Map<String, dynamic>.from(t.last('hello')!['kx'] as Map), token: token));
      await settle();
    }

    Future<void> say(Map<String, dynamic> m) async {
      for (final r in dev.seal(m)) {
        t.receiveRecord(r);
      }
      await settle();
    }

    List<Map<String, dynamic>> got() => dev.open(t.records);

    Map<String, dynamic> hello({bool ok = true, bool pin = false}) => {...vectorMsg(pin ? 'device hello pin required with nonce' : 'device hello no auth'), 'ok': ok};

    test('nn pairing with a PIN: proof bound to the handshake hash, token and flag stored', () async {
      s.start();
      await settle();
      final h1 = t.last('hello')!;
      expect(h1['kx']['m'], 'nn');
      expect(h1.containsKey('tok'), isFalse);
      await accept();
      expect(s.encrypted, isTrue);
      await say(vectorMsg('device hello pin required with nonce'));
      expect(s.state, ConnState.pin);
      expect(await tokens.encrypts('a1b2c3'), isTrue);
      s.submitPin('1234');
      await settle();
      final auth = got().firstWhere((m) => m['t'] == 'auth');
      expect(auth['mac'], hmacPin('1234', '00112233445566778899aabbccddeeff', 'a1b2c3', dev.h));
      expect(auth['mac'], isNot(hmacPin('1234', '00112233445566778899aabbccddeeff', 'a1b2c3')));
      expect(t.ofType('auth'), isEmpty, reason: 'nothing but the hello travels in plaintext');
      await say(vectorMsg('device auth ok'));
      expect(s.state, ConnState.ready);
      expect(await tokens.get('a1b2c3'), tok);
      expect(got().any((m) => m['t'] == 'time'), isTrue);
      expect(t.ofType('time'), isEmpty);
      s.set('pump', true);
      expect(got().last, {'t': 'set', 'id': 'pump', 'v': true});
    });

    test('a wrong PIN asks for a new hello inside the channel, without kx', () async {
      s.start();
      await settle();
      await accept();
      await say(vectorMsg('device hello pin required with nonce'));
      s.submitPin('0000');
      await say(vectorMsg('device auth wrong with attempts left'));
      expect(s.state, ConnState.pin);
      final hellos = got().where((m) => m['t'] == 'hello').toList();
      expect(hellos, hasLength(1));
      expect(hellos.single.containsKey('kx'), isFalse);
    });

    test('psk reconnect: token stays out of the hello, no auth round', () async {
      await tokens.put('a1b2c3', tok);
      await tokens.setEncrypts('a1b2c3', true);
      s.start();
      await settle();
      final h1 = t.last('hello')!;
      expect(h1['kx']['m'], 'psk');
      expect(h1.containsKey('tok'), isFalse);
      await accept(token: tok);
      await say(hello());
      expect(s.state, ConnState.ready);
      expect(got().map((m) => m['t']), ['time']);
      expect(await tokens.get('a1b2c3'), tok);
    });

    test('psk refused: token dropped and a new nn hello goes out on the same connection', () async {
      await tokens.put('a1b2c3', tok);
      await tokens.setEncrypts('a1b2c3', true);
      s.start();
      await settle();
      await accept(token: 'ffffffffffffffffffffffffffffffff');
      expect(created, 1);
      expect(await tokens.get('a1b2c3'), isNull);
      expect(await tokens.encrypts('a1b2c3'), isTrue);
      final hellos = t.ofType('hello');
      expect(hellos, hasLength(2));
      expect(hellos.last['kx']['m'], 'nn');
      expect(hellos.last.containsKey('tok'), isFalse);
      await accept();
      await say(hello(ok: false, pin: true));
      expect(s.state, ConnState.pin);
    });

    test('legacy token from a plaintext session goes along with nn', () async {
      await tokens.put('a1b2c3', tok);
      s.start();
      await settle();
      final h1 = t.last('hello')!;
      expect(h1['kx']['m'], 'nn');
      expect(h1['tok'], tok);
      await accept();
      await say(hello());
      expect(s.state, ConnState.ready);
      expect(await tokens.encrypts('a1b2c3'), isTrue);
    });

    test('the kx answer and the first record in one burst: records are read at once', () async {
      s.start();
      await settle();
      final kx = dev.answer(Map<String, dynamic>.from(t.last('hello')!['kx'] as Map));
      t.receiveUnit(Inbound.text(jsonEncode(kx)));
      for (final r in dev.seal(hello())) {
        t.receiveUnit(Inbound(InboundKind.raw, r));
      }
      await settle();
      expect(s.state, ConnState.ready);
      expect(s.encrypted, isTrue);
    });

    test('inside the channel plaintext is ignored, before it records are', () async {
      s.start();
      await settle();
      t.receiveRecord(Uint8List(60));
      await accept();
      t.receive(vectorMsg('device hello no auth'));
      await settle();
      expect(s.state, ConnState.connecting);
      await say(hello());
      t.receive({'t': 'toast', 'lvl': 'info', 'msg': 'forged'});
      await say({'t': 'toast', 'lvl': 'info', 'msg': 'real'});
      expect(store.toasts.map((x) => x.msg), ['real']);
    });

    test('a failing handshake closes the connection and reconnects with backoff', () async {
      s.start();
      await settle();
      final kx = Map<String, dynamic>.from(dev.answer(Map<String, dynamic>.from(t.last('hello')!['kx'] as Map)));
      kx['d'] = '00' * 48;
      t.receive(kx);
      await settle();
      expect(s.encrypted, isFalse);
      expect(s.attempts, 1);
      await Future<void>.delayed(const Duration(milliseconds: 60));
      await settle();
      expect(created, 2);
    });

    test('device without encryption: plain hello, session continues in plaintext', () async {
      s.start();
      await settle();
      t.receive(vectorMsg('device hello no auth'));
      await settle();
      expect(s.state, ConnState.ready);
      expect(s.encrypted, isFalse);
      expect(await tokens.encrypts('a1b2c3'), isFalse);
      expect(t.last('time'), isNotNull);
    });

    test('nn refused by a device never seen encrypting: plain hello follows', () async {
      s.start();
      await settle();
      t.receive({'t': 'kx', 'm': 'nn', 'ms': <String>[]});
      await settle();
      expect(t.ofType('hello'), hasLength(2));
      expect(t.last('hello')!.containsKey('kx'), isFalse);
    });

    test('downgrade: a device that encrypted before answers in plaintext', () async {
      await tokens.put('a1b2c3', tok);
      await tokens.setEncrypts('a1b2c3', true);
      s.start();
      await settle();
      t.receive(vectorMsg('device hello no auth'));
      t.receive(vectorMsg('ui full showcase'));
      await settle();
      expect(s.state, ConnState.downgrade);
      expect(t.closed, isTrue);
      expect(store.widgets, isEmpty);
      await Future<void>.delayed(const Duration(milliseconds: 40));
      expect(created, 1, reason: 'no reconnect');
      await s.allowPlaintext();
      expect(await tokens.get('a1b2c3'), isNull);
      expect(await tokens.encrypts('a1b2c3'), isFalse);
      await settle();
      expect(created, 2);
      t.receive(vectorMsg('device hello no auth'));
      await settle();
      expect(s.state, ConnState.ready);
    });

    test('downgrade is detected through the id in the hello when the id was unknown', () async {
      await tokens.setEncrypts('a1b2c3', true);
      s.deviceId = null;
      s.start();
      await settle();
      t.receive(vectorMsg('device hello no auth'));
      await settle();
      expect(s.state, ConnState.downgrade);
    });

    test('downgrade: an nn refusal from a device seen encrypting', () async {
      await tokens.setEncrypts('a1b2c3', true);
      s.start();
      await settle();
      t.receive({'t': 'kx', 'm': 'nn', 'ms': <String>[]});
      await settle();
      expect(s.state, ConnState.downgrade);
    });

    test('OTA data is sent as binary records through the channel', () async {
      s.start();
      await settle();
      await accept();
      await say(hello());
      final before = t.records.length;
      expect(s.sendBinary(Uint8List(4096)), isTrue);
      expect(s.sendBinary(Uint8List(4097)), isFalse);
      expect(t.binary, isEmpty);
      expect(t.records.length, before + 1);
      expect(t.records.last.length, 4096 + recordOverhead);
    });
  });
}
