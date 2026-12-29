#!/usr/bin/env bash
# Run CBAM Desk on this computer (Mac or Linux). Double-click or: bash run_local.sh
# First run installs everything into CBAM/.venv (a few minutes); later runs start in seconds.
# Open http://127.0.0.1:8000 and log in as demo@example.in / demo-password. Press Ctrl+C to stop.
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python || true)
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Python 3.10 or newer is needed. Install it from https://www.python.org/downloads/ and run this again."
  exit 1
fi
if [ ! -x .venv/bin/cbam-report ]; then
  echo "First run: installing (a few minutes)..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install -q --upgrade pip
  .venv/bin/python -m pip install -q -e "DOCUMENT EXTRACTOR" -e "ENERGY SAVINGS FINDER" -e PLATFORM
fi
export CBAM_STORAGE="$PWD/local-data" HOST=127.0.0.1 PORT="${PORT:-8000}"
export CBAM_SECRET="${CBAM_SECRET:-local-only-secret-change-me}" CBAM_DEMO_PASSWORD="${CBAM_DEMO_PASSWORD:-demo-password}"
URL="http://127.0.0.1:$PORT"
echo "CBAM Desk: $URL  (demo login: demo@example.in / $CBAM_DEMO_PASSWORD)"
( sleep 4; (command -v open >/dev/null && open "$URL") || (command -v xdg-open >/dev/null && xdg-open "$URL") || true ) >/dev/null 2>&1 &
exec .venv/bin/cbam-report start
