#include "http_client.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

#include <atomic>
#include <cctype>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

namespace mco_curator {

namespace {

constexpr const char *kVersion = "0.3.0";
constexpr const char *kExtName = "mco_curator";
constexpr size_t kMaxOutbox = 128;
constexpr size_t kMaxInbox = 64;
constexpr int kMaxSendRetries = 4;

// Remote SQF fetcher constants
constexpr size_t kFetchChunkBytes = 8192;
constexpr int kMaxConcurrentFetches = 8;
constexpr int64_t kFetchExpireSeconds = 300;
constexpr const char *kAllowedFetchHosts[] = {"mts2.mcore.xyz"};

using CallbackFn = int (*)(char const *name, char const *function, char const *data);

struct OutPacket {
    uint64_t seq = 0;
    std::string json;
    int retries = 0;
};

// Remote script fetcher state
enum class FetchState {
    Pending,
    Done,
    Error
};

struct FetchJob {
    uint64_t id = 0;
    std::string url;
    FetchState state = FetchState::Pending;
    std::string error;
    std::vector<std::string> chunks;
    size_t origBytes = 0;
    size_t cleanBytes = 0;
    int64_t elapsedMs = 0;
    std::chrono::steady_clock::time_point finishedAt;
    std::mutex mu;
};

// Immortal heap-allocated state: prevents static destruction order crashes on .so/.dll unload
struct BridgeState {
    std::atomic<CallbackFn> callback{nullptr};
    std::atomic<bool> running{false};
    std::atomic<bool> connected{false};
    std::atomic<uint64_t> sent{0};
    std::atomic<uint64_t> dropped{0};
    std::atomic<uint64_t> nextSeq{1};
    std::atomic<uint64_t> lastAckCmdSeq{0};

    std::mutex mu;
    std::condition_variable cv;
    EndpointConfig cfg;
    std::deque<OutPacket> outbox;
    std::deque<std::string> inbox;
    bool initialized = false;

