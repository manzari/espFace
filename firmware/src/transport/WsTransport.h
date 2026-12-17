#pragma once
#include "Transport.h"
#ifdef ARDUINO
#include <esp_http_server.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>

namespace espface {

class Core;
// False for a request from a web page of an origin the device does not accept (util/Origin.h).
bool httpOriginOk(httpd_req_t* req, const Core& core);

// WebSocket transport on ESP-IDF esp_http_server. Also serves the bootstrap page, captive-portal probes and the
// gzipped renderer from flash at /r/1/app.js and /r/1/app.css (web/embed.h, ETag revalidated).
// Half-dead sockets: a ping every ESPFACE_WS_PING_MS, a client silent for ESPFACE_WS_IDLE_MS is closed.
class WsTransport : public Transport {
 public:
  const char* name() const override { return "ws"; }
  void setPort(uint16_t p) { port_ = p; }
  uint16_t port() const { return port_; }
  void begin() override;
  void loop() override;
  bool sendFrame(uint8_t slot, const char* data, size_t len, bool first, bool last) override;
  bool sendRecord(uint8_t slot, const uint8_t* rec, size_t len) override;
  void close(uint8_t slot) override;
  bool supportsBinary() const override { return true; }
  void setBootstrap(const char* html, size_t len, bool gzip) { html_ = html; htmlLen_ = len; htmlGz_ = gzip; }
  httpd_handle_t handle() const { return hd_; }
  bool running() const { return hd_ != nullptr; }

 private:
  enum EvType : uint8_t { Open, Close, Text, Binary, Pong };
  struct Event { EvType type; int fd; uint8_t* data; size_t len; };
  static esp_err_t wsHandler(httpd_req_t* req);
  static esp_err_t pageHandler(httpd_req_t* req);
  static esp_err_t embedHandler(httpd_req_t* req);
  static void closeFn(httpd_handle_t hd, int fd);
  void post(EvType t, int fd, uint8_t* data = nullptr, size_t len = 0);
  int slotOf(int fd) const;

  httpd_handle_t hd_ = nullptr;
  QueueHandle_t q_ = nullptr;
  SemaphoreHandle_t mx_ = nullptr;
  bool sendRaw(int fd, httpd_ws_type_t type, const char* data, size_t len);
  bool sendWs(uint8_t slot, httpd_ws_frame_t& f);
  int fds_[ESPFACE_MAX_CLIENTS];
  uint32_t lastRx_[ESPFACE_MAX_CLIENTS], lastPing_[ESPFACE_MAX_CLIENTS];
  uint16_t port_ = 80;
  const char* html_ = nullptr; size_t htmlLen_ = 0; bool htmlGz_ = false;
};

}  // namespace espface
#endif
