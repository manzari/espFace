import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:espface/core/proto/hmac.dart';
import 'package:espface/core/session/session.dart';
import 'package:espface/core/session/token_store.dart';
import 'package:espface/core/transport/ble_framer.dart';
import 'package:espface/core/transport/ble_gatt.dart';
import 'package:espface/core/transport/ble_transport.dart';
import 'package:espface/core/transport/line_framer.dart';
import 'package:espface/core/transport/stream_transport.dart';
import 'package:espface/core/transport/transport.dart';
import 'package:espface/features/render/ui_store.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/enc_device.dart';
import 'support/fake_transport.dart';
import 'support/vectors.dart';

/// Device that pairs over nn with PIN 1234, then sends the showcase ui; framing is up to the wire around it.
class ScriptDevice {
  final end = DeviceEnd();
  final records = <Uint8List>[];
  final plain = <Map<String, dynamic>>[];
  final inner = <Map<String, dynamic>>[];

  /// Outputs: (isRecord, bytes); plaintext bytes are the JSON text.
  List<(bool, Uint8List)> onUnit(Uint8List unit) {
    final out = <(bool, Uint8List)>[];
    if (!end.up) {
      final m = Map<String, dynamic>.from(jsonDecode(utf8.decode(unit)) as Map);
      plain.add(m);
      if (m['t'] == 'hello' && m['kx'] != null) {
        out.add((false, Uint8List.fromList(utf8.encode(jsonEncode(end.answer(Map<String, dynamic>.from(m['kx'] as Map)))))));
        out.addAll(end.seal(vectorMsg('device hello pin required with nonce')).map((r) => (true, r)));
      }
      return out;
    }
    records.add(unit);
    for (final m in end.open(records)) {
      inner.add(m);
      if (m['t'] == 'auth') {
        final ok = m['mac'] == hmacPin('1234', '00112233445566778899aabbccddeeff', 'a1b2c3', end.h);
        for (final reply in [
          if (ok) vectorMsg('device auth ok') else {'t': 'auth', 'ok': false, 'left': 2},
          if (ok) vectorMsg('ui full showcase'),
        ]) {
          out.addAll(end.seal(reply).map((r) => (true, r)));
        }
      }
    }
    return out;
  }
}

class _SerialLink implements ByteLink {
  _SerialLink(this.dev) {
    toApp = StreamController<Uint8List>();
  }
  final ScriptDevice dev;
  late final StreamController<Uint8List> toApp;
  final framer = LineFramer(cap: 1 << 20);
  final lines = <String>[];

  @override
  Stream<Uint8List> get input => toApp.stream;
  @override
  Future<void> write(Uint8List data) async {
    for (final ev in framer.feed(data)) {
      if (ev is! LineText) continue;
      lines.add(ev.text);
      final unit = ev.text.startsWith('~') ? base64.decode(ev.text.substring(1)) : Uint8List.fromList(utf8.encode(ev.text));
      for (final (rec, bytes) in dev.onUnit(unit)) {
        toApp.add(Uint8List.fromList(utf8.encode(rec ? '~${base64.encode(bytes)}\n' : '${utf8.decode(bytes)}\n')));
      }
    }
  }

  @override
  Future<void> close() async => toApp.close();
}

class _Gatt implements BleGatt {
  _Gatt(this.dev, this.mtu);
  final ScriptDevice dev;
  final int mtu;
  late _Chan chan;
  @override
  Future<BleChannel> open(String id, {Duration timeout = const Duration(seconds: 20), int mtu = 512}) async => chan = _Chan(dev, this.mtu);
}

class _Chan implements BleChannel {
  _Chan(this.dev, this._mtu);
  final ScriptDevice dev;
  final int _mtu;
  final rx = BleReassembler();
  final tx = BleChunker();
  final notif = StreamController<List<int>>.broadcast();
  final sizes = <int>[];

  @override
  int get mtu => _mtu;
  @override
  Stream<int> get mtuChanges => const Stream.empty();
  @override
  Stream<List<int>> get notifications => notif.stream;
  @override
  Stream<Object?> get disconnected => const Stream.empty();
  @override
  bool get writeWithoutResponse => true;
  @override
  Future<void> write(List<int> packet, {required bool withoutResponse}) async {
    sizes.add(packet.length);
    if (rx.feed(packet) != BleFeed.message) return;
    tx.setMtu(_mtu);
    for (final (_, bytes) in dev.onUnit(Uint8List.fromList(rx.message!))) {
      for (final p in tx.chunk(bytes)) {
        notif.add(p);
      }
    }
  }

  @override
  Future<List<int>> readInfo() async => [];
  @override
  Future<void> close() async {}
}

void main() {
  late MemoryTokenStore tokens;
  late UiStore store;
  late Session s;
  late ScriptDevice dev;

  setUp(() {
    tokens = MemoryTokenStore();
    store = UiStore();
    dev = ScriptDevice();
  });
  tearDown(() => s.dispose());

  Session make(Transport Function() f) => s = Session(transportFactory: f, tokens: tokens, store: store, deviceId: 'a1b2c3', backoff: (_) => const Duration(milliseconds: 10));

  test('stream: records are ~base64 lines, pairing and a multi-record ui work', () async {
    late _SerialLink link;
    make(() => StreamTransport(label: 'mem://0', opener: () async => link = _SerialLink(dev)));
    s.start();
    await settle(20);
    expect(s.encrypted, isTrue);
    expect(s.state, ConnState.pin);
    s.submitPin('1234');
    await settle(30);
    expect(s.state, ConnState.ready);
    expect(store.pages(), isNotEmpty);
    expect(await tokens.get('a1b2c3'), '0123456789abcdef0123456789abcdef');
    expect(link.lines.first, startsWith('{"t":"hello"'));
    expect(link.lines.skip(1).every((l) => l.startsWith('~')), isTrue);
    expect(link.lines.skip(1).every((l) => RegExp(r'^~[A-Za-z0-9+/]+=*$').hasMatch(l)), isTrue);
    expect(dev.inner.map((m) => m['t']), containsAllInOrder(['auth', 'time']));
    expect(s.sendBinary(Uint8List(3)), isFalse);
  });

  test('stream: a plaintext line inside the channel and a garbled ~ line are ignored', () async {
    late _SerialLink link;
    make(() => StreamTransport(label: 'mem://0', opener: () async => link = _SerialLink(dev)));
    s.start();
    await settle(20);
    link.toApp.add(Uint8List.fromList(utf8.encode('{"t":"toast","lvl":"info","msg":"forged"}\n~!!!notbase64\n~AAAA\n')));
    await settle();
    expect(store.toasts, isEmpty);
    expect(s.state, ConnState.pin);
  });

  for (final mtu in [23, 185, 512]) {
    test('ble mtu $mtu: records are raw packet-layer messages', () async {
      final g = _Gatt(dev, mtu);
      make(() => BleTransport('AA:BB', gatt: g));
      s.start();
      await settle(20);
      expect(s.encrypted, isTrue);
      expect(s.state, ConnState.pin);
      s.submitPin('1234');
      await settle(40);
      expect(s.state, ConnState.ready);
      expect(store.pages(), isNotEmpty);
      expect(g.chan.sizes.every((n) => n <= mtu - 3), isTrue);
      expect(dev.plain, hasLength(1), reason: 'only the hello is plaintext');
      expect(dev.inner.map((m) => m['t']), containsAllInOrder(['auth', 'time']));
    });
  }
}
