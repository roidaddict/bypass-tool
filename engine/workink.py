"""work.ink bypass (v2 page + protocol hybrid, legacy page fallback).

work.ink serves a SvelteKit page behind Cloudflare. The page opens an
encrypted WebSocket to ``wss://work.ink/_api/v2/wsReconnectable`` and the
destination only ever arrives there as an ``s_lkds {url}`` frame.

This adapter drives the real page in headed Chromium through the local DoH
proxy (so a Pi-hole / filtering DNS can't make the page think an adblocker is
on), observes + decodes the page's WebSocket, and tries the UI steps it can:

  * Cloudflare Turnstile gate on the page itself (clicked in the widget frame)
  * hCaptcha checkbox (clicked once; a visual puzzle cannot be automated)
  * legacy "Proceed To Destination" button

If a step is a hard gate (hCaptcha image puzzle, or an app-install offer that
only completes through the installed app's postback) the adapter raises a
RuntimeError that names the exact gate instead of pretending it succeeded.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from urllib.parse import urlparse

from .dohproxy import DohProxy

WORKINK_HOSTS = {"work.ink", "workink.net", "workink.me", "work.ink.net", "work-direct.ink"}

# ---------------------------------------------------------------------------
# v2 websocket framing (XOR-style stream cipher with rotating keystream)
# ---------------------------------------------------------------------------
_OUTER_KEY = "FOyWLycLAcw35PbZpwk8Q3N6ouw6PBQ2snZHMIDmXrUXoCUXv7XgOiVlrl9NMn2p"
_INNER_KEY = "FMEB197nMpP8ge1zElwAHAqufR3U7kZ4jIDqBPQzous0k5cUkjQ96994zIM0qSFd"


_BASE = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _b62(s: str) -> int:
    """Legacy work.ink base62 id decoder (pre-v2 links)."""
    v = _BASE.index(s[0])
    for c in s[1:]:
        v = 62 * v + _BASE.index(c)
    return v


def _dec_hex(hex_str: str, key: str) -> str | None:
    try:
        data = bytes.fromhex(hex_str)
    except Exception:
        return None
    if len(data) < 2:
        return None
    kb = [ord(c) & 255 for c in key]
    ce = data[0]
    out = bytearray()
    for i, b in enumerate(data[1:]):
        k = kb[(i * 2 + ce) % len(kb)]
        out.append((((b - (i % 8)) & 255) ^ k) & 255)
        ce = (ce * 19 + 29) % 256
    return out.decode("utf-8", "replace")


def decode_frame(raw) -> tuple[str | None, object]:
    """Decode one v2 WS frame -> (event type, inner payload)."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if not isinstance(raw, str):
        return None, None
    outer = _dec_hex(raw, _OUTER_KEY)
    if outer is None:
        return None, None
    try:
        frame = json.loads(outer)
    except Exception:
        return None, None
    inner_txt = _dec_hex(frame.get("payload"), _INNER_KEY) if isinstance(frame.get("payload"), str) else None
    try:
        inner = json.loads(inner_txt) if inner_txt is not None else None
    except Exception:
        inner = inner_txt
    return frame.get("type"), inner


# ---------------------------------------------------------------------------
# browser helpers
# ---------------------------------------------------------------------------

_CF_TITLES = ("just a moment", "just a second", "moment", "robot", "attention required")
_CONSENT_RE = re.compile(r"accept all|accept|agree|consent|allow all", re.I)
_CONSENT_SKIP = ("google", "chrome", "more options")


def _click_cloudflare(page, log) -> bool:
    """Click the Turnstile checkbox if a widget frame is on the page."""
    try:
        for fr in page.frames:
            if "challenges.cloudflare.com" not in (fr.url or ""):
                continue
            bb = fr.locator("body").bounding_box()
            if not bb or bb["width"] < 10 or bb.get("y", 0) > 900:
                continue
            x = bb["x"] + 30 + random.uniform(-2, 2)
            y = bb["y"] + bb["height"] / 2 + random.uniform(-2, 2)
            page.mouse.move(x - random.uniform(30, 60), y + random.uniform(4, 16))
            time.sleep(0.18)
            page.mouse.move(x, y, steps=8)
            time.sleep(0.14)
            page.mouse.click(x, y)
            return True
    except Exception:
        pass
    return False


def _click_consent(page) -> str | None:
    for fr in page.frames:
        try:
            loc = fr.get_by_role("button", name=_CONSENT_RE)
            for i in range(min(loc.count(), 8)):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    txt = (el.inner_text() or "").strip()
                    if any(s in txt.lower() for s in _CONSENT_SKIP):
                        continue
                    el.click(timeout=1200)
                    return txt[:30]
                except Exception:
                    pass
        except Exception:
            pass
    return None


