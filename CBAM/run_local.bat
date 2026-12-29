@echo off
rem Run CBAM Desk on this computer (Windows). Double-click this file.
rem First run installs everything into CBAM\.venv (a few minutes); later runs start in seconds.
rem Open http://127.0.0.1:8000 and log in as demo@example.in / demo-password. Close the window to stop.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>nul
if errorlevel 1 (
  echo Python 3.10 or newer is needed. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\cbam-report.exe" (
  echo First run: installing, this takes a few minutes...
  %PY% -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -q -e "DOCUMENT EXTRACTOR" -e "ENERGY SAVINGS FINDER" -e PLATFORM
  if errorlevel 1 ( echo Installation failed. & pause & exit /b 1 )
)
set CBAM_STORAGE=%CD%\local-data
set HOST=127.0.0.1
if "%PORT%"=="" set PORT=8000
if "%CBAM_SECRET%"=="" set CBAM_SECRET=local-only-secret-change-me
if "%CBAM_DEMO_PASSWORD%"=="" set CBAM_DEMO_PASSWORD=demo-password
echo CBAM Desk: http://127.0.0.1:%PORT%  (demo login: demo@example.in / %CBAM_DEMO_PASSWORD%)
start "" "http://127.0.0.1:%PORT%"
".venv\Scripts\cbam-report.exe" start
pause
