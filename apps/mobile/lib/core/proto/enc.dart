import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

/// Encrypted channel (PROTOCOL.md 8): X25519, ChaCha20-Poly1305, Noise NN / NNpsk0 (initiator) and the record layer.
/// BigInt arithmetic is not constant time; the keys here live only for one session.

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

bool _eq(List<int> a, List<int> b) {
  if (a.length != b.length) return false;
  var d = 0;
  for (var i = 0; i < a.length; i++) {
    d |= a[i] ^ b[i];
  }
  return d == 0;
}

Uint8List _cat(List<List<int>> parts) {
  final b = BytesBuilder(copy: false);
  for (final p in parts) {
    b.add(p);
  }
  return b.takeBytes();
}

Uint8List _hmac(List<int> key, List<int> data) => Uint8List.fromList(Hmac(sha256, key).convert(data).bytes);
Uint8List _sha(List<int> data) => Uint8List.fromList(sha256.convert(data).bytes);

BigInt _leInt(List<int> b) {
  var r = BigInt.zero;
  for (var i = b.length - 1; i >= 0; i--) {
    r = (r << 8) | BigInt.from(b[i]);
  }
  return r;
}

Uint8List _leBytes(BigInt v, int n) {
  final out = Uint8List(n);
  for (var i = 0; i < n; i++) {
    out[i] = (v & BigInt.from(255)).toInt();
    v >>= 8;
  }
  return out;
}

final _p25519 = (BigInt.one << 255) - BigInt.from(19);
final _a24 = BigInt.from(121665);

/// RFC 7748 X25519. The scalar is clamped and the top bit of u is masked.
Uint8List x25519(List<int> scalar, List<int> u) {
  final k = Uint8List.fromList(scalar);
  k[0] &= 248;
  k[31] &= 127;
  k[31] |= 64;
  final kn = _leInt(k);
  final ub = Uint8List.fromList(u);
  ub[31] &= 127;
  final x1 = _leInt(ub) % _p25519;
  final p = _p25519;
  var x2 = BigInt.one, z2 = BigInt.zero, x3 = x1, z3 = BigInt.one;
  var swap = 0;
  for (var t = 254; t >= 0; t--) {
    final kt = ((kn >> t) & BigInt.one).toInt();
    swap ^= kt;
    if (swap == 1) {
      final tx = x2, tz = z2;
      x2 = x3;
      z2 = z3;
      x3 = tx;
      z3 = tz;
    }
    swap = kt;
    final a = (x2 + z2) % p, aa = (a * a) % p;
    final b = (x2 - z2) % p, bb = (b * b) % p;
    final e = (aa - bb) % p;
    final c = (x3 + z3) % p, d = (x3 - z3) % p;
    final da = (d * a) % p, cb = (c * b) % p;
    final s = (da + cb) % p, df = (da - cb) % p;
    x3 = (s * s) % p;
    z3 = (x1 * ((df * df) % p)) % p;
    x2 = (aa * bb) % p;
    z2 = (e * ((aa + _a24 * e) % p)) % p;
  }
  if (swap == 1) {
    final tx = x2, tz = z2;
    x2 = x3;
    z2 = z3;
    x3 = tx;
    z3 = tz;
  }
  return _leBytes((x2 * z2.modPow(p - BigInt.two, p)) % p, 32);
}

Uint8List x25519Public(List<int> priv) => x25519(priv, Uint8List(32)..[0] = 9);

int _rotl(int v, int n) => ((v << n) | (v >> (32 - n))) & 0xffffffff;

void _qr(Uint32List s, int a, int b, int c, int d) {
  s[a] = (s[a] + s[b]) & 0xffffffff;
  s[d] = _rotl(s[d] ^ s[a], 16);
  s[c] = (s[c] + s[d]) & 0xffffffff;
  s[b] = _rotl(s[b] ^ s[c], 12);
  s[a] = (s[a] + s[b]) & 0xffffffff;
  s[d] = _rotl(s[d] ^ s[a], 8);
  s[c] = (s[c] + s[d]) & 0xffffffff;
  s[b] = _rotl(s[b] ^ s[c], 7);
}

