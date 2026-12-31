#!/usr/bin/env python3
"""Bypass Tool - local web UI + JSON API server.

Run:
    python server.py                 # http://127.0.0.1:8471
    python server.py --port 9000 --no-browser

API:
    POST /api/bypass   {"url": "https://..."}
        -> {"ok": true, "destination": "https://...", "service": "...", "ms": 123, "log": [...]}
    POST /api/batch    {"urls": ["https://...", ...]}
        -> {"ok": true, "results": [ ... ]}
    GET  /health       -> {"ok": true}
"""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from engine import run
from engine.router import detect_service
from engine.util import normalize_url

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Bypass Tool", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class BypassReq(BaseModel):
    url: str


class BatchReq(BaseModel):
    urls: list[str]


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    return {"ok": True, "service": "bypass-tool"}


@app.get("/api/services")
def services():
    return {
        "lootlabs": ["loot-link.com", "links.lootlabs.gg", "lootdest.org", "loot-reward.com", "..."],
        "work.ink": ["work.ink", "workink.net", "workink.me"],
        "linkvertise": ["linkvertise.com", "link-to.net", "link-center.net", "..."],
        "social": ["rekonise.com", "sub2unlock.com", "sub4unlock.io", "ytsubme.com", "mboost.me"],
        "pastes": ["pastebin.com", "rentry.co", "justpaste.it"],
        "shorteners": ["bit.ly", "tinyurl.com", "is.gd", "t.co", "cutt.ly", "..."],
    }


@app.post("/api/bypass")
def api_bypass(req: BypassReq):
    url = normalize_url(req.url.strip())
    parsed = urlparse(url)
    if not parsed.scheme.startswith("http") or not parsed.hostname:
        return JSONResponse({"ok": False, "error": "invalid url"}, status_code=400)
    res = run(url)
    if not res["ok"]:
        return JSONResponse(res, status_code=502)
    return res


@app.post("/api/batch")
def api_batch(req: BatchReq):
    if len(req.urls) > 25:
        return JSONResponse({"ok": False, "error": "max 25 links per batch"}, status_code=400)
    results = []
    for raw in req.urls:
        url = normalize_url(raw.strip())
        parsed = urlparse(url)
        if not parsed.hostname:
            results.append({"ok": False, "url": raw, "error": "invalid url", "service": "unknown", "ms": 0})
            continue
        results.append(run(url))
    return {"ok": True, "results": results}


def serve(host: str = "127.0.0.1", port: int = 8471, open_browser: bool = True) -> None:
    import uvicorn

    if open_browser:
        url = f"http://{host}:{port}"
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Bypass Tool server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8471)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    serve(args.host, args.port, not args.no_browser)
