"""Network boundary for the disposable URL resolution process."""

from __future__ import annotations

import http.cookiejar
import ipaddress
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

from ..contracts import ServiceError

TUN = ipaddress.ip_network("198.18.0.0/15")
PRIVATE_SUFFIXES = (
    ".local",
    ".localhost",
    ".lan",
    ".internal",
    ".corp",
    ".test",
    ".home.arpa",
    ".invalid",
    ".onion",
)
MAX_REDIRECTS = 6
BILI_ORIGIN = "https://www.bilibili.com/"


def denied(message="无法访问这个地址，请粘贴公开的视频链接。"):
    raise ServiceError("PUBLIC_URL_REQUIRED", message, 403)


def public_ip(host):
    address = ipaddress.ip_address(host)
    if address.version == 6:
        if address.ipv4_mapped:
            address = address.ipv4_mapped
        elif address.sixtofour or address.teredo or address in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def domain(host):
    if not host or len(host) > 253 or "%" in host:
        denied()
    try:
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        denied()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if (
            "." not in host
            or host.endswith(PRIVATE_SUFFIXES)
            or not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})", host
            )
        ):
            denied()
    else:
        if not public_ip(host):
            denied("无法从本机或局域网地址获取视频，请直接导入文件。")
    return host


def check_url(url):
    if not isinstance(url, str) or len(url) > 8192 or re.search(r"[\x00-\x20\\\x7f]", url):
        denied()
    try:
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https"):
            denied("请粘贴以 https:// 或 http:// 开头的完整链接。")
        if p.username is not None or p.password is not None:
            denied("链接中包含账号信息，请复制视频页面的网址。")
        if p.port is not None and p.port != (443 if p.scheme == "https" else 80):
            denied("这条视频线路使用了不支持的端口，请换一个链接或导入本地文件。")
        domain(p.hostname)
    except ValueError:
        denied()
    return p


def virtual_interface():
    import psutil

    return any(
        a.family == socket.AF_INET and ipaddress.ip_address(a.address) in TUN
        for group in psutil.net_if_addrs().values()
        for a in group
    )


def install_network():
    """Validate DNS results and the actual numeric socket destination. Worker only."""
    original = socket.getaddrinfo
    tun = virtual_interface()
    allowed_tun = set()

    def resolve(host, port, *args, **kwargs):
        name = domain(host.decode("ascii") if isinstance(host, bytes) else host)
        results = original(host, port, *args, **kwargs)
        for _, _, _, _, addr in results:
            ip = addr[0]
            if public_ip(ip):
                continue
            # OS fake-IP interfaces return benchmark addresses for TLS domain names.
            # Never grant this exception to a literal address, HTTP or an inactive tunnel.
            if tun and int(port) == 443 and ipaddress.ip_address(ip) in TUN and ip != name:
                allowed_tun.add(ip)
            else:
                denied("网站指向了非公网地址，请检查网络或代理设置。")
        return results

    def audit(event, args):
        if event == "socket.connect":
            addr = args[1]
            if not isinstance(addr, tuple) or addr[1] not in (80, 443):
                denied()
            if not public_ip(addr[0]) and not (addr[1] == 443 and addr[0] in allowed_tun):
                denied()
        elif event in ("subprocess.Popen", "os.system", "os.startfile", "os.spawn", "os.exec"):
            raise PermissionError("external executables disabled")

    socket.getaddrinfo = resolve
    sys.addaudithook(audit)


class Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS
    max_repeats = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = check_url(newurl)
        src = check_url(req.full_url)
        if src.scheme == "https" and dest.scheme != "https":
            denied()
        if dest.hostname != src.hostname and req.data:
            denied()
        result = super().redirect_request(req, fp, code, msg, headers, newurl)
        if result and dest.hostname != src.hostname:
            for header in ("Authorization", "Cookie", "Referer", "Origin"):
                result.remove_header(header)
            # A Bilibili CDN can redirect to a different delivery partner. Only
            # the fixed public site origin is needed, never the video page URL.
            if (
                src.scheme == "https"
                and src.hostname.endswith(".bilivideo.com")
                and req.get_header("Referer") == BILI_ORIGIN
            ):
                result.add_header("Referer", BILI_ORIGIN)
        return result


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            Redirect(),
            urllib.request.HTTPCookieProcessor(self.jar),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )
        self.count = 0

    def open(self, url, headers=None, data=None, method=None, *, continuation=False):
        check_url(url)
        # Continuations are already bounded by the verified track size and retry budget.
        if not continuation:
            self.count += 1
        if self.count > 75:
            raise ServiceError("REQUEST_LIMIT", "站点要求的请求过多，请使用本地文件。", 422)
        parsed = urllib.parse.urlsplit(url)
        host = domain(parsed.hostname)
        url = urllib.parse.urlunsplit(
            (
                parsed.scheme,
                "[" + host + "]" if ":" in host else host,
                urllib.parse.quote(parsed.path, safe="/$:@+,;=-._~!()*'&%"),
                urllib.parse.quote(parsed.query, safe="=&?:;/+,@!~*$'()%-._"),
                "",
            )
        )
        safe = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
            "Accept-Encoding": "identity",
        }
        for key, value in (headers or {}).items():
            if key.lower() in {
                "user-agent",
                "accept",
                "accept-language",
                "content-type",
                "range",
                "referer",
                "origin",
            }:
                if key.lower() in {"referer", "origin"}:
                    ref = check_url(value)
                    value = urllib.parse.urlunsplit((ref.scheme, ref.netloc, "/", "", ""))
                if "\r" not in value and "\n" not in value:
                    safe[key] = value
        req = urllib.request.Request(url, headers=safe, data=data, method=method)
        return self.opener.open(req, timeout=18)
