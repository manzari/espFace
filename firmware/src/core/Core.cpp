#include "Core.h"
#include <ArduinoJson.h>
#include "../util/Origin.h"

namespace espface {

#define DOC (*(JsonDocument*)doc)

static Value toValue(JsonVariantConst v) {
  if (v.is<bool>()) return Value::ofBool(v.as<bool>());
  if (v.is<const char*>()) return Value::ofStr(v.as<const char*>());
  if (v.is<JsonArrayConst>()) {
    JsonArrayConst a = v.as<JsonArrayConst>();
    if (a.size() == 2 && a[0].is<float>() && a[1].is<float>() && !a[0].is<bool>()) return Value::ofPair((int16_t)a[0].as<float>(), (int16_t)a[1].as<float>());
    return Value();   // other arrays only fit output widgets (table, map), which reject client sets anyway
  }
  if (v.is<float>()) {
    float f = v.as<float>();
    if (v.is<long>() && f == (float)v.as<long>()) return Value::ofInt((int32_t)v.as<long>());
    return Value::ofFloat(f);
  }
  return Value();
}

Core::Core() { uis_.push_back(new Ui("main")); for (uint8_t i = 0; i < ESPFACE_MAX_CLIENTS; i++) clients_[i].slot = i; }
Core::~Core() { for (auto u : uis_) delete u; for (auto& c : clients_) delete c.enc; }

void Core::allowOrigin(const char* origin) { if (origin && origin[0]) { if (origins_.length()) origins_ += '\n'; origins_ += origin; } }
bool Core::originAllowed(const char* origin, const char* host) const { return espface::originAllowed(origin, host, origins_.c_str()); }

void Core::begin(const char* name, Store* store) {
  name_ = name; store_ = store; fw_ = fw_.length() ? fw_ : "0.0.0";
  if (!id_.length()) { uint8_t r[3]; randomBytes(r, 3); char h[7]; toHex(r, 3, h); id_ = h; }
  auth_.begin(store);
  for (auto u : uis_) u->attach(this, store);
  addCap("pin"); addCap("reboot"); addCap("info"); addCap("chart");
  begun_ = true;
  for (auto t : trs_) t->begin();
}

Ui& Core::addUi(const char* name) { Ui* u = new Ui(name); u->attach(this, store_); uis_.push_back(u); return *u; }
Ui* Core::findUi(const char* name) { for (auto u : uis_) if (strcmp(u->name(), name) == 0) return u; return nullptr; }
void Core::addTransport(Transport* t) { t->attach(this); trs_.push_back(t); if (begun_) t->begin(); }
void Core::addCap(const char* cap) { if (!hasCap(cap)) caps_.push_back(Str(cap)); }
void Core::removeCap(const char* cap) { for (size_t i = 0; i < caps_.size(); i++) if (strEq(caps_[i], cap)) { caps_.erase(caps_.begin() + i); return; } }
bool Core::hasCap(const char* cap) const { for (auto& c : caps_) if (strEq(c, cap)) return true; return false; }
uint8_t Core::clients() const { uint8_t n = 0; for (auto& c : clients_) if (c.used && c.authed) n++; return n; }
uint8_t Core::hubs() const { uint8_t n = 0; for (auto& c : clients_) if (c.used && c.authed && c.isHub) n++; return n; }

// ---- sending ------------------------------------------------------------------
void Core::send(uint8_t slot, const std::function<void(JsonWriter&)>& fill) {
  Client* c = client(slot);
  if (!c || !c->used || !c->tr) return;
  FrameSink sink(*c->tr, slot, c->enc);
  { JsonWriter jw(sink); fill(jw); }
  sink.end();
}

void Core::sendErr(uint8_t slot, int code, const char* msg, const char* ref) {
  send(slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "err"); jw.kv("code", (int32_t)code); jw.kv("msg", msg); if (ref) jw.kv("ref", ref); jw.endObj(); });
}

