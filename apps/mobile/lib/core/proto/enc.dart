import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'primitives.dart';
import 'primitives_dart.dart';
import 'primitives_os.dart';

/// Encrypted channel (PROTOCOL.md 8): Noise NN / NNpsk0 (initiator) and the record layer over [primitives].

const encPrologue = 'espface/1';
const flagLast = 1, flagFirst = 2, flagBin = 4;
const recordChunk = 1024;
const recordMaxBinary = 4096;
const recordOverhead = 25;

String hexOf(List<int> b) => b.map((x) => x.toRadixString(16).padLeft(2, '0')).join();

Uint8List unhex(String s) {
  if (s.length.isOdd) throw const FormatException('odd hex');
  final out = Uint8List(s.length ~/ 2);
  for (var i = 0; i < out.length; i++) {
    out[i] = int.parse(s.substring(i * 2, i * 2 + 2), radix: 16);
  }
  return out;
}

// ESPFACE_OS_CRYPTO=true is the iOS build setting: a constant, so the Dart primitives are not compiled in.
const _osOnly = bool.fromEnvironment('ESPFACE_OS_CRYPTO');

/// iOS takes every primitive from the system and has no other implementation to fall back to.
Primitives primitives = _pick();

Primitives _pick() {
  if (_osOnly) return OsPrimitives();
  return Platform.isIOS ? OsPrimitives() : const DartPrimitives();
}

Uint8List _hmac(List<int> key, List<int> data) => primitives.hmac(key, data);
Uint8List _sha(List<int> data) => primitives.sha256(data);
Uint8List _cat(List<List<int>> parts) => catBytes(parts);

Uint8List x25519(List<int> scalar, List<int> u) => primitives.x25519(scalar, u);
Uint8List x25519Public(List<int> priv) => primitives.x25519Public(priv);
Uint8List aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain) => primitives.aeadSeal(key, n, ad, plain);
Uint8List? aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed) => primitives.aeadOpen(key, n, ad, sealed);

/// The pre-shared key of the psk method, derived from the 32-hex session token.
Uint8List pskOf(String token) => _hmac(utf8.encode(token), utf8.encode('$encPrologue psk'));

enum KxMethod {
  nn('Noise_NN_25519_ChaChaPoly_SHA256'),
  psk('Noise_NNpsk0_25519_ChaChaPoly_SHA256');

  const KxMethod(this.protocolName);
  final String protocolName;
}

class SessionKeys {
  const SessionKeys(this.c2d, this.d2c, this.h);
  final Uint8List c2d, d2c;

  /// Handshake hash as 64 lowercase hex characters.
  final String h;
}

class _Symmetric {
  _Symmetric(KxMethod m) : psk = m == KxMethod.psk {
    final name = utf8.encode(m.protocolName);
    h = name.length <= 32 ? (Uint8List(32)..setRange(0, name.length, name)) : _sha(name);
    ck = h;
    mixHash(utf8.encode(encPrologue));
  }
  final bool psk;
  late Uint8List h, ck;
  Uint8List? k;

  void mixHash(List<int> d) => h = _sha(_cat([h, d]));

