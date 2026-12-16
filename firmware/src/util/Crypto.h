#pragma once
#include <stdint.h>
#include <stddef.h>

namespace espface {

// Portable primitives of the encrypted channel (PROTOCOL.md 8): they build natively and on every chip.

// X25519 (RFC 7748): out = scalar * point. x25519Base multiplies the base point.
void x25519(uint8_t out[32], const uint8_t scalar[32], const uint8_t point[32]);
void x25519Base(uint8_t out[32], const uint8_t scalar[32]);

// ChaCha20-Poly1305 (RFC 8439) with the Noise nonce: 4 zero bytes, then n little-endian.
// aeadSeal encrypts data in place and writes the tag. aeadOpen checks the tag first and decrypts in to out
// (same length, may alias) only when it matches.
void aeadSeal(const uint8_t key[32], uint64_t n, const uint8_t* ad, size_t adLen, uint8_t* data, size_t len, uint8_t tag[16]);
bool aeadOpen(const uint8_t key[32], uint64_t n, const uint8_t* ad, size_t adLen, const uint8_t* in, size_t len, const uint8_t tag[16], uint8_t* out);

// Base64 with padding (RFC 4648 section 4). Encode returns the characters written (4 per 3 bytes, no NUL).
// Decode returns the bytes written or -1 on malformed input; out may alias in.
size_t base64Encode(const uint8_t* in, size_t n, char* out);
int base64Decode(const char* in, size_t n, uint8_t* out);

}  // namespace espface
