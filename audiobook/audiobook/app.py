#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PaperViewer 有声书入口。

在 PaperViewer 主窗口右侧停靠一个“有声书”面板：
    paperviewer-audiobook [文件]
    paperviewer-audiobook --no-panel [文件]     仅作为普通 PaperViewer 启动
"""

import os
import sys

# 用 realpath：/usr/bin/paperviewer-audiobook 是指向本文件的符号链接
APP_DIR = os.path.dirname(os.path.realpath(__file__))        # /opt/audiobook/app/audiobook
SITE_DIR = os.path.normpath(os.path.join(APP_DIR, "..", "..", "site"))
PV_DIR = os.environ.get("PV_DIR", "/opt/paperviewer")


def _setup_path():
    # 离线依赖（numpy / sherpa_onnx）优先，其次 PaperViewer 本体与 PaperViewer 扩展
    app_parent = os.path.dirname(APP_DIR)
    for p in (app_parent, PV_DIR, SITE_DIR):
        if p and os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)


_setup_path()

from PyQt5.QtCore import Qt, QTimer            # noqa: E402
from PyQt5.QtGui import QIcon                  # noqa: E402
from PyQt5.QtWidgets import (                  # noqa: E402
    QApplication, QDockWidget, QToolBar, QAction, QShortcut, QMainWindow
)


def _icon():
    here = APP_DIR
    for p in (os.path.join(here, "..", "..", "data", "paperviewer-audiobook.svg"),
              os.path.join(here, "..", "data", "paperviewer-audiobook.svg"),
              "/usr/share/icons/hicolor/scalable/apps/paperviewer-audiobook.svg",
              "/usr/share/icons/hicolor/scalable/apps/paperviewer.svg",
              "/usr/share/pixmaps/paperviewer.svg"):
        p = os.path.abspath(p)
        if os.path.exists(p):
            return QIcon(p)
    return QIcon()


def build_window(enable_panel=True):
    import pv.ui as pvui
    from audiobook.panel import AudioBookPanel

    class AudioBookWindow(pvui.MainWindow):
        """PaperViewer 主窗口 + 右侧“有声书”停靠面板。"""

        def __init__(self):
            pvui.MainWindow.__init__(self)
            self._ab_panel = None
            self._ab_dock = None
            if not enable_panel:
                return
            try:
                self._init_audiobook()
            except Exception as e:       # 面板出错不影响正常阅读
                import traceback
                traceback.print_exc()
                self.statusBar().showMessage("有声书面板加载失败：%s" % e, 8000)

        def _init_audiobook(self):
            self._ab_panel = AudioBookPanel(self)
            dock = QDockWidget("有声书 · 离线情感朗读", self)
            dock.setObjectName("audiobookDock")
            dock.setWidget(self._ab_panel)
            dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
            dock.setFeatures(QDockWidget.DockWidgetMovable |
                             QDockWidget.DockWidgetClosable |
                             QDockWidget.DockWidgetFloatable)
            self.addDockWidget(Qt.RightDockWidgetArea, dock)
            self._ab_dock = dock
            self.resizeDocks([dock], [350], Qt.Horizontal)

            # 工具栏入口：插到“关于”之前
            tb = self.findChild(QToolBar)
            self.act_ab = QAction("朗读", self)
            self.act_ab.setToolTip("显示有声书面板 / 开始或暂停朗读 (F9)")
            self.act_ab.triggered.connect(self._on_ab_toggle)
            if tb is not None:
                tb.addSeparator()
                tb.addAction(self.act_ab)
            QShortcut("F9", self, activated=self._on_ab_focus)
            QShortcut("Ctrl+Alt+P", self, activated=self._on_ab_play_pause)

            # 切换标签页 → 通知面板（换书时停止并作废旧脚本）
            self.tabs.currentChanged.connect(self._on_ab_tab_changed)

        # ---- 动作 -------------------------------------------------------- #
        def _on_ab_toggle(self):
            if self._ab_dock is None:
                return
            self._ab_dock.setVisible(not self._ab_dock.isVisible())
            if self._ab_dock.isVisible() and self._ab_panel is not None:
                self._ab_panel.on_tab_changed()

        def _on_ab_focus(self):
            if self._ab_dock is not None and not self._ab_dock.isVisible():
                self._ab_dock.setVisible(True)
            if self._ab_panel is not None:
                self._ab_panel.on_tab_changed()
                self._ab_panel.setFocus()

        def _on_ab_play_pause(self):
            if self._ab_panel is not None:
                if self._ab_dock is not None and not self._ab_dock.isVisible():
                    self._ab_dock.setVisible(True)
                self._ab_panel.toggle_play()

        def _on_ab_tab_changed(self, _idx):
            if self._ab_panel is not None:
                self._ab_panel.on_tab_changed()

        def open_file(self, path):
            ok = pvui.MainWindow.open_file(self, path)
            # 打开新书后刷新面板（currentChanged 一般已经触发过）
            if self._ab_panel is not None:
                QTimer.singleShot(0, self._ab_panel.on_tab_changed)
            return ok

        def closeEvent(self, ev):
            if self._ab_panel is not None:
                try:
                    self._ab_panel.shutdown()
                except Exception:
                    pass
            pvui.MainWindow.closeEvent(self, ev)

    return AudioBookWindow


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--version" in argv:
        import audiobook
        print("PaperViewer 有声书 v%s" % audiobook.__version__)
        return 0
    if "--help" in argv or "-h" in argv:
        print("用法：paperviewer-audiobook [书籍文件]")
        print("      paperviewer-audiobook --no-panel [书籍文件]   以普通 PaperViewer 启动")
        print("      paperviewer-audiobook --batch ...             命令行批处理（见 audiobook/cli.py）")
        return 0

    no_panel = "--no-panel" in argv
    files = [a for a in argv[1:] if not a.startswith("-")]

    if "--batch" in argv:
        from audiobook import cli
        rest = argv[argv.index("--batch") + 1:]
        return cli.main(rest)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("paperviewer-audiobook")
    app.setApplicationVersion("1.0")
    app.setApplicationDisplayName("")      # 窗口标题由 PaperViewer 自己维护，避免重复后缀
    app.setOrganizationName("DarkBlueLinux")
    app.setDesktopFileName("paperviewer-audiobook")
    app.setWindowIcon(_icon())

    Window = build_window(enable_panel=not no_panel)
    win = Window()
    win.show()
    if files:
        win.open_file(os.path.abspath(files[0]))
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
