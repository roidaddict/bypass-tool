@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Bypass Tool

rem ── find a real Python 3.11+ ──────────────────────────────────────────────
set "PYEXE="
for /f "delims=" %%i in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
if not defined PYEXE for /f "delims=" %%i in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%i"

if not defined PYEXE (
    echo [*] Python not found - installing Python 3.12 via winget...
    where winget >nul 2>&1 && winget install --id Python.Python.3.12 -e --scope user --silent --accept-source-agreements --accept-package-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if not defined PYEXE if exist "C:\Program Files\Python312\python.exe" set "PYEXE=C:\Program Files\Python312\python.exe"
)

if not defined PYEXE (
    echo [!] Python 3.11+ not found and winget could not install it.
    echo     Install Python from https://www.python.org/downloads/ ^(tick "Add to PATH"^) and re-run.
    pause
    exit /b 1
)

"%PYEXE%" -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if errorlevel 1 (
    echo [!] Found Python at "%PYEXE%" but it is older than 3.11. Install a newer one and re-run.
    pause
    exit /b 1
)

rem ── virtual environment ──────────────────────────────────────────────────
if not exist ".venv\Scripts\python.exe" (
    echo [*] First run - creating virtual environment...
    "%PYEXE%" -m venv .venv
    if errorlevel 1 (
        echo [!] Could not create the virtual environment.
        pause
        exit /b 1
    )
)

rem ── dependencies (reinstall when requirements.txt changes) ───────────────
if not exist ".venv\.deps_req" goto :install_deps
fc /b requirements.txt ".venv\.deps_req" >nul 2>&1 && goto :deps_ok
:install_deps
echo [*] Installing dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [!] Dependency install failed. Check your internet connection and re-run.
    pause
    exit /b 1
)
copy /y requirements.txt ".venv\.deps_req" >nul
del ".venv\.browser_installed" >nul 2>&1
:deps_ok

rem ── browser (one-time Chromium download) ─────────────────────────────────
if not exist ".venv\.browser_installed" (
    echo [*] Installing Chromium for patchright ^(one-time download^)...
    ".venv\Scripts\python.exe" -m patchright install chromium
    if errorlevel 1 (
        echo [!] Chromium install failed. Check your internet connection and re-run.
        pause
        exit /b 1
    )
    echo ok> ".venv\.browser_installed"
)

rem ── launch ────────────────────────────────────────────────────────────────
".venv\Scripts\python.exe" bypass.py %*
set "RC=%ERRORLEVEL%"
if not "%~1"=="" goto :done
if not "%RC%"=="0" pause
:done
endlocal & exit /b %RC%
