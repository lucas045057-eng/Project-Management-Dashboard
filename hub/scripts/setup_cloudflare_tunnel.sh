#!/usr/bin/env bash
set -euo pipefail

RAW_INPUT=""
if [[ "${1:-}" == "--clipboard" ]]; then
  RAW_INPUT="$(pbpaste)"
elif [[ $# -ge 1 ]]; then
  RAW_INPUT="$*"
else
  echo "用法 1（最省事）：在 Cloudflare Tunnel 页面点复制按钮后直接运行："
  echo "  $0 --clipboard"
  echo "用法 2：直接传入 Token："
  echo "  $0 \"eyJh...\""
  exit 1
fi

TOKEN="$(printf '%s' "$RAW_INPUT" | grep -oE 'eyJ[A-Za-z0-9_=-]+' | head -n 1 || true)"
if [[ -z "$TOKEN" ]]; then
  echo "❌ 未检测到有效的 Cloudflare Tunnel Token（应以 eyJ 开头）。"
  echo "请先在 Cloudflare Zero Trust -> Tunnels 页面复制运行命令或 Token，再重新运行。"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LABEL="com.autofactory.cloudflared"
CONF_DIR="$HOME/.config/cloudflared"
TOKEN_FILE="$CONF_DIR/autofactory-hub.token"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"
LOG_DIR="$PROJECT_DIR/data/logs"

CLOUDFLARED_BIN=""
for cand in \
  "$HOME/.local/bin/cloudflared" \
  "/opt/homebrew/bin/cloudflared" \
  "/usr/local/bin/cloudflared" \
  "$(command -v cloudflared 2>/dev/null || true)"; do
  if [[ -n "$cand" && -x "$cand" ]]; then
    CLOUDFLARED_BIN="$cand"
    break
  fi
done

if [[ -z "$CLOUDFLARED_BIN" ]]; then
  echo "❌ 未找到 cloudflared 可执行文件！请先安装："
  echo "   brew install cloudflared"
  exit 1
fi

mkdir -p "$CONF_DIR" "$PLIST_DIR" "$LOG_DIR"
chmod 700 "$CONF_DIR"
printf '%s' "$TOKEN" > "$TOKEN_FILE"
chmod 600 "$TOKEN_FILE"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>

  <key>ProgramArguments</key>
  <array>
    <string>$CLOUDFLARED_BIN</string>
    <string>tunnel</string>
    <string>--no-autoupdate</string>
    <string>--protocol</string>
    <string>http2</string>
    <string>run</string>
    <string>--token-file</string>
    <string>$TOKEN_FILE</string>
  </array>

  <key>RunAtLoad</key>
  <true/>

  <key>KeepAlive</key>
  <true/>

  <key>StandardOutPath</key>
  <string>$LOG_DIR/cloudflared_stdout.log</string>

  <key>StandardErrorPath</key>
  <string>$LOG_DIR/cloudflared_stderr.log</string>
</dict>
</plist>
EOF

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
sleep 0.5
launchctl enable "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_PATH"
launchctl kickstart -k "gui/$UID_NUM/$LABEL"

echo "✅ Cloudflare Tunnel 已连接并注册为开机自启守护进程！"
echo "   二进制路径：$CLOUDFLARED_BIN"
echo "   Token 安全存放于：$TOKEN_FILE (权限 600)"
echo "   Tunnel 日志路径：$LOG_DIR/cloudflared_stderr.log"
echo ""
echo "等待 3~5 秒，Cloudflare 后台的 Tunnel Status 将变为绿色 Healthy / Connected。"
