#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#ifndef WINVER
#define WINVER 0x0A00
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include "http_client.h"

#include <windows.h>
#include <winhttp.h>

#include <string>
#include <vector>

#ifndef WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY
#define WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY 4
#endif

namespace mco_curator {

namespace {

std::wstring utf8ToWide(const std::string &s) {
    if (s.empty()) {
        return {};
    }
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (n <= 0) {
        return {};
    }
    std::wstring w(static_cast<size_t>(n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), &w[0], n);
    return w;
}

std::string wideToUtf8(const std::wstring &w) {
    if (w.empty()) {
        return {};
    }
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    if (n <= 0) {
        return {};
    }
    std::string s(static_cast<size_t>(n), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), &s[0], n, nullptr, nullptr);
    return s;
}

std::string winErrStr(const char *prefix, DWORD err) {
    return std::string(prefix) + " (WinHTTP error " + std::to_string(err) + ")";
}

bool isRedirectStatus(DWORD code) {
    return code == 301 || code == 302 || code == 303 || code == 307 || code == 308;
}

struct ScopedWinHttp {
    HINTERNET h = nullptr;
    explicit ScopedWinHttp(HINTERNET handle = nullptr) : h(handle) {}
    ~ScopedWinHttp() {
        if (h) {
            WinHttpCloseHandle(h);
        }
    }
    ScopedWinHttp(const ScopedWinHttp &) = delete;
    ScopedWinHttp &operator=(const ScopedWinHttp &) = delete;
};

}  // namespace

HttpResponse httpPostJson(
    const EndpointConfig &cfg,
    const std::string &path,
    const std::string &jsonBody,
    uint64_t seq,
    uint64_t ackCmdSeq
) {
    HttpResponse res;

    ScopedWinHttp session(WinHttpOpen(
        L"MCo-Curator/1.0",
        WINHTTP_ACCESS_TYPE_NO_PROXY,
        WINHTTP_NO_PROXY_NAME,
        WINHTTP_NO_PROXY_BYPASS,
        0
    ));
    if (!session.h) {
        res.error = winErrStr("WinHttpOpen failed", GetLastError());
        return res;
    }

    WinHttpSetTimeouts(
        session.h,
        kSidecarConnectTimeoutSec * 1000,
        kSidecarConnectTimeoutSec * 1000,
        kSidecarTotalTimeoutSec * 1000,
        kSidecarTotalTimeoutSec * 1000
    );

    std::wstring wHost = utf8ToWide(cfg.host);
    std::wstring wPath = utf8ToWide(path);

    ScopedWinHttp conn(WinHttpConnect(session.h, wHost.c_str(), cfg.port, 0));
    if (!conn.h) {
        res.error = winErrStr("WinHttpConnect failed", GetLastError());
        return res;
    }

    ScopedWinHttp req(WinHttpOpenRequest(
        conn.h,
        L"POST",
        wPath.c_str(),
        nullptr,
        WINHTTP_NO_REFERER,
        WINHTTP_DEFAULT_ACCEPT_TYPES,
        0
    ));
    if (!req.h) {
        res.error = winErrStr("WinHttpOpenRequest failed", GetLastError());
        return res;
    }

    std::wstring hdrs = L"Content-Type: application/json\r\n";
    if (!cfg.token.empty()) {
        hdrs += L"X-Curator-Token: " + utf8ToWide(cfg.token) + L"\r\n";
    }
    if (seq > 0) {
        hdrs += L"X-Curator-Seq: " + utf8ToWide(std::to_string(seq)) + L"\r\n";
    }
    hdrs += L"X-Curator-Ack: " + utf8ToWide(std::to_string(ackCmdSeq)) + L"\r\n";

    BOOL sent = WinHttpSendRequest(
        req.h,
        hdrs.c_str(),
        static_cast<DWORD>(hdrs.size()),
        const_cast<char *>(jsonBody.data()),
        static_cast<DWORD>(jsonBody.size()),
        static_cast<DWORD>(jsonBody.size()),
        0
    );
    if (!sent) {
        res.error = winErrStr("WinHttpSendRequest failed", GetLastError());
        return res;
    }

    if (!WinHttpReceiveResponse(req.h, nullptr)) {
        res.error = winErrStr("WinHttpReceiveResponse failed", GetLastError());
        return res;
    }

    DWORD statusCode = 0;
    DWORD statusSize = sizeof(statusCode);
    if (!WinHttpQueryHeaders(
        req.h,
        WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
        WINHTTP_HEADER_NAME_BY_INDEX,
        &statusCode,
        &statusSize,
        WINHTTP_NO_HEADER_INDEX
    )) {
        res.error = winErrStr("WinHttpQueryHeaders failed", GetLastError());
        return res;
    }

    std::string body;
    std::vector<char> buf(8192);
    for (;;) {
        DWORD avail = 0;
        if (!WinHttpQueryDataAvailable(req.h, &avail)) {
            res.error = winErrStr("WinHttpQueryDataAvailable failed", GetLastError());
            return res;
        }
        if (avail == 0) {
            break;
        }
        while (avail > 0) {
            DWORD toRead = avail < buf.size() ? avail : static_cast<DWORD>(buf.size());
            DWORD got = 0;
            if (!WinHttpReadData(req.h, buf.data(), toRead, &got)) {
                res.error = winErrStr("WinHttpReadData failed", GetLastError());
                return res;
            }
            if (got == 0) {
                avail = 0;
                break;
            }
            if (body.size() + got > kMaxSidecarResponseBytes) {
                res.error = "Response exceeded limit";
                return res;
            }
            body.append(buf.data(), got);
            avail = got <= avail ? (avail - got) : 0;
        }
    }

    res.statusCode = static_cast<long>(statusCode);
    res.body = std::move(body);
    res.ok = (statusCode >= 200 && statusCode < 300);
    if (!res.ok) {
        res.error = "HTTP " + std::to_string(statusCode);
    }
    return res;
}