void Core::uiBroadcast(Ui& ui, const std::function<void(JsonWriter&)>& fill) {
  for (auto& c : clients_) if (c.used && c.authed && &uiFor(c) == &ui) send(c.slot, fill);
}

void Core::uiValueChanged(Ui&, uint16_t) {}

void Core::uiRebuilt(Ui& ui) {
  for (auto& c : clients_) if (c.used && c.authed && &uiFor(c) == &ui) { send(c.slot, [&](JsonWriter& jw) { ui.writeUi(jw); }); sendFullUpd(c); }
}

void Core::toast(const char* lvl, const char* msg) {
  for (auto& c : clients_) if (c.used && c.authed) send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "toast"); jw.kv("lvl", lvl); jw.kv("msg", msg); jw.endObj(); });
}

// ---- connections ----------------------------------------------------------------
int Core::onOpen(Transport* t) {
  for (auto& c : clients_) if (!c.used) {
    uint8_t slot = c.slot; c.reset(); c.slot = slot; c.used = true; c.tr = t; c.ui = t->ui(); c.connectedAt = nowMs();
    c.page = (int8_t)uiFor(c).firstPageIdx();
    return slot;
  }
  return -1;
}

void Core::onClose(uint8_t slot) {
  Client* c = client(slot);
  if (!c || !c->used) return;
  bool wasReady = c->ready;
  if (closeHook) closeHook(slot);
  ClientInfo info = infoOf(*c);
  c->reset(); c->slot = slot;
  if (wasReady && onDisconnect_) onDisconnect_(info);
}

// In an encrypted session both entry points carry records: binary frames on a WebSocket, whole messages on BLE,
// decoded `~` lines on a stream. A WebSocket text frame is ignored then.
void Core::onBinary(uint8_t slot, const uint8_t* data, size_t len) {
  Client* c = client(slot);
  if (!c || !c->used) return;
#ifndef ESPFACE_NO_ENC
  if (c->enc) return onRecord(*c, data, len);
#endif
  if (c->tr && c->tr->supportsBinary()) binaryIn(*c, data, len);
}

void Core::onMessage(uint8_t slot, const char* data, size_t len) {
  Client* c = client(slot);
  if (!c || !c->used) return;
#ifndef ESPFACE_NO_ENC
  if (c->enc) { if (!c->tr || !c->tr->supportsBinary()) onRecord(*c, (const uint8_t*)data, len); return; }
#endif
  dispatch(*c, data, len);
}

void Core::binaryIn(Client& c, const uint8_t* data, size_t len) {
  if (!c.authed) return;
  if (!binaryHook || !binaryHook(c.slot, data, len)) sendErr(c.slot, 10, "no binary session", "ota");
}

void Core::dispatch(Client& c, const char* data, size_t len) {
  uint8_t slot = c.slot;
  if (len > ESPFACE_MAX_MSG) return sendErr(slot, 2, "message too large");
  JsonDocument d;
  if (deserializeJson(d, data, len) || !d.is<JsonObject>()) return sendErr(slot, 1, "bad json");
  const char* t = d["t"];
  if (!t) return sendErr(slot, 1, "missing t");
  void* doc = &d;
  if (!strcmp(t, "hello")) return handleHello(c, doc);
  if (!strcmp(t, "auth")) return handleAuth(c, doc);
  if (!c.authed) return sendErr(slot, 3, "unauthorized", t);
  if (!strcmp(t, "time")) return handleTime(c, doc);
  if (!strcmp(t, "set")) return handleSet(c, doc);
  if (!strcmp(t, "ev")) return handleEv(c, doc);
  if (!strcmp(t, "dlg")) return handleDlg(c, doc);
  if (!strcmp(t, "page")) return handlePage(c, doc);
  if (!strcmp(t, "sys")) return handleSys(c, doc);
  // unknown types are ignored
}

