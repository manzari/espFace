#include "Origin.h"
#include <string.h>
#include <strings.h>

namespace espface {

static size_t noDefaultPort(const char* s, size_t n, bool https) {
  const char* p = https ? ":443" : ":80";
  size_t m = strlen(p);
  return n > m && !memcmp(s + n - m, p, m) ? n - m : n;
}

static bool isLocal(const char* h, size_t n) {
  size_t l = n;
  if (n && h[0] == '[') { const char* e = (const char*)memchr(h, ']', n); if (e) l = (size_t)(e - h) + 1; }
  else { const char* c = (const char*)memchr(h, ':', n); if (c) l = (size_t)(c - h); }
  static const char* const names[] = {"localhost", "127.0.0.1", "[::1]"};
  for (const char* x : names) if (strlen(x) == l && !strncasecmp(h, x, l)) return true;
  return false;
}

bool originAllowed(const char* origin, const char* host, const char* allowed) {
  if (!origin || !origin[0]) return true;
  size_t on = strlen(origin);
  for (const char* p = allowed; p && *p;) {
    const char* e = strchr(p, '\n');
    size_t n = e ? (size_t)(e - p) : strlen(p);
    if ((n == 1 && *p == '*') || (n == on && !strncasecmp(p, origin, n))) return true;
    p = e ? e + 1 : p + n;
  }
  bool https = !strncasecmp(origin, "https://", 8);
  if (!https && strncasecmp(origin, "http://", 7)) return false;
  const char* oh = origin + (https ? 8 : 7);
  size_t ohn = strlen(oh);
  if (!ohn) return false;
  if (isLocal(oh, ohn)) return true;
  if (!host || !host[0]) return false;
  ohn = noDefaultPort(oh, ohn, https);
  size_t hn = noDefaultPort(host, strlen(host), https);
  return ohn == hn && !strncasecmp(oh, host, hn);
}

}  // namespace espface
