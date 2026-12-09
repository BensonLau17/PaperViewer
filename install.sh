#!/bin/sh
# PaperViewer 安装脚本（系统级）
set -e

SRC="${1:-$HOME/paperviewer}"
DEST=/opt/paperviewer

if [ ! -f "$SRC/paperviewer.py" ]; then
    echo "找不到 $SRC/paperviewer.py" >&2
    exit 1
fi

echo "== 安装到 $DEST =="
sudo rm -rf "$DEST"
sudo mkdir -p "$DEST"
sudo cp -r "$SRC/paperviewer.py" "$SRC/pv" "$SRC/data" "$DEST/"
sudo find "$DEST" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
sudo chmod -R a+rX "$DEST"

echo "== 启动器 =="
sudo tee /usr/bin/paperviewer >/dev/null <<'EOF'
#!/bin/sh
exec python3 /opt/paperviewer/paperviewer.py "$@"
EOF
sudo chmod 755 /usr/bin/paperviewer

echo "== desktop 与图标 =="
sudo install -m 644 "$SRC/data/paperviewer.desktop" \
    /usr/share/applications/paperviewer.desktop
sudo install -m 644 "$SRC/data/paperviewer.svg" \
    /usr/share/icons/hicolor/scalable/apps/paperviewer.svg
sudo install -m 644 "$SRC/data/paperviewer.svg" \
    /usr/share/pixmaps/paperviewer.svg

echo "== 刷新缓存 =="
sudo update-desktop-database /usr/share/applications 2>/dev/null || true
sudo gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true
sudo update-mime-database /usr/share/mime 2>/dev/null || true

echo "== 完成 =="
which paperviewer
paperviewer --version
ls -l /usr/share/applications/paperviewer.desktop \
       /usr/share/icons/hicolor/scalable/apps/paperviewer.svg
