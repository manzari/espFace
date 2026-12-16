#include "Crypto.h"
#include <string.h>

namespace espface {

namespace {

// ---- X25519, after TweetNaCl (public domain): 16 limbs of 16 bits in int64 ----
typedef int64_t gf[16];
const gf k121665 = {0xDB41, 1};

void car(gf o) {
  for (int i = 0; i < 16; i++) {
    o[i] += (1LL << 16);
    int64_t c = o[i] >> 16;
    o[(i + 1) * (i < 15)] += c - 1 + 37 * (c - 1) * (i == 15);
    o[i] -= c * 65536;
  }
}

void sel(gf p, gf q, int b) {
  int64_t c = ~(int64_t)(b - 1);
  for (int i = 0; i < 16; i++) { int64_t t = c & (p[i] ^ q[i]); p[i] ^= t; q[i] ^= t; }
}

void pack(uint8_t* o, const gf n) {
  gf m, t;
  for (int i = 0; i < 16; i++) t[i] = n[i];
  car(t); car(t); car(t);
  for (int j = 0; j < 2; j++) {
    m[0] = t[0] - 0xffed;
    for (int i = 1; i < 15; i++) { m[i] = t[i] - 0xffff - ((m[i - 1] >> 16) & 1); m[i - 1] &= 0xffff; }
    m[15] = t[15] - 0x7fff - ((m[14] >> 16) & 1);
    int b = (int)((m[15] >> 16) & 1);
    m[14] &= 0xffff;
    sel(t, m, 1 - b);
  }
  for (int i = 0; i < 16; i++) { o[2 * i] = (uint8_t)(t[i] & 0xff); o[2 * i + 1] = (uint8_t)(t[i] >> 8); }
}

void unpack(gf o, const uint8_t* n) {
  for (int i = 0; i < 16; i++) o[i] = n[2 * i] + ((int64_t)n[2 * i + 1] << 8);
  o[15] &= 0x7fff;
}

void add(gf o, const gf a, const gf b) { for (int i = 0; i < 16; i++) o[i] = a[i] + b[i]; }
void sub(gf o, const gf a, const gf b) { for (int i = 0; i < 16; i++) o[i] = a[i] - b[i]; }

void mul(gf o, const gf a, const gf b) {
  int64_t t[31];
  for (int i = 0; i < 31; i++) t[i] = 0;
  for (int i = 0; i < 16; i++) for (int j = 0; j < 16; j++) t[i + j] += a[i] * b[j];
  for (int i = 0; i < 15; i++) t[i] += 38 * t[i + 16];
  for (int i = 0; i < 16; i++) o[i] = t[i];
  car(o); car(o);
}

void inv(gf o, const gf in) {
  gf c;
  for (int a = 0; a < 16; a++) c[a] = in[a];
  for (int a = 253; a >= 0; a--) { mul(c, c, c); if (a != 2 && a != 4) mul(c, c, in); }
  for (int a = 0; a < 16; a++) o[a] = c[a];
}

// ---- ChaCha20 ----
inline uint32_t rotl(uint32_t v, int c) { return (v << c) | (v >> (32 - c)); }
inline uint32_t le32(const uint8_t* p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }

#define ESPFACE_QR(a, b, c, d) \
  a += b; d ^= a; d = rotl(d, 16); c += d; b ^= c; b = rotl(b, 12); \
  a += b; d ^= a; d = rotl(d, 8); c += d; b ^= c; b = rotl(b, 7);

void chachaBlock(const uint32_t in[16], uint8_t out[64]) {
  uint32_t x[16];
  memcpy(x, in, sizeof x);
  for (int i = 0; i < 10; i++) {
    ESPFACE_QR(x[0], x[4], x[8], x[12]) ESPFACE_QR(x[1], x[5], x[9], x[13]) ESPFACE_QR(x[2], x[6], x[10], x[14]) ESPFACE_QR(x[3], x[7], x[11], x[15])
    ESPFACE_QR(x[0], x[5], x[10], x[15]) ESPFACE_QR(x[1], x[6], x[11], x[12]) ESPFACE_QR(x[2], x[7], x[8], x[13]) ESPFACE_QR(x[3], x[4], x[9], x[14])
  }
  for (int i = 0; i < 16; i++) {
    uint32_t v = x[i] + in[i];
    out[4 * i] = (uint8_t)v; out[4 * i + 1] = (uint8_t)(v >> 8); out[4 * i + 2] = (uint8_t)(v >> 16); out[4 * i + 3] = (uint8_t)(v >> 24);
  }
}

void chachaInit(uint32_t st[16], const uint8_t key[32], uint64_t n) {
  st[0] = 0x61707865; st[1] = 0x3320646e; st[2] = 0x79622d32; st[3] = 0x6b206574;
  for (int i = 0; i < 8; i++) st[4 + i] = le32(key + 4 * i);
  st[12] = 0; st[13] = 0; st[14] = (uint32_t)n; st[15] = (uint32_t)(n >> 32);
}

// XORs the keystream from block counter 1 on; in and out may alias.
void chachaXor(uint32_t st[16], const uint8_t* in, uint8_t* out, size_t len) {
  uint8_t ks[64];
  for (size_t off = 0; off < len; off += 64) {
    st[12]++;
    chachaBlock(st, ks);
    size_t take = len - off < 64 ? len - off : 64;
    for (size_t i = 0; i < take; i++) out[off + i] = in[off + i] ^ ks[i];
  }
}

// ---- Poly1305, after TweetNaCl: 17 limbs of 8 bits. Every block of the AEAD input is a full 16 bytes. ----
struct Poly { uint32_t r[17], h[17]; };

void polyAdd(uint32_t h[17], const uint32_t c[17]) {
  uint32_t u = 0;
  for (int j = 0; j < 17; j++) { u += h[j] + c[j]; h[j] = u & 255; u >>= 8; }
}

void polyInit(Poly& p, const uint8_t key[16]) {
  for (int j = 0; j < 17; j++) p.r[j] = p.h[j] = 0;
  for (int j = 0; j < 16; j++) p.r[j] = key[j];
  p.r[3] &= 15; p.r[4] &= 252; p.r[7] &= 15; p.r[8] &= 252; p.r[11] &= 15; p.r[12] &= 252; p.r[15] &= 15;
}

void polyBlock(Poly& p, const uint8_t m[16]) {
  uint32_t c[17], x[17];
  for (int j = 0; j < 16; j++) c[j] = m[j];
  c[16] = 1;
  polyAdd(p.h, c);
  for (int i = 0; i < 17; i++) {
    x[i] = 0;
    for (int j = 0; j < 17; j++) x[i] += p.h[j] * ((j <= i) ? p.r[i - j] : 320 * p.r[i + 17 - j]);
  }
  for (int i = 0; i < 17; i++) p.h[i] = x[i];
  uint32_t u = 0;
  for (int j = 0; j < 16; j++) { u += p.h[j]; p.h[j] = u & 255; u >>= 8; }
  u += p.h[16]; p.h[16] = u & 3;
  u = 5 * (u >> 2);
  for (int j = 0; j < 16; j++) { u += p.h[j]; p.h[j] = u & 255; u >>= 8; }
  u += p.h[16]; p.h[16] = u;
}

// Feeds data zero-padded to a multiple of 16 bytes.
void polyPadded(Poly& p, const uint8_t* d, size_t n) {
  for (; n >= 16; d += 16, n -= 16) polyBlock(p, d);
  if (n) { uint8_t b[16] = {0}; memcpy(b, d, n); polyBlock(p, b); }
}

void polyFinish(Poly& p, const uint8_t s[16], uint8_t out[16]) {
  static const uint32_t minusp[17] = {5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 252};
  uint32_t g[17], c[17];
  for (int j = 0; j < 17; j++) g[j] = p.h[j];
  polyAdd(p.h, minusp);
  uint32_t m = (uint32_t)(-(int32_t)(p.h[16] >> 7));
  for (int j = 0; j < 17; j++) p.h[j] ^= m & (g[j] ^ p.h[j]);
  for (int j = 0; j < 16; j++) c[j] = s[j];
  c[16] = 0;
  polyAdd(p.h, c);
  for (int j = 0; j < 16; j++) out[j] = (uint8_t)p.h[j];
}

void aeadTag(uint32_t st[16], const uint8_t* ad, size_t adLen, const uint8_t* ct, size_t len, uint8_t tag[16]) {
  uint8_t otk[64];
  st[12] = 0;
  chachaBlock(st, otk);
  Poly p;
  polyInit(p, otk);
  polyPadded(p, ad, adLen);
  polyPadded(p, ct, len);
  uint8_t lens[16] = {0};
  for (int i = 0; i < 8; i++) { lens[i] = (uint8_t)((uint64_t)adLen >> (8 * i)); lens[8 + i] = (uint8_t)((uint64_t)len >> (8 * i)); }
  polyBlock(p, lens);
  polyFinish(p, otk + 16, tag);
}

const char kB64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

int b64Val(char c) {
  if (c >= 'A' && c <= 'Z') return c - 'A';
  if (c >= 'a' && c <= 'z') return c - 'a' + 26;
  if (c >= '0' && c <= '9') return c - '0' + 52;
  return c == '+' ? 62 : c == '/' ? 63 : -1;
}

}  // namespace

void x25519(uint8_t out[32], const uint8_t scalar[32], const uint8_t point[32]) {
  uint8_t z[32];
  int64_t x[80];
  gf a, b, c, d, e, f;
  for (int i = 0; i < 31; i++) z[i] = scalar[i];
  z[31] = (scalar[31] & 127) | 64;
  z[0] &= 248;
  unpack(x, point);
  for (int i = 0; i < 16; i++) { b[i] = x[i]; d[i] = a[i] = c[i] = 0; }
  a[0] = d[0] = 1;
  for (int i = 254; i >= 0; --i) {
    int r = (z[i >> 3] >> (i & 7)) & 1;
    sel(a, b, r); sel(c, d, r);
    add(e, a, c); sub(a, a, c); add(c, b, d); sub(b, b, d);
    mul(d, e, e); mul(f, a, a); mul(a, c, a); mul(c, b, e);
    add(e, a, c); sub(a, a, c); mul(b, a, a); sub(c, d, f);
    mul(a, c, k121665); add(a, a, d); mul(c, c, a); mul(a, d, f); mul(d, b, x); mul(b, e, e);
    sel(a, b, r); sel(c, d, r);
  }
  for (int i = 0; i < 16; i++) { x[i + 16] = a[i]; x[i + 32] = c[i]; x[i + 48] = b[i]; x[i + 64] = d[i]; }
  inv(x + 32, x + 32);
  mul(x + 16, x + 16, x + 32);
  pack(out, x + 16);
}

void x25519Base(uint8_t out[32], const uint8_t scalar[32]) {
  static const uint8_t base[32] = {9};
  x25519(out, scalar, base);
}

void aeadSeal(const uint8_t key[32], uint64_t n, const uint8_t* ad, size_t adLen, uint8_t* data, size_t len, uint8_t tag[16]) {
  uint32_t st[16];
  chachaInit(st, key, n);
  chachaXor(st, data, data, len);
  aeadTag(st, ad, adLen, data, len, tag);
}

bool aeadOpen(const uint8_t key[32], uint64_t n, const uint8_t* ad, size_t adLen, const uint8_t* in, size_t len, const uint8_t tag[16], uint8_t* out) {
  uint32_t st[16];
  uint8_t want[16];
  chachaInit(st, key, n);
  aeadTag(st, ad, adLen, in, len, want);
  uint8_t diff = 0;
  for (int i = 0; i < 16; i++) diff |= (uint8_t)(want[i] ^ tag[i]);
  if (diff) return false;
  st[12] = 0;
  chachaXor(st, in, out, len);
  return true;
}

size_t base64Encode(const uint8_t* in, size_t n, char* out) {
  size_t o = 0;
  for (size_t i = 0; i < n; i += 3) {
    uint32_t v = (uint32_t)in[i] << 16;
    if (i + 1 < n) v |= (uint32_t)in[i + 1] << 8;
    if (i + 2 < n) v |= in[i + 2];
    out[o++] = kB64[v >> 18];
    out[o++] = kB64[(v >> 12) & 63];
    out[o++] = i + 1 < n ? kB64[(v >> 6) & 63] : '=';
    out[o++] = i + 2 < n ? kB64[v & 63] : '=';
  }
  return o;
}

int base64Decode(const char* in, size_t n, uint8_t* out) {
  if (n % 4) return -1;
  size_t o = 0;
  for (size_t i = 0; i < n; i += 4) {
    int pad = (in[i + 2] == '=') + (in[i + 3] == '=');
    if (pad && (i + 4 != n || (in[i + 2] == '=' && in[i + 3] != '='))) return -1;
    int a = b64Val(in[i]), b = b64Val(in[i + 1]), c = pad == 2 ? 0 : b64Val(in[i + 2]), d = pad ? 0 : b64Val(in[i + 3]);
    if (a < 0 || b < 0 || c < 0 || d < 0) return -1;
    uint32_t v = ((uint32_t)a << 18) | ((uint32_t)b << 12) | ((uint32_t)c << 6) | (uint32_t)d;
    out[o++] = (uint8_t)(v >> 16);
    if (pad < 2) out[o++] = (uint8_t)(v >> 8);
    if (pad < 1) out[o++] = (uint8_t)v;
  }
  return (int)o;
}

}  // namespace espface
