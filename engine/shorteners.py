"""URL shorteners and simple countdown interstitials."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .util import b64d, follow_redirect, guess_destination, make_session

SHORTENER_HOSTS = {
    "bit.ly", "bitly.com", "cl.gy", "goo.gl", "is.gd", "rebrand.ly",
    "rkns.link", "shorter.me", "t.co", "t.ly", "tiny.cc", "tinylink.onl",
    "tinyurl.com", "v.gd", "cutt.ly", "cutt.us", "rb.gy", "shorturl.at",
    "mboost.me", "bst.gg", "booo.st", "ow.ly", "buff.ly", "bl.ink",
    "short.io", "shrtco.de", "9qr.de", "s.id", "x.gd", "clck.ru",
    "rotf.lol", "linkunlock.com", "loot-link.org", "linkvertise.link",
}

BOOST_HOSTS = {"boost.ink", "bst.gg", "booo.st", "boostink.gg"}


def bypass(url, log=lambda m: None):
    dest = follow_redirect(url)
    if dest and dest.rstrip("/") != url.rstrip("/"):
        return dest
    s = make_session(urlparse(url).hostname)
    r = s.get(url, timeout=15, allow_redirects=True)
    if r.url != url:
        return r.url
    html = r.text
    m = re.search(r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)', html, re.I)
    if m:
        return m.group(1)
    m = re.search(r'window\.location(?:\.href)?\s*=\s*["\'](https?://[^"\']+)', html)
    if m:
        return m.group(1)
    dest = guess_destination(html, url)
    if dest:
        return dest
    raise RuntimeError("shortener: no redirect found")


def bypass_boost(url, log=lambda m: None):
    host = urlparse(url).hostname or "boost.ink"
    s = make_session(host)
    r = s.get(url, timeout=15)
    for pat in (
        r'bufpsvdhmjybvgfncqfa="([^"]+)"',
        r'kekw\s*=\s*["\']([^"\']+)',
        r'atob\(["\']([A-Za-z0-9+/=_-]{20,})["\']\)',
        r'data-dest=["\']([A-Za-z0-9+/=_-]{20,})',
    ):
        m = re.search(pat, r.text)
        if m:
            dec = b64d(m.group(1))
            if dec.startswith("http"):
                return dec
            if m.group(1).startswith("http"):
                return m.group(1)
    if r.url != url:
        return r.url
    dest = guess_destination(r.text, url)
    if dest:
        return dest
    raise RuntimeError("boost.ink: no destination found")