#ifndef ESPFACE_NO_ENC
// PROTOCOL.md 8.3: replays and bad tags are dropped; a chunk that does not continue the open message discards it.
void Core::onRecord(Client& c, const uint8_t* rec, size_t len) {
  Enc& e = *c.enc;
  if (len < ENC_OVERHEAD || len > ENC_OVERHEAD + ENC_MAX_BIN) return;
  uint8_t* buf = (uint8_t*)malloc(len - 23);   // flags, payload, NUL
  if (!buf) return;
  uint64_t prev = e.rxLast; bool had = e.rxAny;
  if (!e.open(rec, len, buf)) { free(buf); return; }
  uint8_t flags = buf[0];
  char* p = (char*)buf + 1; size_t n = len - ENC_OVERHEAD;
  p[n] = 0;
  bool first = flags & ENC_FIRST, last = flags & ENC_LAST;
  if (first && last) {
    e.dropPart();
    if (flags & ENC_BIN) binaryIn(c, (const uint8_t*)p, n); else dispatch(c, p, n);
  } else if (flags & ENC_BIN) {
    e.dropPart();                                // a binary frame is always one record
  } else {
    if (first) { e.dropPart(); e.part = (char*)malloc(ESPFACE_MAX_MSG + 1); e.partOpen = e.part != nullptr; }
    else if (!e.partOpen || !had || e.rxLast != prev + 1) e.dropPart();
    if (e.partOpen && e.partLen + n > ESPFACE_MAX_MSG) { e.dropPart(); sendErr(c.slot, 2, "message too large"); }
    else if (e.partOpen) {
      memcpy(e.part + e.partLen, p, n); e.partLen += n;
      if (last) {
        e.part[e.partLen] = 0; e.partOpen = false;
        dispatch(c, e.part, e.partLen);
        if (c.enc) c.enc->dropPart();
      }
    }
  }
  free(buf);
}

// Key exchange asked for in hello (PROTOCOL.md 8.1). The kx answer is the last plaintext frame of the session.
// Returns false when the exchange was refused; the refusal has been sent.
bool Core::startKx(Client& c, void* doc) {
  const char* m = DOC["kx"]["m"] | "";
  const char* d = DOC["kx"]["d"] | "";
  bool nn = !strcmp(m, "nn"), psk = !strcmp(m, "psk");
  uint8_t msg1[48], msg2[48], ePriv[32];
  size_t n = strlen(d) / 2;
  EncKeys keys;
  bool ok = (nn || psk) && n == (psk ? 48u : 32u) && strlen(d) == 2 * n && fromHex(d, msg1, n);
  if (ok) {
    randomBytes(ePriv, 32);
    if (nn) ok = kxRespond(nullptr, msg1, n, ePriv, msg2, keys);
    else {
      ok = false;
      for (uint8_t i = 0; i < auth_.tokenCount() && !ok; i++) { uint8_t key[32]; pskOf(auth_.token(i).c_str(), key); ok = kxRespond(key, msg1, n, ePriv, msg2, keys); }
    }
  }
  char method[9]; strncpy(method, m, 8); method[8] = 0;
  if (!ok) {
    send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "kx"); jw.kv("m", method); jw.key("ms"); jw.beginArr(); jw.str("nn"); jw.str("psk"); jw.endArr(); jw.endObj(); });
    return false;
  }
  char hex[97]; toHex(msg2, 48, hex);
  send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "kx"); jw.kv("m", method); jw.kv("d", hex); jw.endObj(); });
  if (!c.used) return false;   // the transport reported the close while the answer went out
  c.enc = new Enc(keys, psk);
  return true;
}
#endif

