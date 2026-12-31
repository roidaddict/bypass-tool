"""Shared helpers for the link-unlock engine."""

from __future__ import annotations

import base64
import gzip
import re
import zlib
from urllib.parse import urljoin, urlparse

import requests

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)

_CHROME_HEADERS = {
    "sec-ch-ua": '"Chromium";v="139", "Not(A:Brand";v="24", "Google Chrome";v="139"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "upgrade-insecure-requests": "1",
}


def make_session(host: str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        **_CHROME_HEADERS,
    })
    if host:
        s.headers.update({"Origin": f"https://{host}", "Referer": f"https://{host}/"})
    return s


def normalize_url(url: str) -> str:
    url = (url or "").strip().strip('"').strip("'")
    if not url:
        return url
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    return url


def strip_www(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def wildcard_search(text: str, pattern: str) -> str | None:
    """Find the wildcard (*) capture in ``pattern`` inside ``text``."""
    regex = re.escape(pattern).replace(r"\*", "(.+?)")
    if pattern.endswith("*"):
        regex += "$"
    m = re.search(regex, text or "", re.M)
    return m.group(1) if m else None


def decode_resp(resp) -> str:
    """Decode a response body no matter how it arrived."""
    if resp is None:
        return ""
    text = getattr(resp, "text", None)
    if isinstance(text, str):
        return text
    content = getattr(resp, "content", b"") or b""
    headers = getattr(resp, "headers", {}) or {}
    enc = str(headers.get("Content-Encoding") or headers.get("content-encoding") or "").lower()
    try:
        if "gzip" in enc:
            return gzip.decompress(content).decode("utf-8", errors="ignore")
        if "deflate" in enc:
            return zlib.decompress(content).decode("utf-8", errors="ignore")
    except Exception:
        pass
    return content.decode("utf-8", errors="ignore")


def b64d(s: str) -> str:
    """Decode standard or URL-safe base64, tolerating missing padding."""
    s = (s or "").strip()
    if not s:
        return ""
    s += "=" * (-len(s) % 4)
    for fn in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return fn(s).decode("utf-8", errors="ignore")
        except Exception:
            continue
    return ""


def follow_redirect(url: str, session: requests.Session | None = None, timeout: int = 15) -> str:
    s = session or make_session(urlparse(url).hostname)
    try:
        r = s.get(url, timeout=timeout, allow_redirects=True)
        return r.url
    except Exception:
        try:
            r = s.head(url, timeout=timeout, allow_redirects=True)
            return r.url
        except Exception:
            return url


_URL_RE = re.compile(r"https?://[^\s\"'<>`\\)]+")

_SKIP_HOSTS = {
    "google.com", "www.google.com", "gstatic.com", "www.gstatic.com",
    "cloudflare.com", "challenges.cloudflare.com", "ajax.cloudflare.com",
    "jquery.com", "jsdelivr.net", "cdn.jsdelivr.net", "unpkg.com",
    "cdnjs.com", "cdnjs.cloudflare.com", "bootstrapcdn.com", "maxcdn.bootstrapcdn.com",
    "fontawesome.com", "fonts.googleapis.com", "fonts.gstatic.com",
    "facebook.com", "www.facebook.com", "twitter.com", "x.com",
    "googleapis.com", "www.googleapis.com", "googletagmanager.com",
    "google-analytics.com", "www.google-analytics.com",
    "discord.com", "discord.gg", "discordapp.com", "youtube.com", "www.youtube.com",
    "youtu.be", "tiktok.com", "www.tiktok.com", "instagram.com", "twitch.tv",
    "schema.org", "w3.org", "www.w3.org", "w3schools.com",
    "paypal.com", "stripe.com", "adservice.google.com", "doubleclick.net",
    "googlesyndication.com", "ads.twitter.com", "analytics.twitter.com",
    "taboola.com", "outbrain.com", "amazon-adsystem.com",
    "hotjar.com", "static.hotjar.com", "sentry.io", "browser.sentry-cdn.com",
    "rollbar.com", "cdn.rollbar.com", "newrelic.com", "js-agent.newrelic.com",
    "fontawesome.com", "kit.fontawesome.com", "code.jquery.com",
    "googlesyndication.com", "pagead2.googlesyndication.com",
}

_SKIP_HOST_SUFFIXES = (
    ".cloudflare.com", ".gstatic.com", ".googleapis.com", ".google-analytics.com",
    ".googletagmanager.com", ".doubleclick.net", ".jsdelivr.net", ".unpkg.com",
    ".hotjar.com", ".sentry.io", ".sentry-cdn.com", ".fontawesome.com",
)

_SKIP_PATHS = re.compile(
    r"\.(css|js|mjs|png|jpe?g|gif|svg|ico|woff2?|ttf|eot|map|webp|mp4|webm|xml|json)($|\?)"
    r"|/cdn-cgi/|/assets?/|/static/|/images?/|/img/|/fonts?/|/css/|/js/|/favicon",
    re.I,
)


def _skip_host(host: str) -> bool:
    h = strip_www(host)
    if not h:
        return True
    if h in _SKIP_HOSTS:
        return True
    return any(h.endswith(sfx) for sfx in _SKIP_HOST_SUFFIXES)


def extract_links(html: str, base: str | None = None) -> list[str]:
    out = []
    for link in _URL_RE.findall(html or ""):
        link = link.rstrip(".,;!")
        if base:
            link = urljoin(base, link)
        out.append(link)
    return out


def guess_destination(html: str, page_url: str) -> str | None:
    """Generic fallback: find the most plausible outbound destination URL in HTML."""
    host = strip_www(urlparse(page_url).hostname or "")

    # 1) explicit JS navigations / meta refresh / data attributes
    patterns = (
        r'(?:window\.)?location(?:\.href)?\s*=\s*["\'](https?://[^"\']+)',
        r'(?:window\.)?location\.replace\(\s*["\'](https?://[^"\']+)',
        r'window\.open\(\s*["\'](https?://[^"\']+)',
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
        r'(?:data-url|data-href|data-target|data-link|data-destination|data-redirect)=["\'](https?://[^"\']+)',
        r'(?:href|src)=["\'](https?://[^"\']+)["\'][^>]*id=["\'](?:link|getlink|theLink|dest)',
        r'id=["\'](?:link|getlink|theLink|dest)["\'][^>]*href=["\'](https?://[^"\']+)',
    )
    for pat in patterns:
        m = re.search(pat, html or "", re.I)
        if m:
            u = m.group(1)
            h = (urlparse(u).hostname or "").lower()
            if h and h != host and not _skip_host(h):
                return u

    # 2) base64 blobs decoded by the page (atob / buffer.from)
    for m in re.finditer(r'(?:atob|from\s*\(\s*["\']base64["\'])\s*\(\s*["\']([A-Za-z0-9+/=_-]{16,})["\']', html or ""):
        dec = b64d(m.group(1))
        if dec.startswith("http"):
            return dec

    # 3) first plausible outbound link
    for u in extract_links(html, page_url):
        p = urlparse(u)
        h = (p.hostname or "").lower()
        if not h or h == host or _skip_host(h):
            continue
        if _SKIP_PATHS.search(p.path):
            continue
        return u
    return None