    std::atomic<uint64_t> nextFetchId{1};
    std::atomic<int> activeFetches{0};
    std::mutex fetchJobsMu;
    std::unordered_map<uint64_t, std::shared_ptr<FetchJob>> fetchJobs;
};

BridgeState &S() {
    static BridgeState *state = new BridgeState();
    return *state;
}

void writeOut(char *output, int outputSize, const std::string &s) {
    if (!output || outputSize <= 0) {
        return;
    }
    size_t maxCopy = static_cast<size_t>(outputSize - 1);
    size_t n = s.size() < maxCopy ? s.size() : maxCopy;
    if (n > 0) {
        std::memcpy(output, s.data(), n);
    }
    output[n] = '\0';
}

std::string toLowerAscii(std::string s) {
    for (char &c : s) {
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    }
    return s;
}

bool parseUint64(const std::string &s, uint64_t &out) {
    if (s.empty()) {
        return false;
    }
    uint64_t val = 0;
    for (char c : s) {
        if (c < '0' || c > '9') {
            return false;
        }
        uint64_t digit = static_cast<uint64_t>(c - '0');
        if (val > (UINT64_MAX - digit) / 10) {
            return false;
        }
        val = val * 10 + digit;
    }
    out = val;
    return true;
}

bool parsePort(const std::string &s, uint16_t &out) {
    uint64_t val = 0;
    if (!parseUint64(s, val) || val == 0 || val > 65535) {
        return false;
    }
    out = static_cast<uint16_t>(val);
    return true;
}

bool hasDotDotSegment(const std::string &path) {
    size_t pos = 0;
    while (pos < path.size()) {
        size_t slash = path.find('/', pos);
        size_t end = slash == std::string::npos ? path.size() : slash;
        if (end - pos == 2 && path[pos] == '.' && path[pos + 1] == '.') {
            return true;
        }
        if (slash == std::string::npos) {
            break;
        }
        pos = slash + 1;
    }
    return false;
}

bool isFetchHostAllowed(const std::string &hostLower) {
    for (const char *allowed : kAllowedFetchHosts) {
        if (hostLower == allowed) {
            return true;
        }
    }
    return false;
}

std::string unquoteSqfArg(const char *raw) {
    if (!raw) {
        return {};
    }
    std::string s(raw);
    if (s.size() >= 2 && s.front() == '"' && s.back() == '"') {
        std::string out;
        out.reserve(s.size() - 2);
        for (size_t i = 1; i + 1 < s.size(); ++i) {
            if (s[i] == '"' && i + 2 < s.size() && s[i + 1] == '"') {
                out.push_back('"');
                ++i;
            } else {
                out.push_back(s[i]);
            }
        }
        return out;
    }
    return s;
}

void trimTrailingHorizontalWs(std::string &out) {
    while (!out.empty() && (out.back() == ' ' || out.back() == '\t')) {
        out.pop_back();
    }
}

std::string sanitizeSqf(const std::string &raw) {
    size_t start = 0;
    if (raw.size() >= 3) {
        unsigned char b0 = static_cast<unsigned char>(raw[0]);
        unsigned char b1 = static_cast<unsigned char>(raw[1]);
        unsigned char b2 = static_cast<unsigned char>(raw[2]);
        if (b0 == 0xEF && b1 == 0xBB && b2 == 0xBF) {
            start = 3;
        }
    }

    std::string norm;
    norm.reserve(raw.size() - start);
    for (size_t i = start; i < raw.size(); ++i) {
        if (raw[i] == '\r') {
            if (i + 1 < raw.size() && raw[i + 1] == '\n') {
                ++i;
            }
            norm.push_back('\n');
        } else {
            norm.push_back(raw[i]);
        }
    }

    std::string out;
    out.reserve(norm.size());
    bool inDouble = false;
    bool inSingle = false;
    bool inLineComment = false;
    bool inBlockComment = false;
    bool blockHadNewline = false;

    for (size_t i = 0; i < norm.size(); ++i) {
        char c = norm[i];
        char next = (i + 1 < norm.size()) ? norm[i + 1] : '\0';

        if (inLineComment) {
            if (c == '\n') {
                trimTrailingHorizontalWs(out);
                out.push_back('\n');
                inLineComment = false;
            }
            continue;
        }

        if (inBlockComment) {
            if (c == '\n') {
                trimTrailingHorizontalWs(out);
                out.push_back('\n');
                blockHadNewline = true;
            } else if (c == '*' && next == '/') {
                if (!blockHadNewline && !out.empty() && out.back() != ' ' && out.back() != '\t' && out.back() != '\n') {
                    out.push_back(' ');
                }
                inBlockComment = false;
                ++i;
            }
            continue;
        }

        if (inDouble) {
            out.push_back(c);
            if (c == '"') {
                if (next == '"') {
                    out.push_back(next);
                    ++i;
                } else {
                    inDouble = false;
                }
            }
            continue;
        }

        if (inSingle) {
            out.push_back(c);
            if (c == '\'') {
                if (next == '\'') {
                    out.push_back(next);
                    ++i;
                } else {
                    inSingle = false;
                }
            }
            continue;
        }

        if (c == '"') {
            inDouble = true;
            out.push_back(c);
        } else if (c == '\'') {
            inSingle = true;
            out.push_back(c);
        } else if (c == '/' && next == '/') {
            inLineComment = true;
            ++i;
        } else if (c == '/' && next == '*') {
            inBlockComment = true;
            blockHadNewline = false;
            ++i;
        } else if (c == '\n') {
            trimTrailingHorizontalWs(out);
            out.push_back('\n');
        } else {
            out.push_back(c);
        }
    }

    if (!inDouble && !inSingle) {
        trimTrailingHorizontalWs(out);
    }
    return out;
}

std::vector<std::string> splitUtf8Chunks(const std::string &text, size_t maxBytes) {
    std::vector<std::string> chunks;
    size_t pos = 0;
    while (pos < text.size()) {
        size_t remaining = text.size() - pos;
        size_t len = remaining < maxBytes ? remaining : maxBytes;
        if (pos + len < text.size()) {
            size_t back = 0;
            while (back < 3 && len > 1 && (static_cast<unsigned char>(text[pos + len]) & 0xC0) == 0x80) {
                --len;
                ++back;
            }
        }
        chunks.emplace_back(text.data() + pos, len);
        pos += len;
    }
    return chunks;
}

void cleanupExpiredFetchJobsLocked() {
    auto &st = S();
    auto now = std::chrono::steady_clock::now();
    for (auto it = st.fetchJobs.begin(); it != st.fetchJobs.end();) {
        bool expired = false;
        {
            std::lock_guard<std::mutex> jlk(it->second->mu);
            if (it->second->state != FetchState::Pending) {
                auto age = std::chrono::duration_cast<std::chrono::seconds>(now - it->second->finishedAt).count();
                if (age > kFetchExpireSeconds) {
                    expired = true;
                }
            }
        }
        if (expired) {
            it = st.fetchJobs.erase(it);
        } else {
            ++it;
        }
    }
}

void runFetchWorker(std::shared_ptr<FetchJob> job) {
    struct ActiveGuard {
        ~ActiveGuard() {
            S().activeFetches.fetch_sub(1);
        }
    } guard;

    auto t0 = std::chrono::steady_clock::now();
    HttpResponse http = httpFetchGet(job->url);
    auto t1 = std::chrono::steady_clock::now();
    int64_t elapsedMs = std::chrono::duration_cast<std::chrono::milliseconds>(t1 - t0).count();

    const char *cbEvent = "fetch_done";
    if (!http.ok) {
        std::lock_guard<std::mutex> lk(job->mu);
        job->state = FetchState::Error;
        job->error = http.error;
        job->elapsedMs = elapsedMs;
        job->finishedAt = t1;
        cbEvent = "fetch_error";
    } else if (http.body.find('\0') != std::string::npos) {
        std::lock_guard<std::mutex> lk(job->mu);
        job->state = FetchState::Error;
        job->error = "Response contains binary NUL bytes (not a text SQF script)";
        job->elapsedMs = elapsedMs;
        job->finishedAt = t1;
        cbEvent = "fetch_error";
    } else {
        size_t origBytes = http.body.size();
        std::string cleaned = sanitizeSqf(http.body);
        size_t cleanBytes = cleaned.size();
        std::vector<std::string> chunks = splitUtf8Chunks(cleaned, kFetchChunkBytes);

        std::lock_guard<std::mutex> lk(job->mu);
        job->origBytes = origBytes;
        job->cleanBytes = cleanBytes;
        job->chunks = std::move(chunks);
        job->elapsedMs = elapsedMs;
        job->state = FetchState::Done;
        job->finishedAt = t1;
    }

    if (CallbackFn cb = S().callback.load()) {
        std::string idStr = std::to_string(job->id);
        cb(kExtName, cbEvent, idStr.c_str());
    }
}

void loadConfigLocked() {
    auto &st = S();
    std::ifstream f("mco_curator.ini");
    if (f.is_open()) {
        std::string line;
        while (std::getline(f, line)) {
            line = trimAscii(line);
            if (line.empty() || line[0] == '#' || line[0] == ';') {
                continue;
            }
            size_t eq = line.find('=');
            if (eq == std::string::npos) {
                continue;
            }
            std::string k = trimAscii(line.substr(0, eq));
            std::string v = trimAscii(line.substr(eq + 1));
            if (k == "host" && !v.empty()) {
                st.cfg.host = v;
            } else if (k == "port") {
                uint16_t p = 0;
                if (parsePort(v, p)) {
                    st.cfg.port = p;
                }
            } else if (k == "token") {
                st.cfg.token = v;
            }
        }
    }

    if (const char *h = std::getenv("MCO_CURATOR_HOST"); h && h[0] != '\0') {
        st.cfg.host = h;
    }
    if (const char *p = std::getenv("MCO_CURATOR_PORT"); p && p[0] != '\0') {
        uint16_t pv = 0;
        if (parsePort(p, pv)) {
            st.cfg.port = pv;
        }
    }
    if (const char *t = std::getenv("MCO_CURATOR_TOKEN"); t && t[0] != '\0') {
        st.cfg.token = t;
    }
}

bool extractCmdSeq(const std::string &jsonLine, uint64_t &outSeq) {
    const std::string key = "\"_cseq\":";
    size_t pos = jsonLine.find(key);
    if (pos == std::string::npos) {
        return false;
    }
    pos += key.size();
    while (pos < jsonLine.size() && (jsonLine[pos] == ' ' || jsonLine[pos] == '\t')) {
        ++pos;
    }
    size_t start = pos;
    while (pos < jsonLine.size() && jsonLine[pos] >= '0' && jsonLine[pos] <= '9') {
        ++pos;
    }
    if (pos == start) {
        return false;
    }
    return parseUint64(jsonLine.substr(start, pos - start), outSeq);
}

void pushInboxNdjson(const std::string &body) {
    if (body.empty()) {
        return;
    }
    auto &st = S();
    bool added = false;
    size_t pos = 0;
    {
        std::lock_guard<std::mutex> lk(st.mu);
        uint64_t acked = st.lastAckCmdSeq.load();
        while (pos < body.size()) {
            size_t nl = body.find('\n', pos);
            size_t end = (nl == std::string::npos) ? body.size() : nl;
            std::string line = trimAscii(body.substr(pos, end - pos));
            if (!line.empty() && line[0] == '{') {
                uint64_t cseq = 0;
                bool hasCseq = extractCmdSeq(line, cseq);
                if (hasCseq && cseq <= acked) {
                    // Already accepted on an earlier response; deduplicate
                } else if (st.inbox.size() >= kMaxInbox) {
                    // Backpressure: leave remaining commands unacked so sidecar re-sends once drained
                    break;
                } else {
                    st.inbox.push_back(std::move(line));
                    if (hasCseq && cseq > acked) {
                        acked = cseq;
                        st.lastAckCmdSeq.store(acked);
                    }
                    added = true;
                }
            }
            if (nl == std::string::npos) {
                break;
            }
            pos = nl + 1;
        }
    }
    if (added) {
        if (CallbackFn cb = st.callback.load()) {
            cb(kExtName, "cmd", "1");
        }
    }
}

void workerLoop() {
    auto &st = S();
    int backoffMs = 1000;
    while (st.running.load()) {
        OutPacket pkt;
        EndpointConfig cfgCopy;
        bool isHeartbeat = false;

        {
            std::unique_lock<std::mutex> lk(st.mu);
            if (st.outbox.empty()) {
                st.cv.wait_for(lk, std::chrono::milliseconds(1500), [&st]() {
                    return !st.running.load() || !st.outbox.empty();
                });
            }
            if (!st.running.load()) {
                break;
            }
            cfgCopy = st.cfg;
            if (!st.outbox.empty()) {
                // Peek front without popping until HTTP 2xx confirms delivery
                pkt = st.outbox.front();
            } else {
                isHeartbeat = true;
            }
        }

        uint64_t ackSeq = st.lastAckCmdSeq.load();
        HttpResponse resp;
        if (isHeartbeat) {
            std::string hb =
                std::string("{\"ext\":\"") + kVersion +
                "\",\"sent\":" + std::to_string(st.sent.load()) +
                ",\"dropped\":" + std::to_string(st.dropped.load()) + "}";
            resp = httpPostJson(cfgCopy, "/api/heartbeat", hb, 0, ackSeq);
        } else {
            resp = httpPostJson(cfgCopy, "/api/ingest", pkt.json, pkt.seq, ackSeq);
        }

        if (resp.ok) {
            backoffMs = 1000;
            bool prev = st.connected.exchange(true);
            if (!isHeartbeat) {
                std::lock_guard<std::mutex> lk(st.mu);
                if (!st.outbox.empty() && st.outbox.front().seq == pkt.seq) {
                    st.outbox.pop_front();
                }
                st.sent.fetch_add(1);
            }
            if (!prev) {
                if (CallbackFn cb = st.callback.load()) {
                    cb(kExtName, "connected", "1");
                }
            }
            pushInboxNdjson(resp.body);
        } else {
            st.connected.store(false);
            if (!isHeartbeat) {
                std::lock_guard<std::mutex> lk(st.mu);
                if (!st.outbox.empty() && st.outbox.front().seq == pkt.seq) {
                    st.outbox.front().retries += 1;
                    if (st.outbox.front().retries >= kMaxSendRetries) {
                        st.outbox.pop_front();
                        st.dropped.fetch_add(1);
                    }
                }
            }
            std::unique_lock<std::mutex> lk(st.mu);
            st.cv.wait_for(lk, std::chrono::milliseconds(backoffMs), [&st]() {
                return !st.running.load();
            });
            backoffMs = backoffMs < 4000 ? backoffMs * 2 : 4000;
        }
    }
}

void ensureStarted() {
    auto &st = S();
    std::lock_guard<std::mutex> lk(st.mu);
    if (st.initialized) {
        return;
    }
    loadConfigLocked();
    st.running.store(true);
    std::thread(workerLoop).detach();
    st.initialized = true;
}

void shutdownWorker() {
    auto &st = S();
    st.callback.store(nullptr);
    st.running.store(false);
    st.cv.notify_all();
}

}  // namespace

std::string trimAscii(const std::string &s) {
    size_t a = 0;
    while (a < s.size() && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) {
        ++a;
    }
    size_t b = s.size();
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' || s[b - 1] == '\n')) {
        --b;
    }
    return s.substr(a, b - a);
}

