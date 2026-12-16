#include "Enc.h"
#include "../util/Crypto.h"
#include "../util/Hmac.h"

namespace espface {

static const char kPrologue[] = "espface/1";

static void hkdf(const uint8_t ck[32], const uint8_t* ikm, size_t n, uint8_t o1[32], uint8_t o2[32], uint8_t* o3) {
  uint8_t t[32], b[33];
  hmacSha256(ck, 32, ikm, n, t);
  b[0] = 1; hmacSha256(t, 32, b, 1, o1);
  memcpy(b, o1, 32); b[32] = 2; hmacSha256(t, 32, b, 33, o2);
  if (o3) { memcpy(b, o2, 32); b[32] = 3; hmacSha256(t, 32, b, 33, o3); }
}

void Noise::init(bool withPsk) {
  psk = withPsk; hasKey = false;
  if (psk) sha256((const uint8_t*)"Noise_NNpsk0_25519_ChaChaPoly_SHA256", 36, h);
  else memcpy(h, "Noise_NN_25519_ChaChaPoly_SHA256", 32);
  memcpy(ck, h, 32);
  mixHash((const uint8_t*)kPrologue, sizeof kPrologue - 1);
}

void Noise::mixHash(const uint8_t* d, size_t n) {
  uint8_t b[32 + 48];
  if (n > 48) n = 48;
  memcpy(b, h, 32);
  if (n) memcpy(b + 32, d, n);
  sha256(b, 32 + n, h);
}

void Noise::mixKey(const uint8_t* ikm, size_t n) {
  uint8_t nck[32];
  hkdf(ck, ikm, n, nck, k, nullptr);
  memcpy(ck, nck, 32);
  hasKey = true;
}

void Noise::mixKeyAndHash(const uint8_t ikm[32]) {
  uint8_t nck[32], th[32];
  hkdf(ck, ikm, 32, nck, th, k);
  memcpy(ck, nck, 32);
  mixHash(th, 32);
  hasKey = true;
}

void Noise::ephemeral(const uint8_t pub[32]) { mixHash(pub, 32); if (psk) mixKey(pub, 32); }

size_t Noise::seal(uint8_t out[16]) {
  size_t n = 0;
  if (hasKey) { aeadSeal(k, 0, h, 32, out, 0, out); n = 16; }
  mixHash(out, n);
  return n;
}

bool Noise::open(const uint8_t* c, size_t n) {
  if (hasKey) { uint8_t none; if (n != 16 || !aeadOpen(k, 0, h, 32, c, 0, c, &none)) return false; }
  else if (n) return false;
  mixHash(c, n);
  return true;
}

void Noise::split(uint8_t c2d[32], uint8_t d2c[32]) { hkdf(ck, ck, 0, c2d, d2c, nullptr); }

void pskOf(const char* token, uint8_t out[32]) {
  static const char label[] = "espface/1 psk";
  hmacSha256((const uint8_t*)token, strlen(token), (const uint8_t*)label, sizeof label - 1, out);
}

bool kxRespond(const uint8_t* psk, const uint8_t* msg1, size_t len, const uint8_t ePriv[32], uint8_t msg2[48], EncKeys& out) {
  Noise s;
  s.init(psk != nullptr);
  if (len != (psk ? 48u : 32u)) return false;
  if (psk) s.mixKeyAndHash(psk);
  s.ephemeral(msg1);
  if (!s.open(msg1 + 32, len - 32)) return false;
  uint8_t dh[32], any = 0;
  x25519(dh, ePriv, msg1);
  for (int i = 0; i < 32; i++) any |= dh[i];
  if (!any) return false;
  x25519Base(msg2, ePriv);
  s.ephemeral(msg2);
  s.mixKey(dh, 32);
  s.seal(msg2 + 32);
  s.split(out.c2d, out.d2c);
  memcpy(out.h, s.h, 32);
  return true;
}

Enc::Enc(const EncKeys& keys, bool pskKeyed) : keyed(pskKeyed) {
  memcpy(txKey, keys.d2c, 32);
  memcpy(rxKey, keys.c2d, 32);
  toHex(keys.h, 32, h);
}

size_t Enc::seal(uint8_t* rec, uint8_t flags, size_t payloadLen) {
  for (int i = 0; i < 8; i++) rec[i] = (uint8_t)(tx >> (8 * i));
  rec[8] = flags;
  aeadSeal(txKey, tx, nullptr, 0, rec + 8, payloadLen + 1, rec + ENC_HEAD + payloadLen);
  tx++;
  return payloadLen + ENC_OVERHEAD;
}

bool Enc::open(const uint8_t* rec, size_t len, uint8_t* out) {
  if (len < ENC_OVERHEAD) return false;
  uint64_t ctr = 0;
  for (int i = 0; i < 8; i++) ctr |= (uint64_t)rec[i] << (8 * i);
  if (rxAny && ctr <= rxLast) return false;
  if (!aeadOpen(rxKey, ctr, nullptr, 0, rec + 8, len - 24, rec + len - ENC_TAG, out)) return false;
  rxLast = ctr; rxAny = true;
  return true;
}

}  // namespace espface
