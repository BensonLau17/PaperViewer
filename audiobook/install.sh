#!/bin/sh
# PaperViewer 有声书安装脚本（在 DarkBlueLinux 内以 root / sudo 运行）
# 用法： sudo sh install.sh [源目录] [--firstrun]
#   源目录默认是本脚本所在目录，需包含 audiobook/ data/ tests/
#   --firstrun 会布置一次性首启自检（仅调试/验收用，运行后自清理）
set -e

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/audiobook
FIRSTRUN=0
for a in "$@"; do
    case "$a" in
        --firstrun) FIRSTRUN=1 ;;
        *) SRC="$(cd "$a" && pwd)" ;;
    esac
done

if [ ! -d "$DEST/site" ] || [ ! -d "$DEST/models" ]; then
    echo "$DEST 下缺少 site/ 或 models/（离线依赖与模型需要预先就位）" >&2
    exit 1
fi

# 源码目录可以是开发树（audiobook/ data/ tests/）或已部署目录自身（app/audiobook）
APPSRC=""
if [ "$SRC" != "$DEST" ]; then
    if [ -f "$SRC/audiobook/app.py" ]; then
        APPSRC="$SRC/audiobook"
    elif [ -f "$SRC/app/audiobook/app.py" ]; then
        APPSRC="$SRC/app/audiobook"
    else
        echo "找不到 audiobook/app.py（源目录：$SRC）" >&2
        exit 1
    fi
fi

mkdir -p "$DEST/app" "$DEST/tests" "$DEST/samples" "$DEST/data" "$DEST/smoke"
chmod 1777 "$DEST/smoke"
if [ -n "$APPSRC" ]; then
    echo "== 安装程序到 $DEST =="
    rm -rf "$DEST/app/audiobook"
    cp -r "$APPSRC" "$DEST/app/audiobook"
    cp -r "$SRC/tests/." "$DEST/tests/"
    cp -f "$SRC/data/paperviewer-audiobook.svg" "$DEST/data/" 2>/dev/null || true
    cp -f "$SRC/data/paperviewer-audiobook.desktop" "$DEST/data/" 2>/dev/null || true
    cp -f "$SRC/README.md" "$DEST/README.md" 2>/dev/null || true
    cp -f "$SRC/install.sh" "$DEST/install.sh" 2>/dev/null || true
else
    echo "== 原地重装（源码已在 $DEST） =="
fi
if [ -d "$SRC/voices/zipvoice" ]; then
    echo "== 参考音色（含用户本人录音） =="
    mkdir -p "$DEST/models/zipvoice/voices"
    cp -f "$SRC/voices/zipvoice/"* "$DEST/models/zipvoice/voices/"
fi
chmod 755 "$DEST/tests/firstrun-smoke.sh"
chmod 755 "$DEST/tests/firstrun_smoke.py"
find "$DEST/app" "$DEST/tests" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
chmod -R a+rX "$DEST"

# 菜单项/图标/README 以 $DEST/data 下的副本为准（部署后即使没有源码树也能重装）
DESKTOP_SRC="$DEST/data/paperviewer-audiobook.desktop"
ICON_SRC="$DEST/data/paperviewer-audiobook.svg"
[ -f "$DESKTOP_SRC" ] || DESKTOP_SRC="$SRC/data/paperviewer-audiobook.desktop"
[ -f "$ICON_SRC" ] || ICON_SRC="$SRC/data/paperviewer-audiobook.svg"

echo "== 启动器 =="
chmod 755 "$DEST/app/audiobook/app.py"
ln -sf "$DEST/app/audiobook/app.py" /usr/bin/paperviewer-audiobook

echo "== 菜单项与图标 =="
install -m 644 "$DESKTOP_SRC" /usr/share/applications/paperviewer-audiobook.desktop
install -m 644 "$ICON_SRC" /usr/share/icons/hicolor/scalable/apps/paperviewer-audiobook.svg
install -m 644 "$ICON_SRC" /usr/share/pixmaps/paperviewer-audiobook.svg
update-desktop-database /usr/share/applications 2>/dev/null || true
gtk-update-icon-cache -f -t /usr/share/icons/hicolor 2>/dev/null || true

echo "== 桌面快捷方式（所有普通用户） =="
for h in /home/*; do
    [ -d "$h/Desktop" ] || continue
    u="$(basename "$h")"
    [ "$u" = "lost+found" ] && continue
    install -m 755 "$DESKTOP_SRC" "$h/Desktop/paperviewer-audiobook.desktop"
    chown "$u:$u" "$h/Desktop/paperviewer-audiobook.desktop" 2>/dev/null || true
done

echo "== 命令行入口自检 =="
[ -d "$DEST/site" ] && python3 -c "import sys; sys.path.insert(0,'$DEST/site'); import numpy, sherpa_onnx; print('numpy', numpy.__version__, '/ sherpa_onnx', sherpa_onnx.__version__ if hasattr(sherpa_onnx,'__version__') else 'ok')"

if [ "$FIRSTRUN" = "1" ]; then
    echo "== 布置一次性首启自检 =="
    touch "$DEST/.firstrun"
    for h in /home/*; do
        [ -d "$h/.config" ] || continue
        u="$(basename "$h")"
        mkdir -p "$h/.config/autostart"
        cat > "$h/.config/autostart/zzz-audiobook-firstrun.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Audiobook first-run self test
Comment=One-shot self test, removes itself after running
Exec=/opt/audiobook/tests/firstrun-smoke.sh
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
        chown -R "$u:$u" "$h/.config/autostart" 2>/dev/null || true
    done
fi

echo "== 完成 =="
ls -l /usr/bin/paperviewer-audiobook /usr/share/applications/paperviewer-audiobook.desktop