def _try_hcaptcha(page, log, wait_s: float = 6.0) -> str:
    """Click the hCaptcha checkbox once and classify the outcome.

    Returns "passed", "puzzle", "absent" or "pending".
    """
    try:
        # the widget is lazy-rendered at the bottom of the scroll container
        page.evaluate(
            "(() => { const m = document.querySelector('main'); if (m) m.scrollTop = m.scrollHeight; })()"
        )
        time.sleep(0.8)
        page.evaluate(
            "(() => { const e = document.querySelector('#wk-hcaptcha-container, .h-captcha, #hcaptcha'); "
            "if (e) e.scrollIntoView({block:'center'}); })()"
        )
        time.sleep(1.5)
    except Exception:
        pass
    frame = None
    for fr in page.frames:
        if "hcaptcha" in (fr.url or "") and "frame=checkbox" in (fr.url or ""):
            frame = fr
            break
    if frame is None:
        for fr in page.frames:
            if "hcaptcha" in (fr.url or ""):
                frame = fr
                break
    if frame is None:
        return "absent"
    try:
        bb = frame.locator("body").bounding_box()
    except Exception:
        bb = None
    if not bb or bb["width"] < 10 or not (0 <= bb["y"] <= 900):
        return "absent"
    log(f"hCaptcha widget found at ({round(bb['x'])}, {round(bb['y'])})")
    try:
        x = bb["x"] + 28 + random.uniform(-2, 2)
        y = bb["y"] + bb["height"] / 2 + random.uniform(-2, 2)
        page.mouse.move(x - random.uniform(40, 70), y - random.uniform(6, 20))
        time.sleep(0.25)
        page.mouse.move(x, y, steps=8)
        time.sleep(0.25)
        page.mouse.click(x, y)
    except Exception:
        return "pending"

    deadline = time.time() + wait_s
    checked = False
    while time.time() < deadline:
        # token written into the widget's hidden textarea?
        try:
            token = page.evaluate(
                "(() => { const t = document.querySelector('textarea[name=h-captcha-response], textarea[name=g-recaptcha-response]'); return t ? t.value : ''; })()"
            )
        except Exception:
            token = ""
        if token:
            checked = True
        # visible challenge iframe?
        challenge_visible = False
        challenge_text = ""
        for fr in page.frames:
            if "hcaptcha" in (fr.url or "") and "frame=challenge" in (fr.url or ""):
                try:
                    b = fr.locator("body").bounding_box()
                    if b and b["width"] > 50 and 0 <= b.get("y", -1) <= 900:
                        challenge_visible = True
                        challenge_text = fr.evaluate("document.body.innerText.slice(0,80)").replace("\n", " ")
                        break
                except Exception:
                    pass
        if challenge_visible:
            log(f"hCaptcha image challenge shown: {challenge_text[:60]!r}")
            return "pending" if checked else "puzzle"
        if checked:
            return "passed"
        time.sleep(0.4)
    return "pending"


def _offer_gate_info(offers: dict) -> dict | None:
    """Describe an app-install style offer (the kind that can't be completed)."""
    if not isinstance(offers, dict) or not offers:
        return None
    best = None
    for oid, data in offers.items():
        if not isinstance(data, dict):
            continue
        cps = data.get("checkpoints") or []
        low = " ".join(str(c).lower() for c in cps)
        pub = data.get("publicTemplateData") or {}
        install_like = ("install" in low) or ("open the app" in low) or bool(pub.get("appName"))
        item = {
            "id": oid,
            "title": data.get("title") or "",
            "advertiser": pub.get("advertiserName") or "",
            "app": pub.get("appName") or "",
            "checkpoints": cps,
            "install_like": install_like,
        }
        if install_like:
            return item
        best = best or item
    return best


def _fmt_offer_gate(info: dict) -> str:
    cps = " / ".join(str(c) for c in (info.get("checkpoints") or []))
    who = info.get("advertiser") or ""
    app = info.get("app") or info.get("title") or ""
    label = f'"{app}"' if app else ""
    extra = f"{who}; " if who else ""
    if info.get("install_like"):
        return (
            f"blocked by app-install offer {info.get('id')} {label} ({extra}checkpoints: {cps}) - "
            "it only completes through the installed app's postback, so there is no browser-only path"
        )
    return f"blocked by offer {info.get('id')} {label} ({extra}checkpoints: {cps})"


# ---------------------------------------------------------------------------
# main bypass
# ---------------------------------------------------------------------------

