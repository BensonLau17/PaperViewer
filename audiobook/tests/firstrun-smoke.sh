#!/bin/sh
# 有声书首次启动自检（一次性）。
# 由 ~/.config/autostart/zzz-audiobook-firstrun.desktop 在桌面上会话中调用；
# 运行结束后会删除标志文件 /opt/audiobook/.firstrun 与这个自启动项本身。
LOG=/opt/audiobook/smoke
mkdir -p "$LOG"
chown "$(id -u):$(id -g)" "$LOG" 2>/dev/null

# 挂载虚拟机共享文件夹（宿主机工作目录 -> /mnt/hgfs/hostshare），便于把结果回传给宿主机
sudo -n mkdir -p /mnt/hgfs 2>/dev/null
sudo -n mount -t vmhgfs .host:/ /mnt/hgfs -o allow_other 2>/dev/null \
  || sudo -n vmhgfs-fuse .host:/ /mnt/hgfs -o allow_other 2>/dev/null

/usr/bin/python3 /opt/audiobook/tests/firstrun_smoke.py > "$LOG/firstrun.log" 2>&1
rc=$?
echo "exit=$rc" >> "$LOG/firstrun.log"

# 回传结果（共享目录存在时）
DEST=""
for d in /mnt/hgfs/hostshare /mnt/hgfs; do
    if [ -d "$d" ] && [ -w "$d" ]; then DEST="$d/audiobook-smoke"; break; fi
done
if [ -n "$DEST" ]; then
    mkdir -p "$DEST" 2>/dev/null
    cp -f "$LOG/firstrun.log" "$LOG/last_result.json" "$LOG"/shot_*.png "$DEST"/ 2>/dev/null
    sync
fi
sudo -n umount /mnt/hgfs 2>/dev/null

# 自清理：只运行一次
rm -f /opt/audiobook/.firstrun
rm -f "$HOME/.config/autostart/zzz-audiobook-firstrun.desktop"
exit $rc
