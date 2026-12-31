# Bypass Tool

Takes an ad-gated / shortener link and returns its final destination URL.

- **LootLabs / Lootlinks / Lootdest** — full protocol bypass (session UUID → CDN params → `/tc` task config → Turnstile minted in headed Chromium via patchright → server result).
- **Linkvertise** — full protocol bypass.
- **Work.ink** — v2 hybrid (DoH proxy + headed Chromium): passes Cloudflare, decodes the encrypted `wss://work.ink/_api/v2/wsReconnectable` stream and reports the destination when the server sends `s_lkds`. If the link is gated on a step a browser-only run cannot finish (an hCaptcha image puzzle, or an app-install offer such as offer 135 TeraShift/EarnFM that only completes through the installed app's postback), it raises a structured error naming the exact gate. Legacy (pre-v2) pages are also handled and reported.
- **Shorteners, social unlocks (rekonise/sub2unlock/…), pastes, boost.ink and generic gates** — handled by lightweight adapters (redirect chase, embedded-link extraction, countdown waits).

All browser adapters route Chromium through a local DNS-over-HTTPS proxy (`engine/dohproxy.py`) so a Pi-hole/filtering resolver is bypassed without touching the system network settings.

## Quick start

**Windows — just double-click `run.bat`.**

No setup. On first run it finds Python 3.11+ (or installs Python 3.12 via winget if it's missing), creates the venv, installs dependencies, downloads patchright Chromium, then drops you into the interactive prompt. After that, every launch is instant. Just needs an internet connection the first time.

```bat
run.bat                                & rem interactive prompt
run.bat https://loot-link.com/s?xxxx   & rem one link
run.bat --serve                        & rem local web UI at http://127.0.0.1:8471
```

**Linux / macOS — run `./run.sh`.** Same thing: venv, dependencies, Chromium, then the prompt. Requires Python 3.11+ on PATH.

```sh
./run.sh                         # interactive prompt
./run.sh https://loot-link.com/s?xxxx
./run.sh --serve                 # local web UI at http://127.0.0.1:8471
```

Or manually:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m patchright install chromium
.\.venv\Scripts\python.exe bypass.py
```

## Layout

```
bypass-tool/
  run.bat              one-click Windows runner (sets up venv + deps + browser, then launches)
  run.sh               same for Linux / macOS
  bypass.py            CLI  (python bypass.py <url> | --serve)
  server.py            FastAPI JSON API + local web UI (127.0.0.1:8471)
  static/index.html    Web UI
  userscript/          Tampermonkey "Unlock" button that calls the local server
  engine/
    router.py          host detection + dispatch + structured run()
    lootlabs.py        LootLabs protocol + Turnstile
    workink.py         Work.ink v2 websocket hybrid / legacy fallback
    linkvertise.py     Linkvertise protocol
    shorteners.py      shorteners + boost.ink
    social.py          social-unlock hosts
    pastes.py          paste hosts
    dohproxy.py        local DoH HTTP CONNECT proxy
    util.py            shared helpers
  tests/test_offline.py  offline unit tests
```

## Requirements

- Windows, Python 3.11+ (venv at `bypass-tool\.venv` already provisioned)
- `pip install -r requirements.txt` (fastapi, uvicorn, requests, websocket-client, cryptography, patchright==1.59.1)
- Playwright Chromium for patchright (`python -m patchright install chromium`)

## Usage

```powershell
# one link
.\.venv\Scripts\python.exe bypass.py "https://loot-link.com/s?xxxx"

# JSON output
.\.venv\Scripts\python.exe bypass.py -j "https://linkvertise.com/123/abc"

# show adapter log lines
.\.venv\Scripts\python.exe bypass.py --log "https://work.ink/xxxx/yyyy"

# batch
.\.venv\Scripts\python.exe bypass.py -f links.txt

# local web UI + API at http://127.0.0.1:8471
.\.venv\Scripts\python.exe bypass.py --serve
```

JSON result shape:

```json
{"ok": true, "url": "...", "service": "lootlabs", "destination": "https://...", "ms": 11100, "log": []}
{"ok": false, "url": "...", "service": "work.ink", "error": "work.ink: ...", "ms": 27000, "log": []}
```

### API (`server.py`)

- `POST /api/bypass` `{"url": "..."}` → result object (HTTP 502 with the same object on failure)
- `POST /api/batch` `{"urls": ["...", ...]}` (max 25) → `{"ok": true, "results": [...]}`
- `GET /api/services` → supported host families
- `GET /health` → `{"ok": true}`
- `GET /` → web UI

### Userscript

Install `userscript/bypass-tool.user.js` in Tampermonkey; it adds an **Unlock** button on LootLabs / Work.ink / Linkvertise / social-unlock pages and resolves them through the local server (`http://127.0.0.1:8471`).

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## Notes

- LootLabs and Work.ink adapters open a visible Chromium window (patchright, non-headless) for the duration of the run; Cloudflare / Turnstile need it.
- Some Work.ink links are gated behind offer completions (only offer `135`, a TeraShift/EarnFM app-install CPI, is on the page) plus an hCaptcha image puzzle, so those return a structured failure naming the gate. Links without such a gate resolve normally when `s_lkds` arrives.
- `CAPSOLVER_KEY` env var can be set for a LootLabs solver fallback, but is not required.