// ---- handshake ----------------------------------------------------------------
void Core::sendHello(Client& c, bool ok, const char* nonce, uint32_t lock) {
  Ui& u = uiFor(c);
  bool pin = u.hasPinOverride() ? u.pinOverride()[0] != 0 : auth_.hasPin();
  send(c.slot, [&](JsonWriter& jw) {
    jw.beginObj(); jw.kv("t", "hello"); jw.kv("v", (int32_t)ESPFACE_PROTO_VERSION); jw.kv("name", name_); jw.kv("id", id_);
    if (proj_.length()) jw.kv("proj", proj_);
    if (icon_.length()) jw.kv("icon", icon_);
    jw.kv("fw", fw_); jw.kv("auth", pin ? "pin" : "none"); jw.kv("ok", ok);
    if (!ok && lock) jw.kv("lock", (uint32_t)lock);
    else if (!ok && nonce) jw.kv("nonce", nonce);
    jw.kv("up", (uint32_t)nowMs());
    jw.key("caps"); jw.beginArr(); for (auto& cap : caps_) jw.str(cap); jw.endArr();
    jw.endObj();
  });
}

// Slots are the client limit: a transport that finds no free slot answers err 9 itself and closes.
void Core::handleHello(Client& c, void* doc) {
#ifndef ESPFACE_NO_ENC
  if (!c.enc) {
    if (DOC["kx"].is<JsonObject>()) { if (!startKx(c, doc)) return; }
    else if (requireEnc_) return sendErr(c.slot, 11, "encryption required", "hello");
  }
#endif
  c.helloSeen = true;
  const char* kind = DOC["client"] | "app";
  c.isWeb = strcmp(kind, "web") == 0;
  c.isHub = strcmp(kind, "hub") == 0;
  Ui& u = uiFor(c);
  bool needPin = u.hasPinOverride() ? u.pinOverride()[0] != 0 : auth_.hasPin();
  const char* tok = DOC["tok"];
  if (!needPin || (c.enc && c.enc->keyed) || (tok && auth_.validToken(tok))) { sendHello(c, true, nullptr, 0); afterAuth(c); return; }
  uint32_t lock = auth_.lockLeft(nowMs());
  if (lock) { c.hasNonce = false; sendHello(c, false, nullptr, lock); return; }
  auth_.makeNonce(c.nonce); c.hasNonce = true;
  sendHello(c, false, c.nonce, 0);
}

void Core::handleAuth(Client& c, void* doc) {
  if (!c.helloSeen) return sendErr(c.slot, 3, "hello first", "auth");
  if (c.authed) return;
  Ui& u = uiFor(c);
  const char* pinOverride = u.hasPinOverride() ? u.pinOverride() : nullptr;
  if (pinOverride && !pinOverride[0]) return;  // open UI, cannot happen after hello ok
  const char* mac = DOC["mac"];
  uint8_t left = 0; uint32_t lock = 0;
  Str bound = id_;
  if (c.enc) bound += c.enc->h;   // the proof is tied to this key exchange
  bool ok = c.hasNonce && auth_.check(mac, c.nonce, bound.c_str(), pinOverride, nowMs(), left, lock);
  c.hasNonce = false;
  if (ok) {
    Str tok = auth_.issueToken();
    send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "auth"); jw.kv("ok", true); jw.kv("tok", tok); jw.endObj(); });
    afterAuth(c);
    return;
  }
  if (!lock) { auth_.makeNonce(c.nonce); c.hasNonce = true; }
  send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "auth"); jw.kv("ok", false); if (lock) jw.kv("lock", (uint32_t)lock); else jw.kv("left", (int32_t)left); jw.endObj(); });
}

void Core::afterAuth(Client& c) {
  c.authed = true;
  Ui& u = uiFor(c);
  send(c.slot, [&](JsonWriter& jw) { u.writeUi(jw); });
  if (!c.authed) return;   // the transport reported the close while the ui streamed out
  sendFullUpd(c);
  if (!c.authed) return;
  for (uint16_t i = 0; i < u.count() && c.authed; i++) if (u.at(i).ty == WType::Log) u.logHistory(i, [&](const Str& line) { if (!c.authed) return; FrameSink s(*c.tr, c.slot, c.enc); s.write(line.c_str(), line.length()); s.end(); });
  uint32_t now = nowMs();
  for (size_t i = 0; i < u.dialogs().size() && c.authed; i++) send(c.slot, [&](JsonWriter& jw) { u.writeDialog(jw, u.dialogs()[i], now); });
  if (!c.authed) return;
  c.ready = true;
  if (onConnect_) onConnect_(infoOf(c));
}

