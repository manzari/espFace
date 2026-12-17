#ifdef ARDUINO
#include "WsTransport.h"
#include "../core/Core.h"
#include <Arduino.h>
#if __has_include(<Network.h>)
#include <Network.h>   // Arduino core 3.x
#else
bool tcpipInit();      // core 2.x: defined in WiFiGeneric.cpp without a header
#endif
#include <unistd.h>
#include "../web/embed.h"

namespace espface {

void WsTransport::begin() {
  for (int i = 0; i < ESPFACE_MAX_CLIENTS; i++) { fds_[i] = -1; lastRx_[i] = lastPing_[i] = 0; }
  q_ = xQueueCreate(16, sizeof(Event));
  mx_ = xSemaphoreCreateMutex();
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = port_;
  cfg.ctrl_port = 32768 + port_;
  cfg.max_open_sockets = ESPFACE_MAX_CLIENTS + 3;
  cfg.lru_purge_enable = true;
  cfg.recv_wait_timeout = ESPFACE_WS_SOCKET_TIMEOUT_S;
  cfg.send_wait_timeout = ESPFACE_WS_SOCKET_TIMEOUT_S;
  cfg.close_fn = closeFn;
  cfg.global_user_ctx = this;
  cfg.global_user_ctx_free_fn = [](void*) {};
  cfg.uri_match_fn = httpd_uri_match_wildcard;
  cfg.stack_size = 6144;
  // lwIP must be up before httpd opens its socket; begin() runs before WiFi.mode()
#if __has_include(<Network.h>)
  Network.begin();
#else
  tcpipInit();
#endif
  if (httpd_start(&hd_, &cfg) != ESP_OK) {
    logf("port %u busy, trying 8080", port_);
    port_ = 8080; cfg.server_port = 8080; cfg.ctrl_port = 32768 + 8080;
    if (httpd_start(&hd_, &cfg) != ESP_OK) { hd_ = nullptr; logf("http server failed"); return; }
  }
  httpd_uri_t ws = {}; ws.uri = "/ws"; ws.method = HTTP_GET; ws.handler = wsHandler; ws.user_ctx = this; ws.is_websocket = true; ws.handle_ws_control_frames = true;
  httpd_register_uri_handler(hd_, &ws);
  httpd_uri_t js = {}; js.uri = "/r/1/app.js"; js.method = HTTP_GET; js.handler = embedHandler; js.user_ctx = (void*)1;
  httpd_register_uri_handler(hd_, &js);
  httpd_uri_t css = {}; css.uri = "/r/1/app.css"; css.method = HTTP_GET; css.handler = embedHandler; css.user_ctx = (void*)2;
  httpd_register_uri_handler(hd_, &css);
  httpd_uri_t page = {}; page.uri = "/*"; page.method = HTTP_GET; page.handler = pageHandler; page.user_ctx = this;
  httpd_register_uri_handler(hd_, &page);
  logf("ws://<ip>:%u/ws ready", port_);
}

void WsTransport::post(EvType t, int fd, uint8_t* data, size_t len) {
  Event e{t, fd, data, len};
  if (xQueueSend(q_, &e, pdMS_TO_TICKS(50)) != pdTRUE && data) free(data);
}

bool httpOriginOk(httpd_req_t* req, const Core& core) {
  char origin[128], host[128] = "";
  esp_err_t e = httpd_req_get_hdr_value_str(req, "Origin", origin, sizeof origin);
  if (e == ESP_ERR_NOT_FOUND) return true;
  httpd_req_get_hdr_value_str(req, "Host", host, sizeof host);
  if (e == ESP_OK && core.originAllowed(origin, host)) return true;
  logf("refused web origin %s, see allowOrigin()", e == ESP_OK ? origin : "(too long)");
  return false;
}

int WsTransport::slotOf(int fd) const { for (int i = 0; i < ESPFACE_MAX_CLIENTS; i++) if (fds_[i] == fd) return i; return -1; }

esp_err_t WsTransport::wsHandler(httpd_req_t* req) {
  WsTransport* self = (WsTransport*)req->user_ctx;
  int fd = httpd_req_to_sockfd(req);
  if (req->method == HTTP_GET) {   // the upgrade is answered already; an error here closes the socket
    if (!httpOriginOk(req, *self->core_)) return ESP_FAIL;
    self->post(Open, fd); return ESP_OK;
  }
  httpd_ws_frame_t f = {};
  if (httpd_ws_recv_frame(req, &f, 0) != ESP_OK) return ESP_FAIL;
  if (f.type == HTTPD_WS_TYPE_PING || f.type == HTTPD_WS_TYPE_PONG || f.type == HTTPD_WS_TYPE_CLOSE) {
    uint8_t ctl[125]; f.payload = ctl; f.len = f.len > sizeof ctl ? sizeof ctl : f.len;
    if (f.len && httpd_ws_recv_frame(req, &f, f.len) != ESP_OK) return ESP_FAIL;
    if (f.type == HTTPD_WS_TYPE_PING) { f.type = HTTPD_WS_TYPE_PONG; return httpd_ws_send_frame(req, &f); }
    if (f.type == HTTPD_WS_TYPE_PONG) { self->post(Pong, fd); return ESP_OK; }
    f.len = 0; f.payload = nullptr; httpd_ws_send_frame(req, &f);   // CLOSE: answer, then drop the socket
    httpd_sess_trigger_close(self->hd_, fd);
    return ESP_OK;
  }
  if (f.type != HTTPD_WS_TYPE_TEXT && f.type != HTTPD_WS_TYPE_BINARY) return ESP_OK;
  size_t cap = f.type == HTTPD_WS_TYPE_TEXT ? ESPFACE_MAX_MSG : ENC_MAX_BIN + ENC_OVERHEAD;   // OTA data, or one record
  if (f.len > cap) { logf("frame too large (%u)", (unsigned)f.len); return ESP_OK; }
  uint8_t* buf = (uint8_t*)malloc(f.len + 1);
  if (!buf) return ESP_ERR_NO_MEM;
  f.payload = buf;
  if (httpd_ws_recv_frame(req, &f, f.len) != ESP_OK) { free(buf); return ESP_FAIL; }
  buf[f.len] = 0;
  self->post(f.type == HTTPD_WS_TYPE_TEXT ? Text : Binary, fd, buf, f.len);
  return ESP_OK;
}

void WsTransport::closeFn(httpd_handle_t hd, int fd) {
  WsTransport* self = (WsTransport*)httpd_get_global_user_ctx(hd);
  if (self) self->post(Close, fd);
  ::close(fd);
}

esp_err_t WsTransport::pageHandler(httpd_req_t* req) {
  WsTransport* self = (WsTransport*)req->user_ctx;
  httpd_resp_set_type(req, "text/html; charset=utf-8");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  if (self->htmlGz_) httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
  if (!self->html_) return httpd_resp_sendstr(req, "espFace device");
  return httpd_resp_send(req, self->html_, self->htmlLen_);
}

// Renderer from flash as generated by tools/embed-web.py; flash constants are memory-mapped on the ESP32.
// Cache-Control no-cache + ETag: the browser revalidates, so a reflashed device never runs a stale cached app.js.
esp_err_t WsTransport::embedHandler(httpd_req_t* req) {
  bool js = req->user_ctx == (void*)1;
  char tag[sizeof ESPFACE_WEB_ETAG + 2];
  if (httpd_req_get_hdr_value_str(req, "If-None-Match", tag, sizeof tag) == ESP_OK && !strcmp(tag, ESPFACE_WEB_ETAG)) {
    httpd_resp_set_status(req, "304 Not Modified");
    return httpd_resp_send(req, nullptr, 0);
  }
  httpd_resp_set_type(req, js ? "application/javascript; charset=utf-8" : "text/css; charset=utf-8");
  httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
  httpd_resp_set_hdr(req, "Cache-Control", "no-cache");
  httpd_resp_set_hdr(req, "ETag", ESPFACE_WEB_ETAG);
  return httpd_resp_send(req, (const char*)(js ? ESPFACE_WEB_JS_GZ : ESPFACE_WEB_CSS_GZ), js ? ESPFACE_WEB_JS_GZ_LEN : ESPFACE_WEB_CSS_GZ_LEN);
}

void WsTransport::loop() {
  if (!q_) return;
  Event e;
  uint32_t now = millis();
  while (xQueueReceive(q_, &e, 0) == pdTRUE) {
    switch (e.type) {
      case Open: {
        int slot = core_->onOpen(this);
        if (slot < 0) {   // a fifth client: err 9, then close (PROTOCOL 3)
          static const char kFull[] = "{\"t\":\"err\",\"code\":9,\"msg\":\"too many clients\",\"ref\":\"hello\"}";
          sendRaw(e.fd, HTTPD_WS_TYPE_TEXT, kFull, sizeof kFull - 1);
          httpd_sess_trigger_close(hd_, e.fd);
          break;
        }
        fds_[slot] = e.fd; lastRx_[slot] = lastPing_[slot] = now;
        break;
      }
      case Close: {
        int slot = slotOf(e.fd);
        if (slot >= 0) { fds_[slot] = -1; core_->onClose((uint8_t)slot); }
        break;
      }
      case Pong: { int slot = slotOf(e.fd); if (slot >= 0) lastRx_[slot] = now; break; }
      case Text: case Binary: {
        int slot = slotOf(e.fd);
        if (slot >= 0) {
          lastRx_[slot] = now;
          if (e.type == Text) core_->onMessage((uint8_t)slot, (const char*)e.data, e.len);
          else core_->onBinary((uint8_t)slot, e.data, e.len);
        }
        free(e.data);
        break;
      }
    }
  }
  for (int i = 0; i < ESPFACE_MAX_CLIENTS; i++) {
    if (fds_[i] < 0) continue;
    if ((uint32_t)(now - lastRx_[i]) >= ESPFACE_WS_IDLE_MS) { logf("ws slot %d idle, closing", i); lastRx_[i] = now; httpd_sess_trigger_close(hd_, fds_[i]); }
    else if ((uint32_t)(now - lastPing_[i]) >= ESPFACE_WS_PING_MS) { lastPing_[i] = now; sendRaw(fds_[i], HTTPD_WS_TYPE_PING, nullptr, 0); }
  }
}

bool WsTransport::sendRaw(int fd, httpd_ws_type_t type, const char* data, size_t len) {
  if (!hd_ || fd < 0) return false;
  httpd_ws_frame_t f = {};
  f.type = type; f.final = true; f.payload = (uint8_t*)data; f.len = len;
  xSemaphoreTake(mx_, portMAX_DELAY);
  esp_err_t r = httpd_ws_send_frame_async(hd_, fd, &f);
  xSemaphoreGive(mx_);
  return r == ESP_OK;
}

bool WsTransport::sendWs(uint8_t slot, httpd_ws_frame_t& f) {
  if (!hd_ || slot >= ESPFACE_MAX_CLIENTS || fds_[slot] < 0) return false;
  xSemaphoreTake(mx_, portMAX_DELAY);
  esp_err_t r = httpd_ws_send_frame_async(hd_, fds_[slot], &f);
  xSemaphoreGive(mx_);
  if (r != ESP_OK) { logf("ws slot %u send failed, closing", slot); httpd_sess_trigger_close(hd_, fds_[slot]); }
  return r == ESP_OK;
}

bool WsTransport::sendFrame(uint8_t slot, const char* data, size_t len, bool first, bool last) {
  httpd_ws_frame_t f = {};
  f.type = first ? HTTPD_WS_TYPE_TEXT : HTTPD_WS_TYPE_CONTINUE;
  f.final = last;
  f.fragmented = !(first && last);
  f.payload = (uint8_t*)data;
  f.len = len;
  return sendWs(slot, f);
}

// One sealed record per binary frame (PROTOCOL.md 8.3).
bool WsTransport::sendRecord(uint8_t slot, const uint8_t* rec, size_t len) {
  httpd_ws_frame_t f = {};
  f.type = HTTPD_WS_TYPE_BINARY; f.final = true; f.payload = (uint8_t*)rec; f.len = len;
  return sendWs(slot, f);
}

void WsTransport::close(uint8_t slot) {
  if (hd_ && slot < ESPFACE_MAX_CLIENTS && fds_[slot] >= 0) httpd_sess_trigger_close(hd_, fds_[slot]);
}

}  // namespace espface
#endif