HttpResponse httpFetchGet(const std::string &initialUrl) {
    HttpResponse res;

    HINTERNET rawSession = WinHttpOpen(
        L"MCo-Curator/1.0",
        WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
        WINHTTP_NO_PROXY_NAME,
        WINHTTP_NO_PROXY_BYPASS,
        0
    );
    if (!rawSession) {
        rawSession = WinHttpOpen(
            L"MCo-Curator/1.0",
            WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
            WINHTTP_NO_PROXY_NAME,
            WINHTTP_NO_PROXY_BYPASS,
            0
        );
    }
    if (!rawSession) {
        res.error = winErrStr("WinHttpOpen failed", GetLastError());
        return res;
    }
    ScopedWinHttp session(rawSession);

    WinHttpSetTimeouts(
        session.h,
        kFetchConnectTimeoutSec * 1000,
        kFetchConnectTimeoutSec * 1000,
        kFetchTotalTimeoutSec * 1000,
        kFetchTotalTimeoutSec * 1000
    );

    std::string currentUrl = initialUrl;
    for (int hop = 0; hop <= kFetchMaxRedirects; ++hop) {
        ParsedUrl parsed = parseAllowedUrl(currentUrl);
        if (!parsed.valid) {
            res.error = hop == 0 ? parsed.error : ("Blocked redirect target: " + parsed.error);
            return res;
        }

        std::wstring wHost = utf8ToWide(parsed.host);
        std::wstring wPath = utf8ToWide(parsed.pathAndQuery);

        ScopedWinHttp conn(WinHttpConnect(session.h, wHost.c_str(), parsed.port, 0));
        if (!conn.h) {
            res.error = winErrStr("WinHttpConnect failed", GetLastError());
            return res;
        }

        DWORD flags = parsed.isHttps ? WINHTTP_FLAG_SECURE : 0;
        ScopedWinHttp req(WinHttpOpenRequest(
            conn.h,
            L"GET",
            wPath.c_str(),
            nullptr,
            WINHTTP_NO_REFERER,
            WINHTTP_DEFAULT_ACCEPT_TYPES,
            flags
        ));
        if (!req.h) {
            res.error = winErrStr("WinHttpOpenRequest failed", GetLastError());
            return res;
        }

        DWORD disableFlags = WINHTTP_DISABLE_REDIRECTS;
        WinHttpSetOption(req.h, WINHTTP_OPTION_DISABLE_FEATURE, &disableFlags, sizeof(disableFlags));

        const wchar_t *extraHeaders = L"Cache-Control: no-cache\r\n";
        BOOL sent = WinHttpSendRequest(
            req.h,
            extraHeaders,
            static_cast<DWORD>(-1L),
            WINHTTP_NO_REQUEST_DATA,
            0,
            0,
            0
        );
        if (!sent) {
            res.error = winErrStr("WinHttpSendRequest failed", GetLastError());
            return res;
        }

        if (!WinHttpReceiveResponse(req.h, nullptr)) {
            res.error = winErrStr("WinHttpReceiveResponse failed", GetLastError());
            return res;
        }

        DWORD statusCode = 0;
        DWORD statusSize = sizeof(statusCode);
        if (!WinHttpQueryHeaders(
            req.h,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            WINHTTP_HEADER_NAME_BY_INDEX,
            &statusCode,
            &statusSize,
            WINHTTP_NO_HEADER_INDEX
        )) {
            res.error = winErrStr("WinHttpQueryHeaders(status) failed", GetLastError());
            return res;
        }

        res.statusCode = static_cast<long>(statusCode);
        if (isRedirectStatus(statusCode)) {
            if (hop == kFetchMaxRedirects) {
                res.error = "Too many HTTP redirects";
                return res;
            }
            DWORD locBytes = 0;
            WinHttpQueryHeaders(
                req.h,
                WINHTTP_QUERY_LOCATION,
                WINHTTP_HEADER_NAME_BY_INDEX,
                WINHTTP_NO_OUTPUT_BUFFER,
                &locBytes,
                WINHTTP_NO_HEADER_INDEX
            );
            if (GetLastError() != ERROR_INSUFFICIENT_BUFFER || locBytes < sizeof(wchar_t)) {
                res.error = "HTTP " + std::to_string(statusCode) + " without Location header";
                return res;
            }
            std::wstring wLoc(locBytes / sizeof(wchar_t), L'\0');
            if (!WinHttpQueryHeaders(
                req.h,
                WINHTTP_QUERY_LOCATION,
                WINHTTP_HEADER_NAME_BY_INDEX,
                &wLoc[0],
                &locBytes,
                WINHTTP_NO_HEADER_INDEX
            )) {
                res.error = winErrStr("WinHttpQueryHeaders(Location) failed", GetLastError());
                return res;
            }
            while (!wLoc.empty() && wLoc.back() == L'\0') {
                wLoc.pop_back();
            }
            currentUrl = resolveRedirectUrl(parsed, wideToUtf8(wLoc));
            continue;
        }

        if (statusCode != 200) {
            res.error = "HTTP " + std::to_string(statusCode);
            return res;
        }

        std::string body;
        std::vector<char> buf(16384);
        for (;;) {
            DWORD avail = 0;
            if (!WinHttpQueryDataAvailable(req.h, &avail)) {
                res.error = winErrStr("WinHttpQueryDataAvailable failed", GetLastError());
                return res;
            }
            if (avail == 0) {
                break;
            }
            while (avail > 0) {
                DWORD toRead = avail < buf.size() ? avail : static_cast<DWORD>(buf.size());
                DWORD got = 0;
                if (!WinHttpReadData(req.h, buf.data(), toRead, &got)) {
                    res.error = winErrStr("WinHttpReadData failed", GetLastError());
                    return res;
                }
                if (got == 0) {
                    avail = 0;
                    break;
                }
                if (body.size() + got > kMaxFetchResponseBytes) {
                    res.error = "Response exceeded 2 MB limit";
                    return res;
                }
                body.append(buf.data(), got);
                avail = got <= avail ? (avail - got) : 0;
            }
        }

        res.ok = true;
        res.body = std::move(body);
        return res;
    }

    res.error = "Too many HTTP redirects";
    return res;
}

}  // namespace mco_curator