void Core::sendFullUpd(Client& c) {
  Ui& u = uiFor(c);
  send(c.slot, [&](JsonWriter& jw) { u.writeUpd(jw, (uint8_t)(1 << c.slot), c.page, true); });
  c.lastFlush = nowMs();
}

void Core::flush(Client& c) {
  Ui& u = uiFor(c);
  if (!u.anyDirty((uint8_t)(1 << c.slot), c.page)) return;
  send(c.slot, [&](JsonWriter& jw) { u.writeUpd(jw, (uint8_t)(1 << c.slot), c.page, false); });
  c.lastFlush = nowMs();
}

// ---- messages -------------------------------------------------------------------
void Core::handleTime(Client& c, void* doc) {
  if (!DOC["unix"].is<long>()) return sendErr(c.slot, 7, "bad time", "time");
  setTime((uint32_t)DOC["unix"].as<long>(), false);
  if (DOC["tz"].is<int>()) tz_ = (int16_t)DOC["tz"].as<int>();
}

void Core::handleSet(Client& c, void* doc) {
  Ui& u = uiFor(c);
  int idx = u.find(DOC["id"] | (const char*)nullptr);
  if (idx < 0) return sendErr(c.slot, 6, "unknown widget", "set");
  int err = 0;
  if (!u.applySet((uint16_t)idx, toValue(DOC["v"]), (uint8_t)(1 << c.slot), err)) sendErr(c.slot, err, "bad value", "set");
}

void Core::handleEv(Client& c, void* doc) {
  Ui& u = uiFor(c);
  int idx = u.find(DOC["id"] | (const char*)nullptr);
  if (idx < 0) return sendErr(c.slot, 6, "unknown widget", "ev");
  int v = 1;
  JsonVariantConst jv = DOC["v"];
  if (jv.is<int>()) v = jv.as<int>();
  else if (jv.is<const char*>()) { const char* s = jv.as<const char*>(); v = s[0] ? s[0] : 0; }
  if (!u.applyEvent((uint16_t)idx, v)) sendErr(c.slot, 7, "not an event widget", "ev");
}

void Core::handleDlg(Client& c, void* doc) {
  Ui& u = uiFor(c);
  const char* id = DOC["id"];
  if (!id || !u.answerDialog(id, DOC["ok"] | false, DOC["v"] | "")) sendErr(c.slot, 6, "unknown dialog", "dlg");
}

// {"id":"x"} filters upd to one page; {"all":true} without id sends every page (page -1).
void Core::handlePage(Client& c, void* doc) {
  Ui& u = uiFor(c);
  bool all = DOC["id"].isNull() && DOC["all"].is<bool>() && DOC["all"].as<bool>();
  int p = all ? -1 : u.pageIndexOf(DOC["id"] | (const char*)nullptr);
  if (!all && p < 0) return sendErr(c.slot, 6, "unknown page", "page");
  c.page = (int8_t)p;
  sendFullUpd(c);
}

