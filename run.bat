@echo off
setlocal
cd /d "%~dp0"
title Bypass Tool

if not exist ".venv\Scripts\python.exe" (
    echo [*] First run - creating virtual environment...
    where py >nul 2>&1 && (py -3 -m venv .venv) || (python -m venv .venv)
    if not exist ".venv\Scripts\python.exe" (
        echo [!] Python 3.11+ not found. Install it from https://www.python.org/downloads/ and re-run.
        pause
        exit /b 1
    )
)

if not exist ".venv\.deps_installed" (
    echo [*] Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [!] Dependency install failed.
        pause
        exit /b 1
    )
    echo ok> ".venv\.deps_installed"
)

if not exist ".venv\.browser_installed" (
    echo [*] Installing Chromium for patchright ^(one-time download^)...
    ".venv\Scripts\python.exe" -m patchright install chromium
    if errorlevel 1 (
        echo [!] Chromium install failed.
        pause
        exit /b 1
    )
    echo ok> ".venv\.browser_installed"
)

".venv\Scripts\python.exe" bypass.py %*
set "RC=%ERRORLEVEL%"
if not "%~1"=="" goto :eof
if not "%RC%"=="0" pause
endlocal