def bypass(url: str, log=lambda m: None) -> str:
    try:
        from patchright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("patchright is not installed (run: pip install -r requirements.txt)") from exc

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in WORKINK_HOSTS:
        raise RuntimeError(f"work.ink: not a work.ink link ({host})")

    proxy = DohProxy().start()
    state = {
        "t0": time.time(),
        "ws": None,
        "seen": set(),
        "lkif": None,
        "mntd": None,
        "ofst": None,
        "dest": None,
        "frames": 0,
        "last_sent": None,
    }
    log_f = log

    def on_ws(ws):
        if "work.ink/_api/v2" not in (ws.url or "") or state["ws"] is not None:
            return
        state["ws"] = ws.url
        log_f(f"ws connected ({round(time.time() - state['t0'], 1)}s)")

        def on_sent(payload):
            t, inner = decode_frame(payload)
            if t and t not in ("c_ping", "c_monocle", "c_env_check"):
                state["last_sent"] = t
                log_f(f">> {t} {json.dumps(inner, ensure_ascii=False)[:140]}")

        def on_recv(payload):
            t, inner = decode_frame(payload)
            if not t:
                return
            state["frames"] += 1
            state["seen"].add(t)
            if t == "s_lkif":
                state["lkif"] = inner if isinstance(inner, dict) else None
                info = state["lkif"] or {}
                log_f(
                    "link info: socials={} offers={} needed={} hcaptcha={} turnstile={} skippable={}".format(
                        [s.get("type") for s in (info.get("socials") or [])],
                        info.get("monetizations"),
                        info.get("monetizationsNeeded"),
                        bool(info.get("requireHcaptcha")),
                        bool(info.get("requireTurnstile")),
                        info.get("offersSkippable"),
                    )
                )
            elif t == "s_mntd":
                state["mntd"] = inner if isinstance(inner, dict) else {}
                names = []
                for k, v in (state["mntd"] or {}).items():
                    if isinstance(v, dict):
                        names.append(f"{k}:{v.get('title', '?')}")
                log_f(f"monetization data: {', '.join(names) or 'none'}")
            elif t == "s_ofst":
                state["ofst"] = inner if isinstance(inner, dict) else {}
                log_f(f"offers state: {json.dumps(state['ofst'], ensure_ascii=False)[:120]}")
            elif t == "s_lkds":
                u = inner.get("url") if isinstance(inner, dict) else None
                if not u and isinstance(inner, str):
                    u = inner
                if u:
                    state["dest"] = u
                    log_f("destination frame received (s_lkds)")
            elif t in ("s_rdcc", "s_prxd", "s_errx", "s_mcrq", "s_cprt", "s_hcok", "s_sthc", "s_ofur", "s_mnup"):
                log_f(f"<< {t} {json.dumps(inner, ensure_ascii=False)[:140]}")

        ws.on("framesent", on_sent)
        ws.on("framereceived", on_recv)

    def is_external(u: str) -> bool:
        try:
            pu = urlparse(u)
        except Exception:
            return False
        if pu.scheme not in ("http", "https"):
            return False
        h = (pu.hostname or "").lower()
        if not h:
            return False
        if h in WORKINK_HOSTS or h.endswith(".work.ink") or h.endswith(".workink.net"):
            return False
        if any(x in h for x in ("cloudflare", "hcaptcha", "recaptcha", "stripe", "google", "gstatic",
                                "doubleclick", "youtube", "discord", "fonts", "sentry")):
            return False
        return True

    def on_new_page(p):
        try:
            u = p.url
            log_f(f"new page/popup: {u[:110]}")
            if is_external(u) and not state["dest"]:
                state["dest"] = u
            p.on("framenavigated", lambda f: _nav(f))
        except Exception:
            pass

    def _nav(frame):
        try:
            if frame == frame.page.main_frame:
                u = frame.url
                if is_external(u) and not state["dest"]:
                    state["dest"] = u
                    log_f(f"external navigation: {u[:110]}")
        except Exception:
            pass

    gates: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled", f"--proxy-server={proxy.url}"],
            )
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 960},
                locale="en-US",
                timezone_id="America/New_York",
            )
            page = ctx.new_page()
            page.on("websocket", on_ws)
            ctx.on("page", on_new_page)
            page.on("framenavigated", lambda f: _nav(f))
            try:
                page.goto(url, wait_until="commit", timeout=30000)
            except Exception as exc:
                log_f(f"goto: {str(exc)[:90]}")

            # ---- phase 1: pass Cloudflare, get the page running / WS open ----
            last_cf = 0.0
            last_consent = 0.0
            cf_attempts = 0
            phase1_deadline = time.time() + 42
            while time.time() < phase1_deadline and state["ws"] is None and state["dest"] is None:
                try:
                    title = page.title()
                except Exception:
                    title = ""
                now = time.time()
                low_title = (title or "").lower()
                if any(x in low_title for x in _CF_TITLES) and now - last_cf > 2.2:
                    if _click_cloudflare(page, log_f):
                        last_cf = now
                        cf_attempts += 1
                if now - last_consent > 2.5:
                    c = _click_consent(page)
                    if c:
                        last_consent = now
                        log_f(f"consent clicked: {c!r}")
                time.sleep(0.6)
            if state["dest"]:
                browser.close()
                return state["dest"]

            if state["ws"] is None:
                # legacy (pre-v2) page: it has no websocket, just an access button
                log_f("no v2 websocket; checking legacy page controls")
                clicked_access = False
                legacy_deadline = time.time() + 16
                while time.time() < legacy_deadline and state["dest"] is None:
                    now = time.time()
                    if now - last_consent > 2.5:
                        c = _click_consent(page)
                        if c:
                            last_consent = now
                    try:
                        if not clicked_access:
                            btn = page.locator(".accessBtn").first
                            if btn.count() and btn.is_visible():
                                txt = (btn.inner_text() or "").strip()
                                btn.click(timeout=2500)
                                clicked_access = True
                                log_f(f"clicked legacy access button ({txt[:40]!r})")
                    except Exception:
                        pass
                    if clicked_access and time.time() > last_consent + 3:
                        try:
                            body = page.inner_text("body")[:600]
                        except Exception:
                            body = ""
                        if "Log in to use Work.ink Premium" in body or "skip ads" in body:
                            browser.close()
                            raise RuntimeError(
                                "work.ink: legacy page only offers a Work.ink Premium sign-in to skip its ads; "
                                "no browser-only destination path"
                            )
                    if len(ctx.pages) > 1 or is_external(page.url):
                        break
                    time.sleep(0.7)
                if state["dest"]:
                    browser.close()
                    return state["dest"]
                browser.close()
                if cf_attempts == 0:
                    raise RuntimeError("work.ink: page did not open a websocket (Cloudflare challenge not passed?)")
                raise RuntimeError("work.ink: no destination exposed (legacy page without unlock path)")

            # ---- phase 2: let the link info / offers arrive ----
            t_ws = time.time()
            last_consent = 0.0
            while time.time() - t_ws < 32 and state["dest"] is None:
                if time.time() - last_consent > 3.0:
                    c = _click_consent(page)
                    if c:
                        last_consent = time.time()
                if state["lkif"] is not None and (state["ofst"] is not None or state["seen"] & {"s_ofst"}):
                    break
                time.sleep(0.5)

            if state["dest"]:
                browser.close()
                return state["dest"]

            info = state["lkif"] or {}

            # ---- phase 3: attempt the UI steps we can actually do ----
            hc_result = "absent"
            if info.get("requireHcaptcha", True):
                time.sleep(1.0)
                hc_result = _try_hcaptcha(page, log_f, wait_s=6.0)
                log_f(f"hCaptcha attempt: {hc_result}")
                if hc_result == "puzzle":
                    gates.append("hCaptcha image challenge (clicking the checkbox triggers a visual puzzle)")

            # give the server a moment to respond to any hcaptcha token
            t_wait = time.time() + (6 if hc_result == "passed" else 2)
            while time.time() < t_wait and state["dest"] is None:
                time.sleep(0.5)
            if state["dest"]:
                browser.close()
                return state["dest"]

            # offer gate analysis (the usual wall on v2 links)
            offer = _offer_gate_info(state["mntd"] or {})
            if offer is not None:
                gates.append(_fmt_offer_gate(offer))

            # a little more patience in case the server unlocks by itself
            wait_to = time.time() + 6
            while time.time() < wait_to and state["dest"] is None:
                time.sleep(0.5)

            browser.close()

            if state["dest"]:
                return state["dest"]
            if gates:
                raise RuntimeError("work.ink: " + "; ".join(gates))
            if state["frames"] == 0:
                raise RuntimeError("work.ink: websocket opened but no frames arrived (Turnstile rejected?)")
            socials = [s.get("type") for s in (info.get("socials") or [])]
            if socials:
                raise RuntimeError(
                    f"work.ink: social steps required ({', '.join(str(s) for s in socials)}) and destination was never sent"
                )
            raise RuntimeError("work.ink: timed out waiting for destination frame (s_lkds)")
    finally:
        try:
            proxy.stop()
        except Exception:
            pass
