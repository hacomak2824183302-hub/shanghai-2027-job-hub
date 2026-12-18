#!/usr/bin/env bash
# macOS 每日定时任务创建脚本（使用 launchd，默认每天 09:00 运行）
# 用法：chmod +x scripts/setup_macos_launchd.sh && ./scripts/setup_macos_launchd.sh

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="$(command -v python3 || true)"

if [ -z "$PYTHON_BIN" ]; then
  echo "未找到 python3，请先安装 Python 3（例如 brew install python）。"
  exit 1
fi

PLIST_ID="com.yangkaihui.shanghai2027.jobmonitor"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_ID}.plist"
LOG_PATH="$PROJECT_DIR/monitor/state/macos_launchd.log"

mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/monitor/state"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${PLIST_ID}</string>
  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${PROJECT_DIR}/monitor/monitor.py</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>9</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${LOG_PATH}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_PATH}</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
EOF

launchctl unload "$PLIST_PATH" 2>/dev/null || true
launchctl load "$PLIST_PATH"

echo "已创建 macOS launchd 定时任务：每天 09:00 自动运行"
echo "配置文件: $PLIST_PATH"
echo "日志文件: $LOG_PATH"
echo "卸载命令: launchctl unload $PLIST_PATH && rm $PLIST_PATH"
