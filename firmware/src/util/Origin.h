#pragma once

namespace espface {

// Whether a browser page of `origin` may use the http server. No origin: not a browser, allowed. Else the page must
// come from this server (origin host equals `host`, the Host header), from localhost, or be in `allowed`
// (origins separated by '\n'; "*" allows all).
bool originAllowed(const char* origin, const char* host, const char* allowed);

}  // namespace espface
