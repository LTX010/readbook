#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
test -f frontend/dist/index.html || { echo "Build frontend first" >&2; exit 1; }
exec .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port "${APP_PORT:-8765}" --no-access-log
