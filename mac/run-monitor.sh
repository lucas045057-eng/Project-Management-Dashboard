#!/usr/bin/env bash
set -euo pipefail

BIN_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="${AUTO_FACTORY_ROOT:-$(cd "$BIN_DIR/.." && pwd)}"

export PATH="/opt/homebrew/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export PYTHONUNBUFFERED=1
export PYTHONIOENCODING=utf-8

mkdir -p "$ROOT_DIR/shared/logs"

probe_python() {
    local cand
    for cand in         "/opt/homebrew/bin/python3"         "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"         "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3"         "/usr/local/bin/python3"         "$(command -v python3 2>/dev/null || true)"; do
        if [ -n "$cand" ] && [ -x "$cand" ]; then
            if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                echo "$cand"
                return 0
            fi
        fi
    done
    return 1
}

PY_BIN="$(probe_python || true)"
if [ -z "$PY_BIN" ]; then
    echo "[run-monitor] ERROR: 未找到可用的 Python 3.10+" >&2
    exit 1
fi

MON_PY="$ROOT_DIR/bin/mac_monitor.py"
[ -f "$MON_PY" ] || MON_PY="$ROOT_DIR/current/mac_monitor.py"
if [ ! -f "$MON_PY" ]; then
    echo "[run-monitor] ERROR: 未找到 mac_monitor.py" >&2
    exit 1
fi

exec "$PY_BIN" "$MON_PY" --host 0.0.0.0 --port 8766 --root "$ROOT_DIR"
