#!/usr/bin/env bash
# ============================================================
# 🍎 Mac 端 Apple Silicon 24h 防休眠与 LaunchAgent 初始化脚本 (mac_setup.sh)
# 在 Mac 终端执行一次：bash mac_setup.sh
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="${AUTO_FACTORY_ROOT:-$SCRIPT_DIR}"
PLIST_PATH="${AUTO_FACTORY_PLIST:-$HOME/Library/LaunchAgents/com.autofactory.scheduler.plist}"
TEMPLATE_PATH="$SCRIPT_DIR/mac/com.autofactory.scheduler.plist.template"
MONITOR_PLIST_PATH="${AUTO_FACTORY_MONITOR_PLIST:-$HOME/Library/LaunchAgents/com.autofactory.monitor.plist}"
MONITOR_TEMPLATE_PATH="$SCRIPT_DIR/mac/com.autofactory.monitor.plist.template"
SKIP_PMSET=0

for arg in "$@"; do
    case "$arg" in
        --skip-pmset) SKIP_PMSET=1 ;;
    esac
done

ARCH="$(uname -m)"
if [ "$ARCH" != "arm64" ] && [ "${AUTO_FACTORY_ALLOW_NON_ARM64:-0}" != "1" ]; then
    echo "⚠️ 当前架构为 $ARCH，本部署脚本主要面向 Apple Silicon (arm64)。" >&2
fi

probe_python() {
    local cand
    for cand in \
        "/opt/homebrew/bin/python3" \
        "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3" \
        "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3" \
        "/usr/local/bin/python3" \
        "$(command -v python3 2>/dev/null || true)"; do
        if [ -n "$cand" ] && [ -x "$cand" ]; then
            if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                echo "$cand"
                return 0
            fi
        fi
    done
    return 1
}

probe_node() {
    local cand
    for cand in \
        "/opt/homebrew/bin/node" \
        "/usr/local/bin/node" \
        "$(command -v node 2>/dev/null || true)"; do
        if [ -n "$cand" ] && [ -x "$cand" ]; then
            echo "$cand"
            return 0
        fi
    done
    return 1
}

PY_BIN="$(probe_python || true)"
NODE_BIN="$(probe_node || true)"

if [ -z "$PY_BIN" ]; then
    echo "❌ 未检测到 Python 3.10+！请先通过 Homebrew 或官方安装包安装：" >&2
    echo "   /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\"" >&2
    echo "   brew install python@3.13 node" >&2
    exit 1
fi

echo "✅ 检测到架构: $ARCH ($(sw_vers -productVersion 2>/dev/null || echo 'macOS'))"
echo "✅ 检测到 Python: $PY_BIN"
echo "✅ 检测到 Node  : ${NODE_BIN:-未安装 (若仅运行 Python 项目可忽略)}"

if [ "$SKIP_PMSET" != "1" ]; then
    echo "============================================================"
    echo "  1. 配置 macOS 接通电源时 24 小时永不休眠 (需要开机密码)"
    echo "============================================================"
    sudo pmset -c sleep 0 disksleep 0 displaysleep 15 womp 1 autorestart 1
    echo "✅ 防休眠策略已生效！"
fi

echo "============================================================"
echo "  2. 准备共享目录与原子发布入口"
echo "============================================================"
mkdir -p "$ROOT_DIR/bin" "$ROOT_DIR/incoming" "$ROOT_DIR/releases" \
         "$ROOT_DIR/shared/logs" "$ROOT_DIR/shared/scheduler" "$ROOT_DIR/shared/projects" \
         "$(dirname "$PLIST_PATH")"

if [ -f "$SCRIPT_DIR/mac/run-current.sh" ]; then
    cp "$SCRIPT_DIR/mac/run-current.sh" "$ROOT_DIR/bin/run-current.sh"
    chmod +x "$ROOT_DIR/bin/run-current.sh"
