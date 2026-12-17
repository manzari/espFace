import 'dart:ffi';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

/// The library with the system primitives is missing; there is no other implementation to fall back to.
class OsCryptoUnavailable implements Exception {
  const OsCryptoUnavailable(this.cause);
  final Object cause;
  @override
  String toString() => 'system crypto unavailable: $cause';
}

typedef _HashC = Int32 Function(Pointer<Uint8>, Int32, Pointer<Uint8>);
typedef _Hash = int Function(Pointer<Uint8>, int, Pointer<Uint8>);
typedef _HmacC = Int32 Function(Pointer<Uint8>, Int32, Pointer<Uint8>, Int32, Pointer<Uint8>);
typedef _Hmac = int Function(Pointer<Uint8>, int, Pointer<Uint8>, int, Pointer<Uint8>);
typedef _PubC = Int32 Function(Pointer<Uint8>, Pointer<Uint8>);
typedef _Pub = int Function(Pointer<Uint8>, Pointer<Uint8>);
typedef _DhC = Int32 Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<Uint8>);
typedef _Dh = int Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<Uint8>);
typedef _AeadC =
    Int32 Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<Uint8>, Int32, Pointer<Uint8>, Int32, Pointer<Uint8>);
typedef _Aead = int Function(Pointer<Uint8>, Pointer<Uint8>, Pointer<Uint8>, int, Pointer<Uint8>, int, Pointer<Uint8>);

/// SHA-256, HMAC-SHA256, X25519 and ChaCha20-Poly1305 of the operating system (CryptoKit on iOS).
class OsCrypto {
  /// [lib] is for tests; an app gets the framework that the plugin builds.
  factory OsCrypto([DynamicLibrary? lib]) {
    try {
      final l = lib ?? _open();
      return OsCrypto._(
        l.lookupFunction<_HashC, _Hash>('espface_sha256'),
        l.lookupFunction<_HmacC, _Hmac>('espface_hmac_sha256'),
        l.lookupFunction<_PubC, _Pub>('espface_x25519_public'),
        l.lookupFunction<_DhC, _Dh>('espface_x25519'),
        l.lookupFunction<_AeadC, _Aead>('espface_aead_seal'),
        l.lookupFunction<_AeadC, _Aead>('espface_aead_open'),
      );
    } on ArgumentError catch (e) {
      throw OsCryptoUnavailable(e);
    }
  }

  OsCrypto._(this._sha, this._hmac, this._pub, this._dh, this._seal, this._open2);

  final _Hash _sha;
  final _Hmac _hmac;
  final _Pub _pub;
  final _Dh _dh;
  final _Aead _seal, _open2;

  // A dynamic framework with use_frameworks!, part of the executable when the pods are linked statically.
  static DynamicLibrary _open() {
    try {
      return DynamicLibrary.open('espface_oscrypto.framework/espface_oscrypto');
    } on ArgumentError {
      return DynamicLibrary.process();
    }
  }

  static Pointer<Uint8> _in(Arena a, List<int> d, [int? size]) {
    if (size != null && d.length != size) throw ArgumentError.value(d.length, 'length', 'expected $size bytes');
    final p = a<Uint8>(d.isEmpty ? 1 : d.length);
    p.asTypedList(d.length).setAll(0, d);
    return p;
  }

  static Uint8List _out(Pointer<Uint8> p, int n) => Uint8List.fromList(p.asTypedList(n));

  Uint8List sha256(List<int> data) => using((a) {
    final out = a<Uint8>(32);
    if (_sha(_in(a, data), data.length, out) != 1) throw StateError('sha256');
    return _out(out, 32);
  });

  Uint8List hmacSha256(List<int> key, List<int> data) => using((a) {
    final out = a<Uint8>(32);
    if (_hmac(_in(a, key), key.length, _in(a, data), data.length, out) != 1) throw StateError('hmac');
    return _out(out, 32);
  });

  /// Null when the system refuses the 32-byte scalar.
  Uint8List? x25519Public(List<int> scalar) => using((a) {
    final out = a<Uint8>(32);
    return _pub(_in(a, scalar, 32), out) == 1 ? _out(out, 32) : null;
  });

  /// Null when the system refuses an input or the result (some reject the all-zero output of a low order point).
  Uint8List? x25519(List<int> scalar, List<int> point) => using((a) {
    final out = a<Uint8>(32);
    return _dh(_in(a, scalar, 32), _in(a, point, 32), out) == 1 ? _out(out, 32) : null;
  });

  /// RFC 8439 with a 12-byte nonce; ciphertext || 16-byte tag.
  Uint8List aeadSeal(List<int> key, List<int> nonce, List<int> ad, List<int> plain) => using((a) {
    final out = a<Uint8>(plain.length + 16);
    if (_seal(_in(a, key, 32), _in(a, nonce, 12), _in(a, ad), ad.length, _in(a, plain), plain.length, out) != 1) {
      throw StateError('seal');
    }
    return _out(out, plain.length + 16);
  });

  /// Null when the tag does not verify or the input is shorter than a tag.
  Uint8List? aeadOpen(List<int> key, List<int> nonce, List<int> ad, List<int> sealed) {
    if (sealed.length < 16) return null;
    return using((a) {
      final n = sealed.length - 16;
      final out = a<Uint8>(n == 0 ? 1 : n);
      final ok = _open2(_in(a, key, 32), _in(a, nonce, 12), _in(a, ad), ad.length, _in(a, sealed), sealed.length, out) == 1;
      return ok ? _out(out, n) : null;
    });
  }
}
