#pragma once
#include "../core/Platform.h"
#include "../sys/Store.h"
#include "Enc.h"

namespace espface {

class Transport;
class Ui;

struct Client {
  bool used = false;
  bool authed = false;
  bool ready = false;           // ui and upd delivered, onConnect fired
  bool helloSeen = false;
  bool isWeb = false;
  bool isHub = false;
  uint8_t slot = 0;
  Transport* tr = nullptr;
  Ui* ui = nullptr;
  int8_t page = -1;             // index of the page the client views; -1 = every page (page all, or a UI without pages)
  bool hasNonce = false;
  char nonce[33] = {0};
  uint32_t lastFlush = 0;
  uint32_t connectedAt = 0;
  Enc* enc = nullptr;           // set once the session is encrypted (PROTOCOL.md 8)

  void reset() { delete enc; *this = Client(); }
};

// PIN, lockout and session tokens. Tokens live in the store as t0..t7. Each lockout in a row lasts twice as long,
// up to LockMaxSeconds; a correct PIN or LockForgetMs without a wrong one starts over at LockSeconds.
class Auth {
 public:
  enum { MaxTokens = 8, LockAfter = 5, LockSeconds = 60, LockMaxSeconds = 3600, LockForgetMs = 6 * 3600 * 1000 };
  void begin(Store* store);
  void setPin(const char* pin, bool force = false);   // sketch-level; a PIN set at runtime wins unless force
  bool setPinRuntime(const char* pin);                  // from sys pin.set; clears tokens
  bool hasPin() const { return pin_.length() > 0; }
  const Str& pin() const { return pin_; }
  bool validToken(const char* tok);
  uint8_t tokenCount() const { return ntok_; }
  const Str& token(uint8_t i) const { return tokens_[i]; }
  Str issueToken();
  void revoke();
  uint32_t lockLeft(uint32_t now) const;
  // returns true on success; on failure updates counters. left/lock report the state.
  bool check(const char* mac, const char* nonce, const char* deviceId, const char* pinOverride, uint32_t now, uint8_t& left, uint32_t& lock);
  void makeNonce(char out[33]);

 private:
  void loadTokens();
  Store* store_ = nullptr;
  Str pin_;
  uint8_t failed_ = 0, lockLevel_ = 0;
  uint32_t lockUntil_ = 0, lastFail_ = 0;
  Str tokens_[MaxTokens];
  uint8_t ntok_ = 0;
};

}  // namespace espface
