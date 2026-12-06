#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEFAULT_AF_ROOT="$(cd "$PROJECT_DIR/.." && pwd)"

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export HUB_HOST="${HUB_HOST:-127.0.0.1}"
export HUB_PORT="${HUB_PORT:-8765}"
if [ -z "${AUTO_FACTORY_ROOT:-}" ]; then
  if [ -d "$HOME/auto-factory/current" ] || [ -f "$HOME/auto-factory/projects.yaml" ]; then
    export AUTO_FACTORY_ROOT="$HOME/auto-factory"
  else
    export AUTO_FACTORY_ROOT="$DEFAULT_AF_ROOT"
  fi
fi

cd "$PROJECT_DIR"
if [ -x "$PROJECT_DIR/.venv/bin/uvicorn" ]; then
  exec "$PROJECT_DIR/.venv/bin/uvicorn" app.main:app --host "$HUB_HOST" --port "$HUB_PORT"
elif [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
  exec "$PROJECT_DIR/.venv/bin/python" -m uvicorn app.main:app --host "$HUB_HOST" --port "$HUB_PORT"
else
  exec python3 -m uvicorn app.main:app --host "$HUB_HOST" --port "$HUB_PORT"
fi