void Core::handleSys(Client& c, void* doc) {
  const char* cmd = DOC["cmd"];
  if (!cmd) return sendErr(c.slot, 7, "missing cmd", "sys");
  auto reply = [&](const std::function<void(JsonWriter&)>& extra) {
    send(c.slot, [&](JsonWriter& jw) { jw.beginObj(); jw.kv("t", "sys"); jw.kv("cmd", cmd); extra(jw); jw.endObj(); });
  };
  if (!strcmp(cmd, "info")) {
    return reply([&](JsonWriter& jw) {
      jw.kv("fw", fw_); jw.kv("up", (uint32_t)nowMs());
      if (repo_.length()) jw.kv("repo", repo_);
      if (about_.length()) jw.kv("about", about_);
      jw.kv("time", (uint32_t)time()); jw.kv("clients", (int32_t)clients());
      if (infoFill) infoFill(jw); else { jw.kv("chip", "native"); jw.kv("heap", (uint32_t)0); }
    });
  }
  // reboot, pin.set and revoke honour their capabilities so a sketch can switch them off with removeCap().
  if (!strcmp(cmd, "reboot")) {
    if (!hasCap("reboot")) return sendErr(c.slot, 8, "capability not available", cmd);
    reply([&](JsonWriter& jw) { jw.kv("ok", true); }); requestReboot(RebootReason::Client); return;
  }
  if (!strcmp(cmd, "pin.set")) {
    if (!hasCap("pin")) return sendErr(c.slot, 8, "capability not available", cmd);
    const char* pin = DOC["pin"];
    if (!pin) return sendErr(c.slot, 7, "pin required", "pin.set");
    bool ok = auth_.setPinRuntime(pin);
    reply([&](JsonWriter& jw) { jw.kv("ok", ok); });
    return;
  }
  if (!strcmp(cmd, "revoke")) {
    if (!hasCap("pin")) return sendErr(c.slot, 8, "capability not available", cmd);
    auth_.revoke();
    reply([&](JsonWriter& jw) { jw.kv("ok", true); });
    for (auto& o : clients_) if (o.used && o.slot != c.slot && o.tr) o.tr->close(o.slot);
    return;
  }
  const char* cap = nullptr;
  if (!strncmp(cmd, "wifi.", 5)) cap = "wifi";
  else if (!strcmp(cmd, "ota.url")) cap = "otaurl";
  else if (!strncmp(cmd, "ota.", 4)) cap = "ota";
  if (cap && !hasCap(cap)) return sendErr(c.slot, 8, "capability not available", cmd);
  if (!strcmp(cmd, "ota.begin") && c.tr && !c.tr->supportsBinary()) return sendErr(c.slot, 8, "no binary frames on this transport", cmd);
  if (sysHook && sysHook(c.slot, cmd, doc)) return;
  sendErr(c.slot, cap ? 8 : 7, cap ? "capability not available" : "unknown cmd", cmd);
}

// ---- time / reboot / loop -----------------------------------------------------------
uint32_t Core::time() const { return timeValid_ ? unixAtSync_ + (nowMs() - msAtSync_) / 1000 : 0; }

void Core::setTime(uint32_t unix, bool authoritative) {
  if (timeAuthoritative_ && !authoritative) return;
  unixAtSync_ = unix; msAtSync_ = nowMs(); timeValid_ = true; timeAuthoritative_ = authoritative;
  clockAt_ = 0;
}

void Core::requestReboot(RebootReason r, uint32_t delayMs) {
  if (rebootPending_) return;
  rebootPending_ = true; rebootReason_ = r; rebootAt_ = nowMs() + delayMs;
}

void Core::loop() {
  for (auto t : trs_) t->loop();
  uint32_t now = nowMs();   // after the transports: a session they just opened must not be stamped later than this
  for (auto u : uis_) u->loop(now);
  if (timeValid_ && (!clockAt_ || (uint32_t)(now - clockAt_) >= 60000u)) { clockAt_ = now ? now : 1; for (auto u : uis_) u->tickClocks(time()); }
  for (auto& c : clients_) {
    if (!c.used) continue;
    if (c.authed) { if ((uint32_t)(now - c.lastFlush) >= ESPFACE_FLUSH_MS) flush(c); continue; }
    if ((int32_t)(now - c.connectedAt) >= (int32_t)ESPFACE_AUTH_TIMEOUT_MS) {   // never authenticated: free the slot
      c.connectedAt = now;
      sendErr(c.slot, 3, "auth timeout", "hello");
      if (c.tr) c.tr->close(c.slot);
    }
  }
  if (rebootPending_ && (int32_t)(now - rebootAt_) >= 0) {
    rebootPending_ = false;
    if (onReboot_) onReboot_(rebootReason_);
    flushPersist();
    if (rebootFn) rebootFn();
  }
}

}  // namespace espface