  List<Uint8List> _hkdf(List<int> ikm, int n) {
    final t = _hmac(ck, ikm);
    final o1 = _hmac(t, [1]);
    final o2 = _hmac(
      t,
      _cat([
        o1,
        [2],
      ]),
    );
    return n == 2
        ? [o1, o2]
        : [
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

  void mixKey(List<int> ikm) {
    final o = _hkdf(ikm, 2);
    ck = o[0];
    k = o[1];
  }

  void mixKeyAndHash(List<int> ikm) {
    final o = _hkdf(ikm, 3);
    ck = o[0];
    mixHash(o[1]);
    k = o[2];
  }

  void ephemeral(List<int> pub) {
    mixHash(pub);
    if (psk) mixKey(pub);
  }

  Uint8List seal() {
    final c = k != null ? aeadSeal(k!, 0, h, const []) : Uint8List(0);
    mixHash(c);
    return c;
  }

  bool open(Uint8List c) {
    if (k != null ? aeadOpen(k!, 0, h, c) == null : c.isNotEmpty) return false;
    mixHash(c);
    return true;
  }

  SessionKeys split() {
    final o = _hkdf(const [], 2);
    return SessionKeys(o[0], o[1], hexOf(h));
  }
}

/// Client side of the Noise handshake: send [msg1] as `kx.d` of the hello, then [finish] the device's `kx.d`.
class Handshake {
  Handshake._(this.method, this._s, this._e, this.msg1);

  factory Handshake.initiate(KxMethod method, {Uint8List? psk, Uint8List? ePriv}) {
    final e = ePriv ?? _randomKey();
    final s = _Symmetric(method);
    if (s.psk) s.mixKeyAndHash(psk!);
    final pub = x25519Public(e);
    s.ephemeral(pub);
    return Handshake._(method, s, e, _cat([pub, s.seal()]));
  }

  static Uint8List _randomKey() {
    final r = math.Random.secure();
    return Uint8List.fromList(List.generate(32, (_) => r.nextInt(256)));
  }

  final KxMethod method;
  final _Symmetric _s;
  final Uint8List _e;
  final Uint8List msg1;

  /// Null when the message is malformed, the DH output is all zero or the tag fails.
  SessionKeys? finish(Uint8List msg2) {
    if (msg2.length != 48) return null;
    final re = msg2.sublist(0, 32);
    _s.ephemeral(re);
    final dh = x25519(_e, re);
    if (dh.every((b) => b == 0)) return null;
    _s.mixKey(dh);
    return _s.open(msg2.sublist(32)) ? _s.split() : null;
  }
}

/// Device side of the handshake, for the demo devices: the answer to [msg1] and the keys as the client derives them.
/// Null when [msg1] is malformed, its tag fails or the DH output is all zero.
(Uint8List, SessionKeys)? respondHandshake(KxMethod method, Uint8List msg1, {Uint8List? psk, Uint8List? ePriv}) {
  final s = _Symmetric(method);
  if (msg1.length != (s.psk ? 48 : 32) || (s.psk && psk == null)) return null;
  if (s.psk) s.mixKeyAndHash(psk!);
  final re = msg1.sublist(0, 32);
  s.ephemeral(re);
  if (!s.open(msg1.sublist(32))) return null;
  final e = ePriv ?? Handshake._randomKey();
  final pub = x25519Public(e);
  s.ephemeral(pub);
  final dh = x25519(e, re);
  if (dh.every((b) => b == 0)) return null;
  s.mixKey(dh);
  return (_cat([pub, s.seal()]), s.split());
}

class Opened {
  const Opened.message(this.binary, this.data) : oversize = false;
  const Opened.oversize() : binary = false, data = null, oversize = true;
  final bool binary;
  final Uint8List? data;
  final bool oversize;
}

/// Record layer of one side (PROTOCOL.md 8.3): [seal] numbers records, [open] applies the four receiver rules.
class Channel {
  Channel(this.keys, {this.maxText = 1 << 20, this.maxBin = recordMaxBinary});
  final SessionKeys keys;
  final int maxText, maxBin;
  int _tx = 0;
  int _last = -1;
  bool _open = false;
  bool _bin = false;
  final List<Uint8List> _chunks = [];
  int _size = 0;

  String get h => keys.h;

  Uint8List seal(int flags, List<int> payload) {
    final ctr = ByteData(8)..setUint64(0, _tx, Endian.little);
    final sealed = aeadSeal(keys.c2d, _tx, const [], [flags, ...payload]);
    _tx++;
    return _cat([ctr.buffer.asUint8List(), sealed]);
  }

  /// One message as records of at most [chunk] payload bytes; a binary frame is a single record.
  List<Uint8List> sealMessage(List<int> data, {bool binary = false, int chunk = recordChunk}) {
    if (binary) return [seal(flagFirst | flagLast | flagBin, data)];
    final out = <Uint8List>[];
    for (var off = 0; off == 0 || off < data.length; off += chunk) {
      final end = math.min(data.length, off + chunk);
      out.add(seal((off == 0 ? flagFirst : 0) | (end >= data.length ? flagLast : 0), data.sublist(off, end)));
    }
    return out;
  }

  /// Null: dropped, or the message is still incomplete.
  Opened? open(List<int> rec) {
    if (rec.length < recordOverhead) return null;
    final ctr = ByteData.sublistView(Uint8List.fromList(rec.sublist(0, 8))).getUint64(0, Endian.little);
    if (ctr < 0 || ctr <= _last) return null;
    final plain = aeadOpen(keys.d2c, ctr, const [], rec.sublist(8));
    if (plain == null) return null;
    final prev = _last;
    _last = ctr;
    final flags = plain[0];
    final payload = Uint8List.sublistView(plain, 1);
    if (flags & flagFirst != 0) {
      _open = true;
      _bin = flags & flagBin != 0;
      _chunks.clear();
      _size = 0;
    } else if (!_open || ctr != prev + 1) {
      _open = false;
      return null;
    }
    _chunks.add(payload);
    _size += payload.length;
    if (_size > (_bin ? maxBin : maxText)) {
      _open = false;
      return const Opened.oversize();
    }
    if (flags & flagLast == 0) return null;
    _open = false;
    return Opened.message(_bin, _cat(_chunks));
  }
}
