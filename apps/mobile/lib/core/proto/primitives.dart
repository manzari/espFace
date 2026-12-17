import 'dart:typed_data';

/// The primitives of the encrypted channel (PROTOCOL.md 8.1).
abstract interface class Primitives {
  Uint8List sha256(List<int> data);
  Uint8List hmac(List<int> key, List<int> data);

  /// RFC 7748 X25519. The scalar is clamped and the top bit of u is masked; all zero for a low order point.
  Uint8List x25519(List<int> scalar, List<int> u);
  Uint8List x25519Public(List<int> priv);

  /// RFC 8439 AEAD with nonce `00000000 || n` (n little-endian); returns ciphertext || 16-byte tag.
  Uint8List aeadSeal(Uint8List key, int n, List<int> ad, List<int> plain);

  /// Null when the tag does not verify or the input is shorter than a tag.
  Uint8List? aeadOpen(Uint8List key, int n, List<int> ad, List<int> sealed);
}

Uint8List nonceOf(int n) => Uint8List(12)..buffer.asByteData().setUint64(4, n, Endian.little);

Uint8List catBytes(List<List<int>> parts) {
  final b = BytesBuilder(copy: false);
  for (final p in parts) {
    b.add(p);
  }
  return b.takeBytes();
}
