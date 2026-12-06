#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEFAULT_AF_ROOT="$(cd "$PROJECT_DIR/.." && pwd)"
if [ -z "${AUTO_FACTORY_ROOT:-}" ]; then
  if [ -d "$HOME/auto-factory/current" ] || [ -f "$HOME/auto-factory/projects.yaml" ]; then
    AF_ROOT="$HOME/auto-factory"
  else
    AF_ROOT="$DEFAULT_AF_ROOT"
  fi
else
  AF_ROOT="$AUTO_FACTORY_ROOT"
fi

LABEL="com.autofactory.hub"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"
LOG_DIR="$PROJECT_DIR/data/logs"

mkdir -p "$PLIST_DIR" "$LOG_DIR"
chmod +x "$PROJECT_DIR/scripts/start_hub.sh"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>

  <key>ProgramArguments</key>
  <array>
    <string>$PROJECT_DIR/scripts/start_hub.sh</string>
  </array>

  <key>WorkingDirectory</key>
  <string>$PROJECT_DIR</string>

  <key>RunAtLoad</key>
  <true/>

  <key>KeepAlive</key>
  <true/>

  <key>StandardOutPath</key>
  <string>$LOG_DIR/hub_stdout.log</string>

  <key>StandardErrorPath</key>
  <string>$LOG_DIR/hub_stderr.log</string>

  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HUB_HOST</key>
    <string>${HUB_HOST:-127.0.0.1}</string>
    <key>HUB_PORT</key>
    <string>${HUB_PORT:-8765}</string>
    <key>AUTO_FACTORY_ROOT</key>
    <string>$AF_ROOT</string>
  </dict>
</dict>
</plist>
EOF

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_PATH"
launchctl kickstart -k "gui/$UID_NUM/$LABEL"

echo "✅ 已注册并启动开机自启服务：$LABEL"
echo "   关联工厂目录：$AF_ROOT"
echo "   本地访问地址：http://${HUB_HOST:-127.0.0.1}:${HUB_PORT:-8765}"
echo "   服务日志路径：$LOG_DIR/hub_stdout.log"
