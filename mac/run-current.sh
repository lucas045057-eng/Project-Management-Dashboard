#!/usr/bin/env bash
set -euo pipefail

BIN_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="${AUTO_FACTORY_ROOT:-$(cd "$BIN_DIR/.." && pwd)}"
CURRENT_DIR="$ROOT_DIR/current"

export PATH="/opt/homebrew/bin:/Library/Frameworks/Python.framework/Versions/3.13/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export PYTHONUNBUFFERED=1
export PYTHONIOENCODING=utf-8
export AUTO_FACTORY_SHARED_DIR="$ROOT_DIR/shared"

mkdir -p "$AUTO_FACTORY_SHARED_DIR/logs" "$AUTO_FACTORY_SHARED_DIR/scheduler"

if [ ! -e "$CURRENT_DIR/scheduler.py" ]; then
    echo "[run-current] ERROR: 尚未激活任何发布版本 ($CURRENT_DIR/scheduler.py 不存在)" >&2
    exit 1
fi

if [ -L "$CURRENT_DIR" ]; then
    REL_TARGET="$(readlink "$CURRENT_DIR")"
    export AUTO_FACTORY_RELEASE_ID="$(basename "$REL_TARGET")"
else
    export AUTO_FACTORY_RELEASE_ID="current"
fi

if [ -x "$CURRENT_DIR/.scheduler-venv/bin/python" ]; then
    PY_BIN="$CURRENT_DIR/.scheduler-venv/bin/python"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PY_BIN="/opt/homebrew/bin/python3"
elif [ -x "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3" ]; then
    PY_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PY_BIN="/usr/local/bin/python3"
else
    PY_BIN="$(command -v python3)"
fi

if [ -z "${SSL_CERT_FILE:-}" ] || [ ! -f "${SSL_CERT_FILE:-}" ]; then
    _CA_CERT="$("$PY_BIN" -c 'import certifi; print(certifi.where())' 2>/dev/null || true)"
    if [ -z "$_CA_CERT" ] || [ ! -f "$_CA_CERT" ]; then
        [ -f /etc/ssl/cert.pem ] && _CA_CERT="/etc/ssl/cert.pem"
    fi
    if [ -n "${_CA_CERT:-}" ] && [ -f "$_CA_CERT" ]; then
        export SSL_CERT_FILE="$_CA_CERT"
        export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-$_CA_CERT}"
    fi
fi

cd "$CURRENT_DIR"
exec /usr/bin/caffeinate -dimsu "$PY_BIN" "$CURRENT_DIR/scheduler.py"
