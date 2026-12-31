"""Host router: pick the right adapter for a protected link."""

from __future__ import annotations

import time
from urllib.parse import urlparse

from . import linkvertise, lootlabs, pastes, shorteners, social, workink
from .util import guess_destination, make_session, normalize_url, strip_www

DEAD_HOSTS = {"mendationforc.info", "booo.st", "cety.io"}


def detect_service(url: str) -> str:
    host = strip_www((urlparse(normalize_url(url)).hostname or "").lower())
    if host in lootlabs.LOOT_HOSTS:
        return "lootlabs"
    if host in workink.WORKINK_HOSTS:
        return "work.ink"
    if host in linkvertise.LINKVERTISE_HOSTS:
        return "linkvertise"
    if host in shorteners.BOOST_HOSTS:
        return "boost.ink"
    if host in social.SOCIAL_HOSTS or host in social.GENERIC_SOCIAL_HOSTS:
        return host
    if host in pastes.PASTE_HOSTS:
        return "paste"
    if host in shorteners.SHORTENER_HOSTS:
        return "shortener"
    return "generic"


def _generic(url: str, log) -> str:
    host = urlparse(url).hostname or ""
    s = make_session(host)
    r = s.get(url, timeout=20, allow_redirects=True)
    if r.url and r.url.rstrip("/") != url.rstrip("/"):
        return r.url
    dest = guess_destination(r.text, str(r.url))
    if dest:
        return dest
    raise RuntimeError(f"{host}: no destination found (unsupported gate or dead link)")


def route_with_service(url: str, log=lambda m: None) -> tuple[str, str]:
    url = normalize_url(url)
    parsed = urlparse(url)
    host = strip_www((parsed.hostname or "").lower())
    if not host:
        raise ValueError("invalid url")
    bare = host

    if bare in DEAD_HOSTS or host in DEAD_HOSTS:
        raise RuntimeError(f"{host} is dead/unreachable")

    service = detect_service(url)

    if bare in lootlabs.LOOT_HOSTS or host in lootlabs.LOOT_HOSTS:
        return lootlabs.bypass(url, log), "lootlabs"
    if bare in workink.WORKINK_HOSTS or host in workink.WORKINK_HOSTS:
        return workink.bypass(url, log), "work.ink"
    if bare in linkvertise.LINKVERTISE_HOSTS or host in linkvertise.LINKVERTISE_HOSTS:
        return linkvertise.bypass(url, log), "linkvertise"
    if bare in shorteners.BOOST_HOSTS or host in shorteners.BOOST_HOSTS:
        return shorteners.bypass_boost(url, log), "boost.ink"

    for table in (social.SOCIAL_HOSTS, pastes.PASTE_HOSTS):
        if host in table:
            return table[host](url, log), service
        if bare in table:
            return table[bare](url, log), service

    if host in social.GENERIC_SOCIAL_HOSTS or bare in social.GENERIC_SOCIAL_HOSTS:
        return social.bypass_generic_social(url, log), service

    if bare in shorteners.SHORTENER_HOSTS:
        return shorteners.bypass(url, log), "shortener"

    return _generic(url, log), "generic"


def route(url: str, log=lambda m: None) -> str:
    dest, _ = route_with_service(url, log)
    return dest


def run(url: str, log=lambda m: None) -> dict:
    """Run a bypass and return a structured result."""
    url = normalize_url(url)
    logs: list[str] = []
    t0 = time.time()
    service = detect_service(url)

    def _log(msg):
        logs.append(str(msg))
        try:
            log(msg)
        except Exception:
            pass

    try:
        dest, service = route_with_service(url, _log)
        return {
            "ok": True,
            "url": url,
            "service": service,
            "destination": dest,
            "ms": int((time.time() - t0) * 1000),
            "log": logs,
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": url,
            "service": service,
            "error": str(exc)[:400],
            "ms": int((time.time() - t0) * 1000),
            "log": logs,
        }
