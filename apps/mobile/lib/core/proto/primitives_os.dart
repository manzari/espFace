import 'dart:ffi';
import 'dart:typed_data';

import 'package:espface_oscrypto/espface_oscrypto.dart';

import 'primitives.dart';

export 'package:espface_oscrypto/espface_oscrypto.dart' show OsCryptoUnavailable;

/// The primitives of the operating system: CryptoKit on iOS.
class OsPrimitives implements Primitives {
  OsPrimitives([DynamicLibrary? lib]) : _os = OsCrypto(lib);
  final OsCrypto _os;

  @override
  Uint8List sha256(List<int> data) => _os.sha256(data);

  @override
  Uint8List hmac(List<int> key, List<int> data) => _os.hmacSha256(key, data);

  @override
  Uint8List x25519(List<int> scalar, List<int> u) => _os.x25519(scalar, u) ?? Uint8List(32);

  @override
  Uint8List x25519Public(List<int> priv) => _os.x25519Public(priv) ?? (throw StateError('x25519'));

  @override
  Uint8List aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain) => _os.aeadSeal(key, nonceOf(n), ad, plain);

  @override
  Uint8List? aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed) =>
      _os.aeadOpen(key, nonceOf(n), ad, sealed);
}