Uint8List _chachaBlock(Uint8List key, int counter, Uint8List nonce) {
  final init = Uint32List(16);
  init[0] = 0x61707865;
  init[1] = 0x3320646e;
  init[2] = 0x79622d32;
  init[3] = 0x6b206574;
  final kd = ByteData.sublistView(key), nd = ByteData.sublistView(nonce);
  for (var i = 0; i < 8; i++) {
    init[4 + i] = kd.getUint32(i * 4, Endian.little);
  }
  init[12] = counter;
  for (var i = 0; i < 3; i++) {
    init[13 + i] = nd.getUint32(i * 4, Endian.little);
  }
  final s = Uint32List.fromList(init);
  for (var i = 0; i < 10; i++) {
    _qr(s, 0, 4, 8, 12);
    _qr(s, 1, 5, 9, 13);
    _qr(s, 2, 6, 10, 14);
    _qr(s, 3, 7, 11, 15);
    _qr(s, 0, 5, 10, 15);
    _qr(s, 1, 6, 11, 12);
    _qr(s, 2, 7, 8, 13);
    _qr(s, 3, 4, 9, 14);
  }
  final out = ByteData(64);
  for (var i = 0; i < 16; i++) {
    out.setUint32(i * 4, (s[i] + init[i]) & 0xffffffff, Endian.little);
  }
  return out.buffer.asUint8List();
}

Uint8List _chachaXor(Uint8List key, Uint8List nonce, List<int> data) {
  final out = Uint8List(data.length);
  for (var off = 0, ctr = 1; off < data.length; off += 64, ctr++) {
    final ks = _chachaBlock(key, ctr, nonce);
    final n = math.min(64, data.length - off);
    for (var i = 0; i < n; i++) {
      out[off + i] = data[off + i] ^ ks[i];
    }
  }
  return out;
}

final _poly1305P = (BigInt.one << 130) - BigInt.from(5);
final _clampR = BigInt.parse('0ffffffc0ffffffc0ffffffc0fffffff', radix: 16);

Uint8List _poly1305(Uint8List key, List<int> msg) {
  final r = _leInt(key.sublist(0, 16)) & _clampR;
  final s = _leInt(key.sublist(16, 32));
  var acc = BigInt.zero;
  for (var off = 0; off < msg.length; off += 16) {
    final end = math.min(off + 16, msg.length);
    final block = Uint8List(end - off + 1)
      ..setRange(0, end - off, msg, off)
      ..[end - off] = 1;
    acc = ((acc + _leInt(block)) * r) % _poly1305P;
  }
  return _leBytes((acc + s) & ((BigInt.one << 128) - BigInt.one), 16);
}

Uint8List _nonce(int n) => Uint8List(12)..buffer.asByteData().setUint64(4, n, Endian.little);

Uint8List _tag(Uint8List key, Uint8List nonce, List<int> ad, List<int> ct) {
  final pk = _chachaBlock(key, 0, nonce).sublist(0, 32);
  Uint8List pad(List<int> d) => Uint8List((16 - d.length % 16) % 16);
  final lens = ByteData(16)
    ..setUint64(0, ad.length, Endian.little)
    ..setUint64(8, ct.length, Endian.little);
  return _poly1305(pk, _cat([ad, pad(ad), ct, pad(ct), lens.buffer.asUint8List()]));
}

/// RFC 8439 AEAD with nonce `00000000 || n` (n little-endian); returns ciphertext || 16-byte tag.
Uint8List aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain) {
  final nonce = _nonce(n);
  final ct = _chachaXor(key, nonce, plain);
  return _cat([ct, _tag(key, nonce, ad, ct)]);
}

/// Null when the tag does not verify or the input is shorter than a tag.
Uint8List? aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed) {
  if (sealed.length < 16) return null;
  final nonce = _nonce(n);
  final ct = sealed.sublist(0, sealed.length - 16);
  if (!_eq(_tag(key, nonce, ad, ct), sealed.sublist(sealed.length - 16))) return null;
  return _chachaXor(key, nonce, ct);
}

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
