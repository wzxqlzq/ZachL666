#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOST="${WEB_HOST:-0.0.0.0}"
PORT="${WEB_PORT:-8000}"

if [ ! -f "$ROOT_DIR/frontend/dist/index.html" ]; then
  echo "frontend/dist/index.html not found. Run ./bin/build_web.sh first."
  exit 1
fi

cd "$ROOT_DIR"
if command -v uv >/dev/null 2>&1; then
  exec uv run python main.py --web --host "$HOST" --port "$PORT" --web-static-dir frontend/dist
fi

if [ -x "$ROOT_DIR/.venv/bin/python" ]; then
  exec "$ROOT_DIR/.venv/bin/python" main.py --web --host "$HOST" --port "$PORT" --web-static-dir frontend/dist
fi

echo "Neither 'uv' nor '$ROOT_DIR/.venv/bin/python' is available."
exit 1
