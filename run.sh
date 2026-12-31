#!/usr/bin/env sh
# One-command runner for Linux / macOS.
# Usage: ./run.sh [url ...] | ./run.sh --serve
set -e
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
    echo "[*] First run - creating virtual environment..."
    python3 -m venv .venv
fi

if [ ! -f ".venv/.deps_req" ] || ! cmp -s requirements.txt ".venv/.deps_req"; then
    echo "[*] Installing dependencies..."
    .venv/bin/python -m pip install --upgrade pip --quiet
    .venv/bin/python -m pip install -r requirements.txt
    cp requirements.txt ".venv/.deps_req"
    rm -f ".venv/.browser_installed"
fi

if [ ! -f ".venv/.browser_installed" ]; then
    echo "[*] Installing Chromium for patchright (one-time download)..."
    .venv/bin/python -m patchright install chromium
    touch ".venv/.browser_installed"
fi

exec .venv/bin/python bypass.py "$@"