ParsedUrl parseAllowedUrl(const std::string &url) {
    ParsedUrl p;
    if (url.empty() || url.size() > 2048) {
        p.error = "Invalid URL length";
        return p;
    }
    for (unsigned char c : url) {
        if (c <= 0x20 || c == 0x7F || c == '\\') {
            p.error = "URL contains illegal whitespace or control characters";
            return p;
        }
    }

    size_t schemeEnd = url.find("://");
    if (schemeEnd == std::string::npos) {
        p.error = "URL must start with http:// or https://";
        return p;
    }

    p.scheme = toLowerAscii(url.substr(0, schemeEnd));
    if (p.scheme == "https") {
        p.isHttps = true;
        p.port = 443;
    } else if (p.scheme == "http") {
        p.isHttps = false;
        p.port = 80;
    } else {
        p.error = "Only http:// and https:// URLs are allowed";
        return p;
    }

    size_t authStart = schemeEnd + 3;
    size_t pathStart = url.find('/', authStart);
    if (pathStart == std::string::npos) {
        p.error = "URL must include a script path";
        return p;
    }

    std::string authority = url.substr(authStart, pathStart - authStart);
    if (authority.empty() || authority.find('@') != std::string::npos) {
        p.error = "Malformed URL authority";
        return p;
    }

    size_t colon = authority.find(':');
    std::string hostPart = colon == std::string::npos ? authority : authority.substr(0, colon);
    p.host = toLowerAscii(hostPart);
    if (!isFetchHostAllowed(p.host)) {
        p.error = "Host not allowlisted: " + p.host;
        return p;
    }

    if (colon != std::string::npos) {
        uint64_t parsedPort = 0;
        if (!parseUint64(authority.substr(colon + 1), parsedPort) || parsedPort != p.port) {
            p.error = "Non-standard port is not allowed";
            return p;
        }
    }

    size_t frag = url.find('#', pathStart);
    p.pathAndQuery = frag == std::string::npos ? url.substr(pathStart) : url.substr(pathStart, frag - pathStart);
    size_t qpos = p.pathAndQuery.find('?');
    std::string pathOnly = qpos == std::string::npos ? p.pathAndQuery : p.pathAndQuery.substr(0, qpos);
    if (pathOnly.size() < 2 || hasDotDotSegment(pathOnly)) {
        p.error = "Invalid URL path";
        return p;
    }

    p.valid = true;
    return p;
}

