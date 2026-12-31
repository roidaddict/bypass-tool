"""Tiny local HTTP CONNECT proxy that resolves hostnames over DNS-over-HTTPS.

Why this exists
---------------
A Pi-hole (or any filtering DNS) on the network answers ad/tracker hostnames
with 0.0.0.0.  Protected-link pages run an adblock probe: if `doubleclick.net`,
`googletagmanager.com`, `ad.plus`, etc. fail to load, the page flags the
visitor as running an adblocker and refuses to hand out the destination.
Chromium's `--dns-over-https-*` switches are ignored in the Playwright build,
so instead we point Chromium at this proxy (`--proxy-server=http://127.0.0.1:PORT`)
which resolves the CONNECT target through Cloudflare/Google DoH and opens the
TLS tunnel directly.  The browser sees real IPs for ad hosts, the page check
passes, and the filter never gets a say.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import threading
import time
from urllib.parse import urlsplit

import requests

_DOH_ENDPOINTS = (
    ("https://cloudflare-dns.com/dns-query", {"accept": "application/dns-json"}),
    ("https://dns.google/resolve", {}),
)

_cache: dict[str, tuple[list[str], float]] = {}
_cache_lock = threading.Lock()

# Hosts that publish only AAAA records (or are otherwise unreachable over
# IPv6 here) get mapped to their equivalent Cloudflare IPv4 edge.  Same trick
# lootlabs.py already uses for Cloudflare's Turnstile challenge host.
IPV4_OVERRIDES: dict[str, list[str]] = {
    "brunhild.challenges.cloudflare.com": ["104.18.16.146"],
    "challenges.cloudflare.com": ["104.18.94.41"],
}


def doh_resolve(host: str, timeout: float = 4.0) -> list[str]:
    """Resolve *host* to a list of IP strings using DoH (cache aware)."""
    host = host.strip().rstrip(".").lower()
    if not host:
        return []
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    if host == "localhost":
        return ["127.0.0.1"]
    override = IPV4_OVERRIDES.get(host)
    if override:
        return list(override)
    now = time.time()
    with _cache_lock:
        hit = _cache.get(host)
        if hit and hit[1] > now:
            return hit[0]

    ips: list[str] = []
    for url, headers in _DOH_ENDPOINTS:
        for qtype in ("A", "AAAA"):
            try:
                r = requests.get(
                    url,
                    params={"name": host, "type": qtype},
                    headers=headers,
                    timeout=timeout,
                )
                if r.status_code != 200:
                    continue
                data = r.json()
                for ans in data.get("Answer", []) or []:
                    if ans.get("type") in (1, 28):
                        val = str(ans.get("data", "")).strip()
                        if val and val not in ips:
                            ips.append(val)
                if ips:
                    break
            except Exception:
                continue
        if ips:
            break

    if not ips:
        # last resort: whatever the local resolver says (may still be usable)
        try:
            for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP):
                ip = info[4][0]
                if ip not in ips and ip != "0.0.0.0":
                    ips.append(ip)
        except Exception:
            pass

    ttl = 120.0
    with _cache_lock:
        _cache[host] = (ips, time.time() + ttl)
    return ips


def _pipe(a: socket.socket, b: socket.socket) -> None:
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except Exception:
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except Exception:
            pass


class DohProxy:
    """Background thread HTTP proxy (CONNECT tunnelling + plain HTTP)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.host = host
        self.port = port or self._free_port()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @staticmethod
    def _free_port() -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> "DohProxy":
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(128)
        self._sock.settimeout(0.5)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(15)
        try:
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    conn.close()
                    return
                buf += chunk
            head, _, rest = buf.partition(b"\r\n\r\n")
            line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            parts = line.split()
            if len(parts) < 2:
                conn.close()
                return
            method, target = parts[0].upper(), parts[1]
            if method == "CONNECT":
                host, _, port_s = target.rpartition(":")
                port = int(port_s) if port_s.isdigit() else 443
                upstream = self._connect(host, port)
                if upstream is None:
                    conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    conn.close()
                    return
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
                conn.settimeout(None)
                upstream.settimeout(None)
                t = threading.Thread(target=_pipe, args=(conn, upstream), daemon=True)
                t.start()
                _pipe(upstream, conn)
                t.join(timeout=1)
                try:
                    upstream.close()
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
                return

            # plain HTTP proxy request: absolute-form URI
            if "://" in target:
                u = urlsplit(target)
                host = u.hostname or ""
                port = u.port or (443 if u.scheme == "https" else 80)
                path = u.path or "/"
                if u.query:
                    path += "?" + u.query
                first = f"{method} {path} {parts[2] if len(parts) > 2 else 'HTTP/1.1'}"
                out_head = first.encode("latin-1") + b"\r\n" + b"\r\n".join(head.split(b"\r\n")[1:]) + b"\r\n\r\n"
                upstream = self._connect(host, port)
                if upstream is None:
                    conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    conn.close()
                    return
                upstream.sendall(out_head + rest)
                conn.settimeout(None)
                upstream.settimeout(None)
                t = threading.Thread(target=_pipe, args=(conn, upstream), daemon=True)
                t.start()
                _pipe(upstream, conn)
                t.join(timeout=1)
                upstream.close()
            conn.close()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass

    def _connect(self, host: str, port: int) -> socket.socket | None:
        ips = doh_resolve(host)
        for ip in ips:
            try:
                s = socket.create_connection((ip, port), timeout=8)
                return s
            except Exception:
                continue
        return None


def launch_args(proxy: DohProxy | None, extra: list[str] | None = None) -> list[str]:
    """Standard Chromium args that route traffic through the DoH proxy."""
    args = ["--disable-blink-features=AutomationControlled"]
    if proxy is not None:
        args.append(f"--proxy-server={proxy.url}")
        args.append("--proxy-bypass-list=<-loopback>")
    if extra:
        args.extend(extra)
    return args
