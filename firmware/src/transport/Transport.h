#pragma once
#include "../core/Platform.h"
#include "../proto/Writer.h"
#include "../proto/Enc.h"

namespace espface {

class Core;
class Ui;

// A transport delivers whole messages to the core and sends message frames to a client slot.
class Transport {
 public:
  virtual ~Transport() {}
  virtual const char* name() const = 0;
  virtual void begin() {}
  virtual void loop() {}
  // Send part of one message. first/last mark message boundaries; a transport without fragmentation buffers until last.
  virtual bool sendFrame(uint8_t slot, const char* data, size_t len, bool first, bool last) = 0;
  // Send one sealed record (PROTOCOL.md 8.3). The default suits a transport whose messages are raw bytes.
  virtual bool sendRecord(uint8_t slot, const uint8_t* rec, size_t len) { return sendFrame(slot, (const char*)rec, len, true, true); }
  virtual void close(uint8_t slot) {}
  virtual bool supportsBinary() const { return false; }

  void attach(Core* core) { core_ = core; }
  void use(Ui& ui) { ui_ = &ui; }
  Ui* ui() const { return ui_; }

 protected:
  Core* core_ = nullptr;
  Ui* ui_ = nullptr;
};

// Sink that chunks one message into transport frames, or into sealed records when the session is encrypted.
class FrameSink : public Sink {
 public:
  FrameSink(Transport& t, uint8_t slot, Enc* enc = nullptr) : t_(t), slot_(slot), enc_(enc) {}
  // Stops after the first failed frame (client gone): the rest of the message is dropped, not sent.
  void write(const char* data, size_t len) override {
    while (len && ok_) {
      size_t take = ESPFACE_FRAME_SIZE - n_; if (take > len) take = len;
      memcpy(buf_ + ENC_HEAD + n_, data, take); n_ += take; data += take; len -= take;
      if (n_ == ESPFACE_FRAME_SIZE) flush(false);
    }
  }
  void end() override { if (ok_) flush(true); n_ = 0; first_ = true; }
  bool ok() const { return ok_; }
 private:
  void flush(bool last) {
#ifndef ESPFACE_NO_ENC
    if (enc_) ok_ = t_.sendRecord(slot_, (const uint8_t*)buf_, enc_->seal((uint8_t*)buf_, (uint8_t)((first_ ? ENC_FIRST : 0) | (last ? ENC_LAST : 0)), n_));
    else
#endif
    ok_ = t_.sendFrame(slot_, buf_ + ENC_HEAD, n_, first_, last);
    first_ = false; n_ = 0;
  }
  Transport& t_;
  uint8_t slot_;
  Enc* enc_;
  char buf_[ESPFACE_FRAME_SIZE + ENC_OVERHEAD];   // payload at ENC_HEAD, so a record is sealed in place
  size_t n_ = 0;
  bool first_ = true, ok_ = true;
};

}  // namespace espface