std::string resolveRedirectUrl(const ParsedUrl &base, const std::string &location) {
    if (location.empty()) {
        return {};
    }
    std::string low = toLowerAscii(location.substr(0, 8));
    if (low.rfind("http://", 0) == 0 || low.rfind("https://", 0) == 0) {
        return location;
    }
    if (location.size() >= 2 && location[0] == '/' && location[1] == '/') {
        return base.scheme + ":" + location;
    }
    if (location[0] == '/') {
        return base.scheme + "://" + base.host + location;
    }
    size_t qpos = base.pathAndQuery.find('?');
    std::string pathOnly = qpos == std::string::npos ? base.pathAndQuery : base.pathAndQuery.substr(0, qpos);
    size_t lastSlash = pathOnly.rfind('/');
    std::string dir = lastSlash == std::string::npos ? "/" : pathOnly.substr(0, lastSlash + 1);
    return base.scheme + "://" + base.host + dir + location;
}

}  // namespace mco_curator

#ifdef _WIN32
#define MCO_EXT_EXPORT __declspec(dllexport)
#define MCO_EXT_CALL __stdcall

BOOL WINAPI DllMain(HINSTANCE, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_DETACH) {
        mco_curator::shutdownWorker();
    }
    return TRUE;
}
#else
#define MCO_EXT_EXPORT __attribute__((visibility("default")))
#define MCO_EXT_CALL

