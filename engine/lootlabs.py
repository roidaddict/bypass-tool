"""LootLabs / AdMaven / Lootlinks bypass.

Flow: session uuid -> CDN params -> /tc task config -> websocket result.
The "Confirm you are human" task is a Cloudflare Turnstile minted in a real
(non-headless) Chromium via patchright, or solved through CapSolver when
CAPSOLVER_KEY is set in the environment.

Ported/adapted from the open-source shadows_v2 flow.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import math
import os
import random
import re
import threading
import time
from urllib.parse import parse_qs, unquote, urlparse

import websocket
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .util import DEFAULT_UA, b64d, decode_resp, make_session, wildcard_search

LOOT_HOSTS = {
    "lootlabs.gg", "links.lootlabs.gg", "explore.lootlabs.gg",
    "lootlinks.co", "lootlinks.com", "loot-links.com", "loot-link.com",
    "lootlink.org", "linksloot.net", "lootdest.com", "lootdest.info",
    "lootdest.org", "links-loot.com", "lootlabs.com", "lootlink.io",
    "loot-reward.com", "ultra-links.net", "lootboost.net", "fast-links.org",
    "lootlinks.net", "loot-links.net", "lootlink.cc",
}


# --------------------------------------------------------------------------
# fast path: links carrying ?cc=<base64 json> (loot-reward.com style)
# --------------------------------------------------------------------------

def _b64_any(s: str) -> bytes:
    s = unquote(s).strip()
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s)
    except Exception:
        return base64.b64decode(s)


def decode_cc(cc: str) -> dict:
    first = _b64_any(cc).decode("utf-8", errors="strict")
    if first.lstrip().startswith(("{", "[")):
        return json.loads(first)
    second = _b64_any(first).decode("utf-8", errors="strict")
    return json.loads(second)


def fast_cc_bypass(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    if "cc" not in q:
        return None
    try:
        data = decode_cc(q["cc"][0])
    except Exception:
        return None
    if isinstance(data, dict):
        for key in ("link", "url", "destination"):
            val = data.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val
    return None


# --------------------------------------------------------------------------
# bot-detection payload + query helpers
# --------------------------------------------------------------------------

def _fract(r6, n1):
    n_ = 43758.5453 * math.sin(12.9898 * r6 + 78.233 * n1)
    return n_ - math.floor(n_)


def solve_webgl_nonce(uuid_str: str) -> int:
    y6 = int(uuid_str.replace("-", "")[:8], 16) / 4294967295.0
    for nonce in range(100000):
        o4 = _fract(y6, nonce)
        o4 = _fract(o4, nonce + 1)
        o4 = _fract(o4, nonce + 2)
        if o4 < 0.001:
            return nonce
    return 99999


def transform_uuid(uuid_str: str) -> str:
    m = re.findall(r"[A-Z]", uuid_str)
    key_str = "".join(m[:4]) if m else "KEY1"
    kb = key_str.encode()
    return base64.b64encode(bytes(b ^ kb[i % len(kb)] for i, b in enumerate(uuid_str.encode()))).decode()


def make_botd(session_uuid: str) -> str:
    nonce = solve_webgl_nonce(session_uuid)
    botd = {
        "bot": False,
        "timestamp": int(time.time() * 1000),
        "webGLSolution": {
            "uuid": session_uuid,
            "nonce": nonce,
            "time": int(nonce * random.uniform(1.15, 1.4) + random.randint(20, 80)),
        },
    }
    aes_key = hashlib.sha256(transform_uuid(session_uuid).encode()).digest()
    iv = os.urandom(12)
    ct = AESGCM(aes_key).encrypt(iv, json.dumps(botd, separators=(",", ":")).encode(), None)
    botd["encrypted"] = base64.b64encode(iv + ct).decode()
    return json.dumps(botd, separators=(",", ":"))


def decrypt_data(encoded: str, key_length: int = 5) -> str:
    try:
        raw = base64.b64decode(encoded)
        key, blob = raw[:key_length], raw[key_length:]
        return bytes(b ^ key[i % key_length] for i, b in enumerate(blob)).decode().strip()
    except Exception:
        return (encoded or "").strip()


def get_cdn_tid(content: str):
    cdn = wildcard_search(content or "", "p['CDN_DOMAIN'] = '*'")
    tid = wildcard_search(content or "", "p['TID'] = *")
    key = wildcard_search(content or "", 'p["KEY"] = "*"')
    if not (cdn and tid and key):
        m1 = re.search(r"p\['CDN_DOMAIN'\]\s*=\s*'([^']*)'", content or "")
        m2 = re.search(r"p\['TID'\]\s*=\s*(\d+)", content or "")
        m3 = re.search(r"p\['KEY'\]\s*=\s*\"([^\"]*)\"", content or "")
        cdn, tid, key = (m1 and m1.group(1)), (m2 and m2.group(1)), (m3 and m3.group(1))
    if cdn and tid and key:
        return cdn.strip(), str(tid).strip().rstrip(";").strip(), key.strip()
    return None, None, None


def get_p_vars(content: str) -> dict:
    pvars = {}
    for m in re.finditer(r"p\['(\w+)'\]\s*=\s*([^\n;]+)", content or ""):
        k, v = m.group(1), m.group(2).strip().rstrip(";").strip()
        if (v.startswith("'") and v.endswith("'")) or (v.startswith('"') and v.endswith('"')):
            v = v[1:-1]
        pvars[k] = v
    return pvars


def get_parameters(raw: str) -> dict:
    text = (raw or "").strip()
    try:
        data = json.loads("[" + text[1:-2] + "]")
    except Exception:
        if text.endswith(";"):
            text = text[:-1]
        text = text.replace("false", "False").replace("true", "True").replace("null", "None")
        data = ast.literal_eval(text)
    return {
        "websocket_domain": data[9],
        "websocket_backup": data[10],
        "websocket_bckup2": data[11],
        "tc_domain": data[29],
        "allow_unlocker": data[30],
    }


def _as_bool(v, default=True):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.lower() in ("1", "true")
    return bool(v)


def _fire(fn, *a, **kw):
    threading.Thread(target=lambda: _silent(fn, *a, **kw), daemon=True).start()


def _silent(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except Exception:
        pass


def _get(session, url, **kw):
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    kw.setdefault("timeout", 6)
    try:
        return session.get(url, **kw)
    except Exception:
        return None


def _post(session, url, **kw):
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    kw.setdefault("timeout", 6)
    try:
        return session.post(url, **kw)
    except Exception:
        return None


def _beacon_post(session, url):
    if not url:
        return
    if url.startswith("//"):
        url = "https:" + url
    try:
        session.post(url, data=b"", headers={"Content-Type": "text/plain;charset=UTF-8"}, timeout=4)
    except Exception:
        pass


def _parse_r_payload(msg):
    if not isinstance(msg, str) or not msg.startswith("r:"):
        return None
    payload = "".join(ch for ch in msg[2:].strip() if 32 <= ord(ch) <= 126)
    if payload.startswith("http"):
        return payload
    dec = decrypt_data(payload)
    if dec.startswith("http"):
        return dec
    return None


def ws_wait_result(session, server, task, p_key, tid, session_id, page_origin, done, tleft=90):
    urid = str(task.get("urid", ""))
    cat = str(task.get("task_id", 0))
    try:
        shard = int(urid[-5:]) % 3
    except Exception:
        shard = 0
    origin = page_origin if str(page_origin).startswith("http") else f"https://{page_origin}"
    ws_url = (
        f"wss://{shard}.{server}/c?uid={urid}&cat={cat}&key={p_key}"
        f"&session_id={session_id}&is_loot=1&tid={tid}"
    )
    ws = None
    stop = threading.Event()
    try:
        ws = websocket.create_connection(
            ws_url, timeout=8,
            header=[
                f"User-Agent: {session.headers.get('User-Agent', DEFAULT_UA)}",
                "Accept-Language: en-US,en;q=0.9",
                "Cache-Control: no-cache",
                "Pragma: no-cache",
                "Origin: " + origin,
            ],
        )
        ws.settimeout(0.5)

        def _ping():
            while not stop.wait(10):
                try:
                    ws.send("0")
                except Exception:
                    return

        threading.Thread(target=_ping, daemon=True).start()
        deadline = time.time() + max(int(tleft), 10)
        while time.time() < deadline and not done.get("result"):
            try:
                msg = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            except Exception:
                break
            if isinstance(msg, bytes):
                try:
                    msg = msg.decode()
                except Exception:
                    continue
            if msg == "Refresh Page":
                break
            res = _parse_r_payload(msg)
            if res:
                done["result"] = res
                return
    except Exception:
        return
    finally:
        stop.set()
        if ws:
            try:
                ws.close()
            except Exception:
                pass


# --------------------------------------------------------------------------
# Turnstile minting
# --------------------------------------------------------------------------

_lock = threading.Lock()


def _mint_via_capsolver(cap_url, sitekey, timeout):
    """Turnstile tokens aren't IP-bound, so an external solve works on IPs
    where Cloudflare refuses the widget outright."""
    import requests as rq

    key = os.environ.get("CAPSOLVER_KEY")
    if not key:
        return None
    try:
        r = rq.post("https://api.capsolver.com/createTask", json={
            "clientKey": key,
            "task": {
                "type": "AntiTurnstileTaskProxyLess",
                "websiteURL": cap_url,
                "websiteKey": sitekey,
                "metadata": {"action": "managed"},
            },
        }, timeout=15).json()
        tid_ = r.get("taskId")
        if not tid_:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(2.5)
            res = rq.post("https://api.capsolver.com/getTaskResult",
                          json={"clientKey": key, "taskId": tid_}, timeout=15).json()
            if res.get("status") == "ready":
                return (res.get("solution") or {}).get("token")
            if res.get("status") not in (None, "idle", "processing"):
                return None
    except Exception:
        return None
    return None


def _read_turnstile_token(page, cap_url=None):
    """Poll every place a Turnstile token can land, including the widget API."""
    try:
        token = page.evaluate(
            """() => {
                const inp = document.querySelector('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]');
                if (inp && inp.value) return inp.value;
                if (window.TOKEN) return window.TOKEN;
                try {
                    if (window.turnstile && typeof window.turnstile.getResponse === 'function') {
                        const r = window.turnstile.getResponse();
                        if (r) return r;
                    }
                } catch (e) {}
                if (window.turnstile && window.turnstile._widgets) {
                    for (const k in window.turnstile._widgets) {
                        const w = window.turnstile._widgets[k];
                        if (w && w.response) return w.response;
                    }
                }
                const ta = document.querySelector('textarea[name="cf-turnstile-response"], [name="cf-turnstile-response"]');
                if (ta && ta.value) return ta.value;
                return null;
            }"""
        )
        return token
    except Exception:
        return None


def _visible_widget_box(page):
    """Return the bounding box of the rendered Turnstile iframe, if visible."""
    try:
        for el in page.query_selector_all("iframe"):
            src = el.get_attribute("src") or ""
            if "challenges.cloudflare.com" not in src:
                continue
            box = el.bounding_box()
            if box and box.get("width", 0) >= 100 and box.get("height", 0) >= 40:
                return box
    except Exception:
        pass
    return None


def mint_turnstile(cap_url: str, timeout: int = 60, session=None) -> str | None:
    """Return a valid Turnstile token for the challenge at ``cap_url``."""
    timeout = int(os.environ.get("TURNSTILE_TIMEOUT", timeout))

    # 1) external solver when configured
    if os.environ.get("CAPSOLVER_KEY"):
        try:
            html = (session or make_session("challenges.cloudflare.com")).get(cap_url, timeout=10).text
            m = re.search(r'sitekey="(0x[0-9a-zA-Z_-]+)"', html) \
                or re.search(r'sitekey\s*[:=]\s*["\'](0x[0-9a-zA-Z_-]+)', html)
            sitekey = m.group(1) if m else None
        except Exception:
            sitekey = None
        if sitekey:
            tok = _mint_via_capsolver(cap_url, sitekey, timeout)
            if tok:
                return tok

    # 2) real headed Chromium via patchright (headless gets flagged)
    try:
        from patchright.sync_api import sync_playwright
    except Exception as exc:
        raise RuntimeError(
            "patchright is not installed. Run: pip install -r requirements.txt "
            "and: patchright install chromium"
        ) from exc

    headless = os.environ.get("TURNSTILE_HEADLESS", "0") in ("1", "true", "yes")
    # brunhild.challenges.cloudflare.com is published AAAA-only; some networks
    # have no IPv6 route, so point it at the equivalent Cloudflare IPv4 edge.
    launch_args = [
        "--host-resolver-rules=MAP brunhild.challenges.cloudflare.com 104.18.16.146",
    ]
    with _lock:
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.launch(headless=headless, args=launch_args)
            try:
                ctx = browser.new_context(
                    viewport={"width": 800, "height": 700},
                    locale="en-US",
                    timezone_id="America/New_York",
                )
                page = ctx.new_page()
                try:
                    page.goto(cap_url, wait_until="domcontentloaded", timeout=30000)
                    deadline = time.time() + timeout
                    last_click = 0.0
                    while time.time() < deadline:
                        token = _read_turnstile_token(page, cap_url)
                        if token:
                            return token
                        now = time.time()
                        box = _visible_widget_box(page)
                        if box and now - last_click >= 3.5:
                            # interactive checkbox sits ~30px from the left edge
                            try:
                                x = box["x"] + 30 + random.uniform(-2, 2)
                                y = box["y"] + box["height"] / 2 + random.uniform(-2, 2)
                                page.mouse.move(x - random.uniform(45, 85), y - random.uniform(12, 35))
                                page.wait_for_timeout(180)
                                page.mouse.move(x, y, steps=12)
                                page.wait_for_timeout(120)
                                page.mouse.click(x, y)
                            except Exception:
                                pass
                            last_click = now
                        page.wait_for_timeout(1000)
                    return None
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
        finally:
            try:
                pw.stop()
            except Exception:
                pass


# --------------------------------------------------------------------------
# main bypass
# --------------------------------------------------------------------------

def bypass(url: str, log=lambda m: None) -> str:
    fast = fast_cc_bypass(url)
    if fast:
        log("decoded cc payload")
        return fast

    hostname = urlparse(url).hostname or "loot-link.com"
    session = make_session(hostname)
    session.headers.update({
        "Accept-Encoding": "gzip, deflate",
        "Sec-CH-UA": '"Chromium";v="139", "Not:A-Brand";v="24", "Google Chrome";v="139"',
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Platform": '"Windows"',
    })
    origin = f"https://{hostname}"
    try:
        initial = session.get(url, headers={"Origin": origin}, timeout=15)
    except Exception as exc:
        raise RuntimeError(f"lootlabs: page fetch failed ({exc})") from exc
    if initial.status_code >= 400 and not initial.text:
        raise RuntimeError(f"lootlabs: HTTP {initial.status_code}")

    sess_uuid = wildcard_search(initial.text, "<script>document.session = '*'</script>")
    if not sess_uuid:
        m = re.search(r"document\.session\s*=\s*['\"]([^'\"]+)['\"]", initial.text)
        sess_uuid = m.group(1) if m else None
    if not sess_uuid:
        # maybe it's a plain landing page / already a destination
        from .util import guess_destination
        dest = guess_destination(initial.text, str(initial.url))
        if dest:
            log("no session gate found, using page destination")
            return dest
        raise RuntimeError("lootlabs: session uuid not found")
    log(f"session ok ({sess_uuid[:8]}...)")
    _fire(_post, session, f"{origin}/verify", data=json.dumps({"session": sess_uuid}),
          headers={"Content-Type": "text/plain;charset=UTF-8", "Origin": origin}, timeout=6)

    cdn, tid, key = get_cdn_tid(initial.text)
    if not all([cdn, tid, key]):
        raise RuntimeError("lootlabs: cdn/tid/key missing")
    pvars = get_p_vars(initial.text)
    params_resp = session.get(
        f"https://{cdn}/?tid={tid}&params_only=1",
        headers={"Origin": origin}, timeout=10,
    )
    params = get_parameters(decode_resp(params_resp))

    mess_session = str(random.randint(1, 9)) + "".join(str(random.randint(0, 9)) for _ in range(16)) + str(random.randint(0, 9))
    tcdata = {
        "tid": int(tid), "bl": [18, 2, 33, 7, 21, 49], "session": mess_session,
        "max_tasks": 1, "design_id": 135, "cur_url": url, "doc_ref": "", "tier_id": "0",
        "num_of_tasks": "1", "is_loot": True, "rkey": key,
        "cookie_id": str(random.randint(100000000, 999999999)),
        "botd": make_botd(sess_uuid), "botds": sess_uuid,
        "offer": pvars.get("OFFER", "0"), "ver": pvars.get("WIDGET_VERSION") or "v1",
        "tasks_timer": pvars.get("TASKS_TIMER") or "-1",
        "test_unlocker_app": int(pvars.get("TEST_UNLOCKER_APP", -1) or -1),
        "allow_unlocker": _as_bool(params.get("allow_unlocker"), True),
        "show_unlocker": _as_bool(pvars.get("SHOW_UNLOCKER"), True),
        "desktop_design": 1 if pvars.get("DESKTOP_DESIGN") in ("1", "true") else 0,
        "unlocker_only": int(pvars.get("UNLOCKER_ONLY", "0") or 0),
        "additional_info": {}, "taboola_user_sync": "0",
    }
    syncer = params.get("tc_domain") or "nerventualken.com"
    saved = dict(session.headers)
    try:
        session.headers.clear()
        session.headers.update({
            "User-Agent": saved.get("User-Agent", DEFAULT_UA), "Accept": "*/*",
            "Content-Type": "application/json", "Origin": origin, "Referer": f"{origin}/",
            "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "cross-site",
        })
        rawr = session.post(f"https://{syncer}/tc", json=tcdata, timeout=15)
    finally:
        session.headers.clear()
        session.headers.update(saved)
    if rawr.status_code != 200:
        raise RuntimeError(f"lootlabs: tc status {rawr.status_code}")
    tcp_list = json.loads(decode_resp(rawr))
    if not isinstance(tcp_list, list):
        tcp_list = [tcp_list]
    if not tcp_list:
        raise RuntimeError("lootlabs: empty task config")

    cap = next((i for i in tcp_list if i.get("title") == "Confirm you are human" or str(i.get("task_id")) == "41"), None)
    bind = cap or tcp_list[0]
    urid = bind.get("urid")
    task_id = bind.get("task_id", 0)
    if not urid:
        raise RuntimeError("lootlabs: no urid in task config")
    log(f"task urid={urid} task={task_id}")

    ws_session = bind.get("session_id") or "undefined"
    ws_domain = params.get("websocket_domain") or "onsultingco.com"
    for idx, item in enumerate(tcp_list):
        _fire(_get, session,
              f"https://enaightdecipie.com/?event=task_clicked&session_id={item.get('task_id')}&info={idx + 1}")

    done = {"result": None}
    t = threading.Thread(target=ws_wait_result,
                         args=(session, ws_domain, bind, key, tid, ws_session, origin, done),
                         kwargs={"tleft": 90}, daemon=True)
    t.start()

    try:
        shard = int(str(urid)[-5:]) % 3
    except Exception:
        shard = 0
    _fire(_beacon_post, session, f"https://{shard}.{ws_domain}/st?uid={urid}&cat={task_id}")
    ap = bind.get("action_pixel_url") or tcp_list[0].get("action_pixel_url")
    if ap:
        _fire(_get, session, ap)
    _fire(_get, session, f"https://{syncer}/td?ac=auto_complete&urid={urid}&cat={task_id}&tid={tid}")

    if cap:
        cap_url = cap.get("ad_url") or f"https://{syncer}/captcha?urid={urid}"
        if not str(cap_url).startswith("http"):
            cap_url = f"https://{syncer}/captcha?urid={urid}"
        log("minting turnstile token...")
        token = mint_turnstile(cap_url, session=session)
        if not token:
            raise RuntimeError(
                "lootlabs: turnstile mint failed (interactive browser closed or timed out). "
                "Retry, or set CAPSOLVER_KEY for a solver fallback."
            )
        log("turnstile token obtained")
        vrf = session.post(
            f"https://{syncer}/captcha/verify",
            json={"urid": str(urid), "token": token},
            headers={"Origin": f"https://{syncer}", "Referer": cap_url,
                     "Content-Type": "application/json"},
            timeout=10,
        )
        log(f"captcha verify -> HTTP {vrf.status_code}")
        _fire(_get, session, f"https://{syncer}/td?ac=captcha&urid={urid}&=&cat={task_id}&tid={tid}")

    t.join(timeout=95)
    if done["result"]:
        return done["result"]
    raise RuntimeError("lootlabs: websocket timed out waiting for destination")
