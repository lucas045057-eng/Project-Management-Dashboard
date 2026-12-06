#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
exec python3 "$ROOT_DIR/start_local_stack.py" "$@"
