#include "http_client.h"

#include <cctype>
#include <dlfcn.h>
#include <mutex>
#include <string>

// Hosts with glibc >= 2.38 (e.g. Debian 13) ship libstdc++.a(eh_alloc.o) referencing
// __isoc23_strtoul@GLIBC_2.38. Redirect it to strtoul@GLIBC_2.2.5 so local builds stay
// ABI-compatible with Debian Bookworm's glibc 2.36 (Arma3Server container).
extern "C" unsigned long mco_glibc_strtoul(const char *nptr, char **endptr, int base) asm("strtoul");
extern "C" unsigned long __wrap___isoc23_strtoul(const char *nptr, char **endptr, int base) {
    return mco_glibc_strtoul(nptr, endptr, base);
}

namespace mco_curator {

namespace {

using CURL = void;
struct curl_slist;
using CURLcode = int;
using CURLoption = int;
using CURLINFO = int;

constexpr long kCurlGlobalDefault = 3;
constexpr CURLcode kCurleOk = 0;

constexpr CURLoption kOptWriteData = 10001;
constexpr CURLoption kOptUrl = 10002;
constexpr CURLoption kOptPostFields = 10015;
constexpr CURLoption kOptUserAgent = 10018;
constexpr CURLoption kOptHttpHeader = 10023;
constexpr CURLoption kOptHeaderData = 10029;
constexpr CURLoption kOptTimeout = 13;
constexpr CURLoption kOptPost = 47;
constexpr CURLoption kOptFollowLocation = 52;
constexpr CURLoption kOptPostFieldSize = 60;
constexpr CURLoption kOptSslVerifyPeer = 64;
constexpr CURLoption kOptConnectTimeout = 78;
constexpr CURLoption kOptSslVerifyHost = 81;
constexpr CURLoption kOptNoSignal = 99;
constexpr CURLoption kOptWriteFunction = 20011;
constexpr CURLoption kOptHeaderFunction = 20079;

constexpr CURLINFO kInfoResponseCode = 0x200002;

struct CurlApi {
    void *handle = nullptr;
    CURLcode (*global_init)(long) = nullptr;
    CURL *(*easy_init)() = nullptr;
    CURLcode (*easy_setopt)(CURL *, CURLoption, ...) = nullptr;
    CURLcode (*easy_perform)(CURL *) = nullptr;
    CURLcode (*easy_getinfo)(CURL *, CURLINFO, ...) = nullptr;
    void (*easy_reset)(CURL *) = nullptr;
    void (*easy_cleanup)(CURL *) = nullptr;
    const char *(*easy_strerror)(CURLcode) = nullptr;
    curl_slist *(*slist_append)(curl_slist *, const char *) = nullptr;
    void (*slist_free_all)(curl_slist *) = nullptr;
    bool loaded = false;
    std::string loadError;
};

CurlApi g_curl;
std::once_flag g_curlOnce;

template <typename Fn>
bool loadSym(void *handle, const char *name, Fn &out) {
    out = reinterpret_cast<Fn>(dlsym(handle, name));
    return out != nullptr;
}

const CurlApi &getCurlApi() {
    std::call_once(g_curlOnce, []() {
        const char *candidates[] = {"libcurl.so.4", "libcurl-gnutls.so.4", "libcurl.so"};
        for (const char *libName : candidates) {
            void *h = dlopen(libName, RTLD_LAZY | RTLD_LOCAL);
            if (h) {
                g_curl.handle = h;
                break;
            }
        }
        if (!g_curl.handle) {
            const char *err = dlerror();
            g_curl.loadError = std::string("Failed to load libcurl.so.4: ") + (err ? err : "unknown error");
            return;
        }
        bool ok =
            loadSym(g_curl.handle, "curl_global_init", g_curl.global_init) &&
            loadSym(g_curl.handle, "curl_easy_init", g_curl.easy_init) &&
            loadSym(g_curl.handle, "curl_easy_setopt", g_curl.easy_setopt) &&
            loadSym(g_curl.handle, "curl_easy_perform", g_curl.easy_perform) &&
            loadSym(g_curl.handle, "curl_easy_getinfo", g_curl.easy_getinfo) &&
            loadSym(g_curl.handle, "curl_easy_reset", g_curl.easy_reset) &&
            loadSym(g_curl.handle, "curl_easy_cleanup", g_curl.easy_cleanup) &&
            loadSym(g_curl.handle, "curl_easy_strerror", g_curl.easy_strerror) &&
            loadSym(g_curl.handle, "curl_slist_append", g_curl.slist_append) &&
            loadSym(g_curl.handle, "curl_slist_free_all", g_curl.slist_free_all);
        if (!ok) {
            g_curl.loadError = "Loaded libcurl but required symbols were missing";
            return;
        }
        g_curl.global_init(kCurlGlobalDefault);
        g_curl.loaded = true;
    });
    return g_curl;
}

struct WriteCtx {
    std::string *body = nullptr;
    size_t maxBytes = kMaxSidecarResponseBytes;
    bool tooLarge = false;
};

struct HeaderCtx {
    std::string location;
};

size_t writeCallback(char *ptr, size_t size, size_t nmemb, void *userdata) {
    auto *ctx = static_cast<WriteCtx *>(userdata);
    if (!ctx || !ctx->body) {
        return 0;
    }
    if (size != 0 && nmemb > ctx->maxBytes / size) {
        ctx->tooLarge = true;
        return 0;
    }
    size_t total = size * nmemb;
    if (ctx->body->size() + total > ctx->maxBytes) {
        ctx->tooLarge = true;
        return 0;
    }
    ctx->body->append(ptr, total);
    return total;
}

size_t headerCallback(char *ptr, size_t size, size_t nmemb, void *userdata) {
    size_t total = size * nmemb;
    auto *ctx = static_cast<HeaderCtx *>(userdata);
    if (!ctx || total < 9) {
        return total;
    }
    std::string line(ptr, total);
    size_t colon = line.find(':');
    if (colon == 8) {
        std::string key = line.substr(0, 8);
        for (char &c : key) {
            c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        }
        if (key == "location") {
            ctx->location = trimAscii(line.substr(9));
        }
    }
    return total;
}

// Persistent CURL handle reused on workerLoop for HTTP/1.1 keep-alive to loopback sidecar
std::mutex g_sidecarCurlMu;
CURL *g_sidecarCurl = nullptr;

}  // namespace

HttpResponse httpPostJson(
    const EndpointConfig &cfg,
    const std::string &path,
    const std::string &jsonBody,
    uint64_t seq,
    uint64_t ackCmdSeq
) {
    HttpResponse res;
    const CurlApi &api = getCurlApi();
    if (!api.loaded) {
        res.error = api.loadError;
        return res;
    }

    std::lock_guard<std::mutex> lk(g_sidecarCurlMu);
    if (!g_sidecarCurl) {
        g_sidecarCurl = api.easy_init();
        if (!g_sidecarCurl) {
            res.error = "curl_easy_init failed";
            return res;
        }
    } else {
        api.easy_reset(g_sidecarCurl);
    }
    CURL *curl = g_sidecarCurl;

    std::string url = "http://" + cfg.host + ":" + std::to_string(cfg.port) + path;
    std::string body;
    WriteCtx wctx{&body, kMaxSidecarResponseBytes, false};

    curl_slist *headers = nullptr;
    headers = api.slist_append(headers, "Content-Type: application/json");
    headers = api.slist_append(headers, "Expect:");
    if (!cfg.token.empty()) {
        std::string tokHdr = "X-Curator-Token: " + cfg.token;
        headers = api.slist_append(headers, tokHdr.c_str());
    }
    if (seq > 0) {
        std::string seqHdr = "X-Curator-Seq: " + std::to_string(seq);
        headers = api.slist_append(headers, seqHdr.c_str());
    }
    std::string ackHdr = "X-Curator-Ack: " + std::to_string(ackCmdSeq);
    headers = api.slist_append(headers, ackHdr.c_str());

    api.easy_setopt(curl, kOptUrl, url.c_str());
    api.easy_setopt(curl, kOptUserAgent, "MCo-Curator/1.0");
    api.easy_setopt(curl, kOptHttpHeader, headers);
    api.easy_setopt(curl, kOptPost, 1L);
    api.easy_setopt(curl, kOptPostFields, jsonBody.data());
    api.easy_setopt(curl, kOptPostFieldSize, static_cast<long>(jsonBody.size()));
    api.easy_setopt(curl, kOptNoSignal, 1L);
    api.easy_setopt(curl, kOptConnectTimeout, static_cast<long>(kSidecarConnectTimeoutSec));
    api.easy_setopt(curl, kOptTimeout, static_cast<long>(kSidecarTotalTimeoutSec));
    api.easy_setopt(curl, kOptWriteFunction, &writeCallback);
    api.easy_setopt(curl, kOptWriteData, &wctx);

    CURLcode rc = api.easy_perform(curl);
    long httpCode = 0;
    api.easy_getinfo(curl, kInfoResponseCode, &httpCode);

    api.slist_free_all(headers);

    if (wctx.tooLarge) {
        api.easy_cleanup(g_sidecarCurl);
        g_sidecarCurl = nullptr;
        res.error = "Response exceeded limit";
        return res;
    }
    if (rc != kCurleOk) {
        const char *msg = api.easy_strerror(rc);
        api.easy_cleanup(g_sidecarCurl);
        g_sidecarCurl = nullptr;
        res.error = msg ? msg : "curl error";
        return res;
    }

    res.statusCode = httpCode;
    res.body = std::move(body);
    res.ok = (httpCode >= 200 && httpCode < 300);
    if (!res.ok) {
        res.error = "HTTP " + std::to_string(httpCode);
    }
    return res;
}

HttpResponse httpFetchGet(const std::string &initialUrl) {
    HttpResponse res;
    const CurlApi &api = getCurlApi();
    if (!api.loaded) {
        res.error = api.loadError;
        return res;
    }

    std::string currentUrl = initialUrl;
    for (int hop = 0; hop <= kFetchMaxRedirects; ++hop) {
        ParsedUrl parsed = parseAllowedUrl(currentUrl);
        if (!parsed.valid) {
            res.error = hop == 0 ? parsed.error : ("Blocked redirect target: " + parsed.error);
            return res;
        }

        CURL *curl = api.easy_init();
        if (!curl) {
            res.error = "curl_easy_init failed";
            return res;
        }

        std::string body;
        WriteCtx wctx{&body, kMaxFetchResponseBytes, false};
        HeaderCtx hctx{};
        curl_slist *headers = nullptr;
        headers = api.slist_append(headers, "Cache-Control: no-cache");

        api.easy_setopt(curl, kOptUrl, currentUrl.c_str());
        api.easy_setopt(curl, kOptUserAgent, "MCo-Curator/1.0");
        api.easy_setopt(curl, kOptHttpHeader, headers);
        api.easy_setopt(curl, kOptFollowLocation, 0L);
        api.easy_setopt(curl, kOptNoSignal, 1L);
        api.easy_setopt(curl, kOptConnectTimeout, static_cast<long>(kFetchConnectTimeoutSec));
        api.easy_setopt(curl, kOptTimeout, static_cast<long>(kFetchTotalTimeoutSec));
        api.easy_setopt(curl, kOptSslVerifyPeer, 1L);
        api.easy_setopt(curl, kOptSslVerifyHost, 2L);
        api.easy_setopt(curl, kOptWriteFunction, &writeCallback);
        api.easy_setopt(curl, kOptWriteData, &wctx);
        api.easy_setopt(curl, kOptHeaderFunction, &headerCallback);
        api.easy_setopt(curl, kOptHeaderData, &hctx);

        CURLcode rc = api.easy_perform(curl);
        long httpCode = 0;
        api.easy_getinfo(curl, kInfoResponseCode, &httpCode);

        api.slist_free_all(headers);
        api.easy_cleanup(curl);

        if (wctx.tooLarge) {
            res.error = "Response exceeded 2 MB limit";
            return res;
        }
        if (rc != kCurleOk) {
            const char *msg = api.easy_strerror(rc);
            res.error = std::string("HTTP request failed: ") + (msg ? msg : "unknown curl error");
            return res;
        }

        res.statusCode = httpCode;
        if (isRedirectStatus(httpCode) && !hctx.location.empty()) {
            if (hop == kFetchMaxRedirects) {
                res.error = "Too many HTTP redirects";
                return res;
            }
            currentUrl = resolveRedirectUrl(parsed, hctx.location);
            continue;
        }

        if (httpCode != 200) {
            res.error = "HTTP " + std::to_string(httpCode);
            return res;
        }

        res.ok = true;
        res.body = std::move(body);
        return res;
    }

    res.error = "Too many HTTP redirects";
    return res;
}

}  // namespace mco_curator
