import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:espface/core/proto/enc.dart';
import 'package:espface/core/proto/primitives_dart.dart';

// Always the Dart primitives, so the device stays an independent peer of a client on the system ones.
const _p = DartPrimitives();

Uint8List _cat(List<List<int>> p) => Uint8List.fromList([for (final x in p) ...x]);
Uint8List _sha(List<int> d) => Uint8List.fromList(sha256.convert(d).bytes);
Uint8List _hmac(List<int> k, List<int> d) => Uint8List.fromList(Hmac(sha256, k).convert(d).bytes);

/// Device role of the Noise handshake, written separately from the client code for the tests.
class NoiseResponder {
  NoiseResponder(this.method, {this.psk});
  final KxMethod method;
  final Uint8List? psk;
  late Uint8List _h, _ck;
  Uint8List? _k;

  List<Uint8List> _hkdf(List<int> ikm) {
    final t = _hmac(_ck, ikm);
    final o1 = _hmac(t, [1]);
    final o2 = _hmac(
      t,
      _cat([
        o1,
        [2],
      ]),
    );
    return [
      o1,
      o2,
      _hmac(
        t,
        _cat([
          o2,
          [3],
        ]),
      ),
    ];
  }

  void _mixHash(List<int> d) => _h = _sha(_cat([_h, d]));

  void _eph(List<int> pub) {
    _mixHash(pub);
    if (method == KxMethod.psk) {
      final o = _hkdf(pub);
      _ck = o[0];
      _k = o[1];
    }
  }

  /// Returns the second message and the keys as seen by the client, or null when msg1 does not verify.
  (Uint8List, SessionKeys)? run(Uint8List msg1, {required Uint8List ePriv}) {
    final name = utf8.encode(method.protocolName);
    _h = name.length <= 32 ? (Uint8List(32)..setRange(0, name.length, name)) : _sha(name);
    _ck = _h;
    _mixHash(utf8.encode(encPrologue));
    if (method == KxMethod.psk) {
      final o = _hkdf(psk!);
      _ck = o[0];
      _mixHash(o[1]);
      _k = o[2];
    }
    if (msg1.length != (method == KxMethod.psk ? 48 : 32)) return null;
    final re = msg1.sublist(0, 32);
    _eph(re);
    final tag = msg1.sublist(32);
    if (_k != null) {
      if (_p.aeadOpen(_k!, 0, _h, tag) == null) return null;
    }
    _mixHash(tag);
    final e = _p.x25519Public(ePriv);
    _eph(e);
    final dh = _p.x25519(ePriv, re);
    if (dh.every((b) => b == 0)) return null;
    final o = _hkdf(dh);
    _ck = o[0];
    _k = o[1];
    final c = _p.aeadSeal(_k!, 0, _h, const []);
    _mixHash(c);
    final s = _hkdf(const []);
    return (_cat([e, c]), SessionKeys(s[0], s[1], hexOf(_h)));
  }
}

/// The far end of a [FakeTransport]-like link: answers a client hello with `kx`, then seals and opens records.
class DeviceEnd {
  Channel? _tx, _rx;
  String h = '';
  int _read = 0;

  bool get up => _tx != null;

  /// Handles the `kx` of a client hello; returns the `kx` answer message (refusal when it does not verify).
  Map<String, dynamic> answer(Map<String, dynamic> kx, {String? token}) {
    final m = kx['m'] == 'psk' ? KxMethod.psk : KxMethod.nn;
    final refused = {
      't': 'kx',
      'm': kx['m'],
      'ms': ['nn', 'psk'],
    };
    if (m == KxMethod.psk && token == null) return refused;
    final r = NoiseResponder(m, psk: token != null ? pskOf(token) : null).run(unhex(kx['d'] as String), ePriv: Uint8List.fromList(List.generate(32, (i) => i + 3)));
    if (r == null) return refused;
    _tx = Channel(SessionKeys(r.$2.d2c, r.$2.c2d, r.$2.h));
    _rx = Channel(SessionKeys(r.$2.d2c, r.$2.c2d, r.$2.h));
    h = r.$2.h;
    return {'t': 'kx', 'm': kx['m'], 'd': hexOf(r.$1)};
  }

  List<Uint8List> seal(Map<String, dynamic> msg) => _tx!.sealMessage(utf8.encode(jsonEncode(msg)));

  /// Messages the client sent as records since the last call.
  List<Map<String, dynamic>> open(List<Uint8List> records) {
    final out = <Map<String, dynamic>>[];
    for (; _read < records.length; _read++) {
      final o = _rx!.open(records[_read]);
      if (o != null && !o.binary) out.add(Map<String, dynamic>.from(jsonDecode(utf8.decode(o.data!)) as Map));
    }
    return out;
  }
}