__attribute__((destructor))
static void mcoCuratorOnUnload() {
    mco_curator::shutdownWorker();
}
#endif

extern "C" {

static int handleExtensionArgs(
    char *output,
    int outputSize,
    const char *function,
    const char **args,
    int argsCnt
);

MCO_EXT_EXPORT void MCO_EXT_CALL RVExtensionVersion(char *output, int outputSize) {
    try {
        mco_curator::writeOut(output, outputSize, mco_curator::kVersion);
    } catch (...) {
        if (output && outputSize > 0) {
            output[0] = '\0';
        }
    }
}

MCO_EXT_EXPORT void MCO_EXT_CALL RVExtensionRegisterCallback(
    int (*callbackProc)(char const *name, char const *function, char const *data)
) {
    try {
        mco_curator::S().callback.store(callbackProc);
        mco_curator::ensureStarted();
    } catch (...) {
    }
}

MCO_EXT_EXPORT void MCO_EXT_CALL RVExtension(char *output, int outputSize, const char *function) {
    try {
        if (function && std::strcmp(function, "version") == 0) {
            mco_curator::writeOut(output, outputSize, mco_curator::kVersion);
            return;
        }
        mco_curator::writeOut(output, outputSize, "");
    } catch (...) {
        if (output && outputSize > 0) {
            output[0] = '\0';
        }
    }
}

MCO_EXT_EXPORT int MCO_EXT_CALL RVExtensionArgs(
    char *output,
    int outputSize,
    const char *function,
    const char **args,
    int argsCnt
) {
    try {
        return handleExtensionArgs(output, outputSize, function, args, argsCnt);
    } catch (...) {
        if (output && outputSize > 0) {
            const char *msg = "internal error";
            size_t maxCopy = static_cast<size_t>(outputSize - 1);
            size_t n = std::strlen(msg);
            if (n > maxCopy) {
                n = maxCopy;
            }
            std::memcpy(output, msg, n);
            output[n] = '\0';
        }
        return 1;
    }
}

static int handleExtensionArgs(
    char *output,
    int outputSize,
    const char *function,
    const char **args,
    int argsCnt
) {
    using namespace mco_curator;
    if (!function || function[0] == '\0') {
        writeOut(output, outputSize, "missing command");
        return 1;
    }

    std::string cmd(function);

    if (cmd == "version") {
        writeOut(output, outputSize, kVersion);
        return 0;
    }

    // === Remote SQF script fetcher commands (mts2.mcore.xyz) ===
    if (cmd == "fetch") {
        if (argsCnt < 1 || !args) {
            writeOut(output, outputSize, "Missing URL argument");
            return 1;
        }
        std::string url = unquoteSqfArg(args[0]);
        ParsedUrl parsed = parseAllowedUrl(url);
        if (!parsed.valid) {
            writeOut(output, outputSize, parsed.error);
            return 1;
        }
        auto &st = S();
        if (st.activeFetches.fetch_add(1) >= kMaxConcurrentFetches) {
            st.activeFetches.fetch_sub(1);
            writeOut(output, outputSize, "Too many concurrent downloads");
            return 1;
        }

        auto job = std::make_shared<FetchJob>();
        job->id = st.nextFetchId.fetch_add(1);
        job->url = std::move(url);
        {
            std::lock_guard<std::mutex> lk(st.fetchJobsMu);
            cleanupExpiredFetchJobsLocked();
            st.fetchJobs[job->id] = job;
        }

        try {
            std::thread(runFetchWorker, job).detach();
        } catch (...) {
            st.activeFetches.fetch_sub(1);
            std::lock_guard<std::mutex> lk(st.fetchJobsMu);
            st.fetchJobs.erase(job->id);
            writeOut(output, outputSize, "Failed to spawn download thread");
            return 1;
        }

        writeOut(output, outputSize, std::to_string(job->id));
        return 0;
    }

    if (cmd == "meta") {
        if (argsCnt < 1 || !args) {
            writeOut(output, outputSize, "Missing request id");
            return 1;
        }
        uint64_t id = 0;
        if (!parseUint64(unquoteSqfArg(args[0]), id)) {
            writeOut(output, outputSize, "Invalid request id");
            return 1;
        }
        auto &st = S();
        std::shared_ptr<FetchJob> job;
        {
            std::lock_guard<std::mutex> lk(st.fetchJobsMu);
            auto it = st.fetchJobs.find(id);
            if (it != st.fetchJobs.end()) {
                job = it->second;
            }
        }
        if (!job) {
            writeOut(output, outputSize, "Unknown or expired request id");
            return 1;
        }
        FetchState fstate = FetchState::Pending;
        std::string err;
        std::string meta;
        {
            std::lock_guard<std::mutex> jlk(job->mu);
            fstate = job->state;
            if (fstate == FetchState::Error) {
                err = job->error;
            } else if (fstate == FetchState::Done) {
                meta = std::to_string(job->chunks.size()) + "|" +
                       std::to_string(job->origBytes) + "|" +
                       std::to_string(job->cleanBytes) + "|" +
                       std::to_string(job->elapsedMs);
            }
        }
        if (fstate == FetchState::Pending) {
            writeOut(output, outputSize, "pending");
            return 2;
        }
        if (fstate == FetchState::Error) {
            writeOut(output, outputSize, err);
            return 1;
        }
        writeOut(output, outputSize, meta);
        return 0;
    }

    if (cmd == "chunk") {
        if (argsCnt < 2 || !args) {
            writeOut(output, outputSize, "");
            return 1;
        }
        uint64_t id = 0;
        uint64_t idx = 0;
        if (!parseUint64(unquoteSqfArg(args[0]), id) || !parseUint64(unquoteSqfArg(args[1]), idx)) {
            writeOut(output, outputSize, "");
            return 1;
        }
        auto &st = S();
        std::shared_ptr<FetchJob> job;
        {
            std::lock_guard<std::mutex> lk(st.fetchJobsMu);
            auto it = st.fetchJobs.find(id);
            if (it != st.fetchJobs.end()) {
                job = it->second;
            }
        }
        if (!job) {
            writeOut(output, outputSize, "");
            return 1;
        }
        std::lock_guard<std::mutex> jlk(job->mu);
        if (job->state != FetchState::Done || idx >= job->chunks.size()) {
            writeOut(output, outputSize, "");
            return 1;
        }
        writeOut(output, outputSize, job->chunks[static_cast<size_t>(idx)]);
        return 0;
    }

    if (cmd == "free") {
        if (argsCnt >= 1 && args) {
            uint64_t id = 0;
            if (parseUint64(unquoteSqfArg(args[0]), id)) {
                auto &st = S();
                std::lock_guard<std::mutex> lk(st.fetchJobsMu);
                st.fetchJobs.erase(id);
            }
        }
        writeOut(output, outputSize, "ok");
        return 0;
    }

    // === Curator sidecar bridge commands ===
    ensureStarted();
    auto &st = S();

    if (cmd == "config") {
        std::lock_guard<std::mutex> lk(st.mu);
        if (argsCnt >= 1 && args) {
            std::string h = unquoteSqfArg(args[0]);
            if (!h.empty()) {
                st.cfg.host = h;
            }
        }
        if (argsCnt >= 2 && args) {
            uint16_t p = 0;
            if (parsePort(unquoteSqfArg(args[1]), p)) {
                st.cfg.port = p;
            }
        }
        if (argsCnt >= 3 && args) {
            st.cfg.token = unquoteSqfArg(args[2]);
        }
        writeOut(output, outputSize, st.cfg.host + ":" + std::to_string(st.cfg.port));
        return 0;
    }

    if (cmd == "send") {
        if (argsCnt < 1 || !args) {
            writeOut(output, outputSize, "missing payload");
            return 1;
        }
        std::string payload = unquoteSqfArg(args[0]);
        bool droppedOldest = false;
        {
            std::lock_guard<std::mutex> lk(st.mu);
            if (st.outbox.size() >= kMaxOutbox) {
                st.outbox.pop_front();
                st.dropped.fetch_add(1);
                droppedOldest = true;
            }
            OutPacket pkt;
            pkt.seq = st.nextSeq.fetch_add(1);
            pkt.json = std::move(payload);
            pkt.retries = 0;
            st.outbox.push_back(std::move(pkt));
        }
        st.cv.notify_one();
        writeOut(output, outputSize, droppedOldest ? "dropped_oldest" : "ok");
        return 0;
    }

    if (cmd == "poll") {
        std::string item;
        {
            std::lock_guard<std::mutex> lk(st.mu);
            if (!st.inbox.empty()) {
                item = std::move(st.inbox.front());
                st.inbox.pop_front();
            }
        }
        if (item.empty()) {
            writeOut(output, outputSize, "");
            return 2;
        }
        if (outputSize <= 0 || item.size() >= static_cast<size_t>(outputSize)) {
            writeOut(output, outputSize, "truncated:" + std::to_string(item.size()));
            return 3;
        }
        writeOut(output, outputSize, item);
        return 0;
    }

    if (cmd == "status") {
        size_t outSz = 0;
        size_t inSz = 0;
        {
            std::lock_guard<std::mutex> lk(st.mu);
            outSz = st.outbox.size();
            inSz = st.inbox.size();
        }
        std::string s =
            std::string(st.connected.load() ? "1" : "0") + "|" +
            std::to_string(st.sent.load()) + "|" +
            std::to_string(st.dropped.load()) + "|" +
            std::to_string(outSz) + "|" +
            std::to_string(inSz);
        writeOut(output, outputSize, s);
        return 0;
    }

    writeOut(output, outputSize, "unknown command");
    return 1;
}

}  // extern "C"
