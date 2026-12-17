import 'dart:math' as math;
import 'dart:typed_data';

import 'package:crypto/crypto.dart' as c;

import 'primitives.dart';

/// The primitives in Dart, for every platform but iOS. BigInt arithmetic is not constant time; the keys here live
/// only for one session.
class DartPrimitives implements Primitives {
  const DartPrimitives();

  @override
  Uint8List sha256(List<int> data) => Uint8List.fromList(c.sha256.convert(data).bytes);

  @override
  Uint8List hmac(List<int> key, List<int> data) => Uint8List.fromList(c.Hmac(c.sha256, key).convert(data).bytes);

  @override
  Uint8List x25519(List<int> scalar, List<int> u) => _x25519(scalar, u);

  @override
  Uint8List x25519Public(List<int> priv) => _x25519(priv, Uint8List(32)..[0] = 9);

  @override
  Uint8List aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain) => _aeadSeal(key, n, ad, plain);

  @override
  Uint8List? aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed) => _aeadOpen(key, n, ad, sealed);
}

bool _eq(List<int> a, List<int> b) {
  if (a.length != b.length) return false;
  var d = 0;
  for (var i = 0; i < a.length; i++) {
    d |= a[i] ^ b[i];
  }
  return d == 0;
}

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

Uint8List _x25519(List<int> scalar, List<int> u) {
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

Uint8List _tag(Uint8List key, Uint8List nonce, List<int> ad, List<int> ct) {
  final pk = _chachaBlock(key, 0, nonce).sublist(0, 32);
  Uint8List pad(List<int> d) => Uint8List((16 - d.length % 16) % 16);
  final lens = ByteData(16)
    ..setUint64(0, ad.length, Endian.little)
    ..setUint64(8, ct.length, Endian.little);
  return _poly1305(pk, catBytes([ad, pad(ad), ct, pad(ct), lens.buffer.asUint8List()]));
}

Uint8List _aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain) {
  final nonce = nonceOf(n);
  final ct = _chachaXor(key, nonce, plain);
  return catBytes([ct, _tag(key, nonce, ad, ct)]);
}

Uint8List? _aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed) {
  if (sealed.length < 16) return null;
  final nonce = nonceOf(n);
  final ct = sealed.sublist(0, sealed.length - 16);
  if (!_eq(_tag(key, nonce, ad, ct), sealed.sublist(sealed.length - 16))) return null;
  return _chachaXor(key, nonce, ct);
}
