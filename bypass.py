#!/usr/bin/env python3
"""Bypass Tool - CLI for unlocking gated links.

Usage:
    python bypass.py <url> [<url> ...]
    python bypass.py -f links.txt
    python bypass.py -j <url>
    python bypass.py --serve            # start local web UI + API
    python bypass.py                    # interactive prompt
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from engine import run

IS_WIN = os.name == "nt"
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_C = {
    "reset": "\033[0m", "dim": "\033[90m", "bold": "\033[1m",
    "green": "\033[92m", "red": "\033[91m", "cyan": "\033[96m",
    "yellow": "\033[93m",
}
if IS_WIN:
    os.system("")  # enable ANSI on older Windows terminals


def c(color: str, text: str) -> str:
    if not sys.stdout.isatty():
        return text
    return f"{_C.get(color, '')}{text}{_C['reset']}"


def print_result(res: dict, as_json: bool = False, show_log: bool = False) -> None:
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
        return
    if res["ok"]:
        print(f"  {c('green', 'DEST')} [{res.get('service', '?')}]  {res['destination']}")
        print(c("dim", f"       {res['ms']} ms"))
    else:
        print(f"  {c('red', 'FAIL')} [{res.get('service', '?')}]  {res.get('error', 'unknown error')}")
        print(c("dim", f"       {res['ms']} ms"))
    if show_log:
        for line in res.get("log") or []:
            print(c("dim", f"       · {line}"))


def process(url: str, as_json: bool, show_log: bool) -> dict:
    res = run(url)
    print_result(res, as_json=as_json, show_log=show_log)
    return res


def repl(as_json: bool, show_log: bool) -> None:
    print(c("bold", "Bypass Tool") + c("dim", " - paste a gated link, hit enter. 'quit' to exit."))
    print(c("dim", "Supports LootLabs, Work.ink, Linkvertise, Boost.ink, social unlocks, pastes, shorteners.\n"))
    while True:
        try:
            line = input(c("cyan", "link> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line.lower() in ("exit", "quit", "q"):
            return
        for part in [p.strip() for p in line.replace(",", " ").split() if p.strip().startswith(("http://", "https://", "www.")) or "." in p][:10]:
            process(part, as_json, show_log)
            print()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Unlock gated links (LootLabs, Work.ink, Linkvertise, and more).")
    ap.add_argument("urls", nargs="*", help="link(s) to unlock")
    ap.add_argument("-f", "--file", help="text file with one link per line")
    ap.add_argument("-j", "--json", action="store_true", help="JSON output")
    ap.add_argument("--log", action="store_true", help="show debug log lines")
    ap.add_argument("--serve", action="store_true", help="start the local web UI + API server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8471)
    ap.add_argument("--no-browser", action="store_true", help="with --serve: don't open the browser")
    args = ap.parse_args(argv)

    if args.serve:
        import server
        server.serve(host=args.host, port=args.port, open_browser=not args.no_browser)
        return 0

    urls = list(args.urls)
    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8") as f:
                urls.extend(l.strip() for l in f if l.strip() and not l.startswith("#"))
        except OSError as exc:
            print(c("red", f"can't read {args.file}: {exc}"), file=sys.stderr)
            return 2

    if not urls:
        if not sys.stdin.isatty():
            urls = [l.strip() for l in sys.stdin if l.strip()]
        else:
            repl(args.json, args.log)
            return 0

    results = []
    multiple = len(urls) > 1
    for u in urls:
        if multiple and not args.json:
            print(c("bold", f"\n{u}"))
        results.append(process(u, args.json, args.log))

    if multiple and args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
