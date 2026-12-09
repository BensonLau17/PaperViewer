#!/bin/sh
# 在图形会话里启动 PaperViewer 并立即返回（避免 SSH channel 挂住）
export DISPLAY=:0
export XDG_RUNTIME_DIR=/run/user/1000
export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
export XAUTHORITY=/home/lhy/.Xauthority
export LANG=zh_CN.UTF-8
export LC_ALL=zh_CN.UTF-8

FILE="$1"
LOG="${2:-/tmp/pv.log}"

pkill -f paperviewer.py 2>/dev/null
sleep 1
rm -rf "$HOME/.cache/paperviewer"
cd /tmp || exit 1
setsid nohup paperviewer "$FILE" > "$LOG" 2>&1 < /dev/null &
echo "LAUNCHED $FILE -> $LOG"
exit 0
