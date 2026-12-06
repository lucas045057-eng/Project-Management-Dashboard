#!/usr/bin/env bash
set -euo pipefail

UID_NUM="$(id -u)"
for LABEL in "com.autofactory.hub" "com.macautomation.hub"; do
  PLIST_PATH="$HOME/Library/LaunchAgents/$LABEL.plist"
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  rm -f "$PLIST_PATH"
done
echo "✅ 已停止并移除手机中控台开机自启服务。"
