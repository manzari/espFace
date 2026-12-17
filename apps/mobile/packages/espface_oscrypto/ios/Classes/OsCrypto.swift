import Foundation

#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto  // swift-crypto: the Linux check in scripts/oscrypto-test.sh
#endif

// C functions for dart:ffi. Each returns 1, or 0 when the system refuses the input or the tag.

private func bytes(_ p: UnsafePointer<UInt8>?, _ n: Int32) -> Data {
  guard let p = p, n > 0 else { return Data() }
  return Data(bytes: p, count: Int(n))
}

private func put<T: ContiguousBytes>(_ src: T, _ out: UnsafeMutablePointer<UInt8>, _ n: Int) {
  src.withUnsafeBytes { b in
    if let base = b.baseAddress, n > 0 { UnsafeMutableRawPointer(out).copyMemory(from: base, byteCount: n) }
  }
}

@_cdecl("espface_sha256")
public func espface_sha256(_ data: UnsafePointer<UInt8>?, _ len: Int32, _ out: UnsafeMutablePointer<UInt8>) -> Int32 {
  put(SHA256.hash(data: bytes(data, len)), out, 32)
  return 1
}

@_cdecl("espface_hmac_sha256")
public func espface_hmac_sha256(
  _ key: UnsafePointer<UInt8>?, _ keyLen: Int32, _ data: UnsafePointer<UInt8>?, _ len: Int32,
  _ out: UnsafeMutablePointer<UInt8>
) -> Int32 {
  let mac = HMAC<SHA256>.authenticationCode(for: bytes(data, len), using: SymmetricKey(data: bytes(key, keyLen)))
  put(mac, out, 32)
  return 1
}

@_cdecl("espface_x25519_public")
public func espface_x25519_public(_ scalar: UnsafePointer<UInt8>, _ out: UnsafeMutablePointer<UInt8>) -> Int32 {
  guard let priv = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: bytes(scalar, 32)) else { return 0 }
  put(priv.publicKey.rawRepresentation, out, 32)
  return 1
}

@_cdecl("espface_x25519")
public func espface_x25519(
  _ scalar: UnsafePointer<UInt8>, _ point: UnsafePointer<UInt8>, _ out: UnsafeMutablePointer<UInt8>
) -> Int32 {
  guard let priv = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: bytes(scalar, 32)),
    let pub = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: bytes(point, 32)),
    let shared = try? priv.sharedSecretFromKeyAgreement(with: pub)
  else { return 0 }
  put(shared, out, 32)
  return 1
}

// out takes plainLen + 16 bytes: ciphertext, then tag.
@_cdecl("espface_aead_seal")
public func espface_aead_seal(
  _ key: UnsafePointer<UInt8>, _ nonce: UnsafePointer<UInt8>, _ ad: UnsafePointer<UInt8>?, _ adLen: Int32,
  _ plain: UnsafePointer<UInt8>?, _ plainLen: Int32, _ out: UnsafeMutablePointer<UInt8>
) -> Int32 {
  guard let n = try? ChaChaPoly.Nonce(data: bytes(nonce, 12)),
    let box = try? ChaChaPoly.seal(
      bytes(plain, plainLen), using: SymmetricKey(data: bytes(key, 32)), nonce: n, authenticating: bytes(ad, adLen))
  else { return 0 }
  put(box.ciphertext, out, Int(plainLen))
  put(box.tag, out + Int(plainLen), 16)
  return 1
}

// out takes sealedLen - 16 bytes.
@_cdecl("espface_aead_open")
public func espface_aead_open(
  _ key: UnsafePointer<UInt8>, _ nonce: UnsafePointer<UInt8>, _ ad: UnsafePointer<UInt8>?, _ adLen: Int32,
  _ sealed: UnsafePointer<UInt8>, _ sealedLen: Int32, _ out: UnsafeMutablePointer<UInt8>
) -> Int32 {
  let len = sealedLen - 16
  guard len >= 0, let n = try? ChaChaPoly.Nonce(data: bytes(nonce, 12)),
    let box = try? ChaChaPoly.SealedBox(nonce: n, ciphertext: bytes(sealed, len), tag: bytes(sealed + Int(len), 16)),
    let plain = try? ChaChaPoly.open(box, using: SymmetricKey(data: bytes(key, 32)), authenticating: bytes(ad, adLen))
  else { return 0 }
  put(plain, out, Int(len))
  return 1
}