fi
if [ -f "$SCRIPT_DIR/mac/activate_release.sh" ]; then
    cp "$SCRIPT_DIR/mac/activate_release.sh" "$ROOT_DIR/bin/activate_release.sh"
    chmod +x "$ROOT_DIR/bin/activate_release.sh"
fi
if [ -f "$SCRIPT_DIR/mac/run-monitor.sh" ]; then
    cp "$SCRIPT_DIR/mac/run-monitor.sh" "$ROOT_DIR/bin/run-monitor.sh"
    chmod +x "$ROOT_DIR/bin/run-monitor.sh"
fi
if [ -f "$SCRIPT_DIR/mac_monitor.py" ]; then
    cp "$SCRIPT_DIR/mac_monitor.py" "$ROOT_DIR/bin/mac_monitor.py"
fi
if [ -d "$SCRIPT_DIR/factory_lib" ]; then
    mkdir -p "$ROOT_DIR/bin/factory_lib"
    cp "$SCRIPT_DIR/factory_lib/"*.py "$ROOT_DIR/bin/factory_lib/"
fi
if [ -f "$SCRIPT_DIR/web/monitor.html" ]; then
    mkdir -p "$ROOT_DIR/bin/web"
    cp "$SCRIPT_DIR/web/monitor.html" "$ROOT_DIR/bin/web/monitor.html"
fi

echo "============================================================"
echo "  3. 渲染并引导 LaunchAgent 服务 (com.autofactory.scheduler)"
echo "============================================================"
if [ ! -f "$TEMPLATE_PATH" ]; then
    echo "❌ 找不到 plist 模板: $TEMPLATE_PATH" >&2
    exit 1
fi

"$PY_BIN" - "$TEMPLATE_PATH" "$PLIST_PATH" "$ROOT_DIR" <<'PYEOF'
import sys
from pathlib import Path
tpl = Path(sys.argv[1]).read_text(encoding="utf-8")
rendered = tpl.replace("__ROOT_DIR__", sys.argv[3])
Path(sys.argv[2]).write_text(rendered, encoding="utf-8")
PYEOF

if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$PLIST_PATH"
fi

if [ -e "$ROOT_DIR/current/scheduler.py" ] && [ "${AUTO_FACTORY_SKIP_LAUNCHCTL:-0}" != "1" ]; then
    UID_NUM="$(id -u)"
    launchctl bootout "gui/${UID_NUM}" "$PLIST_PATH" 2>/dev/null || launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH" 2>/dev/null || launchctl load "$PLIST_PATH"
    echo "✅ LaunchAgent 已引导加载！"
else
    echo "ℹ️ LaunchAgent 配置已写入，等待 Windows 首次推送发布包激活 current 后自动拉起。"
fi

if [ -f "$MONITOR_TEMPLATE_PATH" ]; then
    "$PY_BIN" - "$MONITOR_TEMPLATE_PATH" "$MONITOR_PLIST_PATH" "$ROOT_DIR" <<'PYEOF'
import sys
from pathlib import Path
tpl = Path(sys.argv[1]).read_text(encoding="utf-8")
rendered = tpl.replace("__ROOT_DIR__", sys.argv[3])
Path(sys.argv[2]).write_text(rendered, encoding="utf-8")
PYEOF
    if command -v plutil >/dev/null 2>&1; then
        plutil -lint "$MONITOR_PLIST_PATH"
    fi
    if [ "${AUTO_FACTORY_SKIP_LAUNCHCTL:-0}" != "1" ] && [ -f "$ROOT_DIR/bin/mac_monitor.py" ]; then
        UID_NUM="$(id -u)"
        launchctl bootout "gui/${UID_NUM}" "$MONITOR_PLIST_PATH" 2>/dev/null || launchctl unload "$MONITOR_PLIST_PATH" 2>/dev/null || true
        launchctl bootstrap "gui/${UID_NUM}" "$MONITOR_PLIST_PATH" 2>/dev/null || launchctl load "$MONITOR_PLIST_PATH"
        echo "✅ 只读监控页 LaunchAgent (com.autofactory.monitor) 已引导加载！"
    fi
fi
