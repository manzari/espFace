#pragma once
#include "../core/Platform.h"
#include <stdlib.h>

namespace espface {

// Encrypted channel (PROTOCOL.md 8): Noise NN / NNpsk0 with empty payloads, then sealed records.

enum : uint8_t { ENC_LAST = 1, ENC_FIRST = 2, ENC_BIN = 4 };
enum : size_t { ENC_HEAD = 9, ENC_TAG = 16, ENC_OVERHEAD = 25, ENC_MAX_BIN = 4096 };

// Noise SymmetricState for the two patterns.
struct Noise {
  uint8_t h[32], ck[32], k[32];
  bool hasKey = false, psk = false;
  void init(bool withPsk);
  void mixHash(const uint8_t* d, size_t n);
  void mixKey(const uint8_t* ikm, size_t n);
  void mixKeyAndHash(const uint8_t ikm[32]);
  void ephemeral(const uint8_t pub[32]);
  size_t seal(uint8_t out[16]);              // the empty payload: a tag once a key is set, else nothing
  bool open(const uint8_t* c, size_t n);
  void split(uint8_t c2d[32], uint8_t d2c[32]);
};

struct EncKeys { uint8_t c2d[32], d2c[32], h[32]; };

void pskOf(const char* token, uint8_t out[32]);

// Device half of the handshake. msg1 is 32 bytes (nn) or 48 (psk); psk is null for nn. Writes 48 bytes to msg2.
// False when msg1 does not verify or the shared secret is all zero.
bool kxRespond(const uint8_t* psk, const uint8_t* msg1, size_t len, const uint8_t ePriv[32], uint8_t msg2[48], EncKeys& out);

// Record layer of one session, device side.
struct Enc {
  uint8_t txKey[32], rxKey[32];
  char h[65];
  uint64_t tx = 0, rxLast = 0;
  bool rxAny = false, keyed = false;
  char* part = nullptr;            // a chunked C->D message being reassembled
  size_t partLen = 0;
  bool partOpen = false;

  Enc(const EncKeys& k, bool pskKeyed);
  ~Enc() { free(part); }
  Enc(const Enc&) = delete;
  Enc& operator=(const Enc&) = delete;

  // rec holds the payload at rec + ENC_HEAD; fills counter and flags, encrypts in place, appends the tag.
  size_t seal(uint8_t* rec, uint8_t flags, size_t payloadLen);
  // Opens a record into out (flags, then payload: len - 24 bytes). False for a replay or a bad tag.
  bool open(const uint8_t* rec, size_t len, uint8_t* out);
  void dropPart() { free(part); part = nullptr; partLen = 0; partOpen = false; }
};

}  // namespace espface
