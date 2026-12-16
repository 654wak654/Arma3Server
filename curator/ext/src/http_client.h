#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace mco_curator {

// Curator sidecar POST limits
constexpr size_t kMaxSidecarResponseBytes = 512 * 1024;
constexpr int kSidecarConnectTimeoutSec = 2;
constexpr int kSidecarTotalTimeoutSec = 4;

// Remote SQF script fetcher (mts2.mcore.xyz) limits
constexpr size_t kMaxFetchResponseBytes = 2 * 1024 * 1024;
constexpr int kFetchMaxRedirects = 5;
constexpr int kFetchConnectTimeoutSec = 5;
constexpr int kFetchTotalTimeoutSec = 15;

struct EndpointConfig {
    std::string host = "127.0.0.1";
    uint16_t port = 18771;
    std::string token;
};

struct ParsedUrl {
    bool valid = false;
    bool isHttps = false;
    std::string scheme;
    std::string host;
    uint16_t port = 0;
    std::string pathAndQuery;
    std::string error;
};

struct HttpResponse {
    bool ok = false;
    long statusCode = 0;
    std::string body;
    std::string error;
};

inline bool isRedirectStatus(long code) {
    return code == 301 || code == 302 || code == 303 || code == 307 || code == 308;
}

std::string trimAscii(const std::string &s);
ParsedUrl parseAllowedUrl(const std::string &url);
std::string resolveRedirectUrl(const ParsedUrl &base, const std::string &location);

HttpResponse httpPostJson(
    const EndpointConfig &cfg,
    const std::string &path,
    const std::string &jsonBody,
    uint64_t seq = 0,
    uint64_t ackCmdSeq = 0
);

HttpResponse httpFetchGet(const std::string &initialUrl);

}  // namespace mco_curator
