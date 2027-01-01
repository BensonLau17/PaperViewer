#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PaperViewer 入口。

用法：
    paperviewer [文件]          打开指定文件
    paperviewer --version
    paperviewer --formats       列出支持的格式与可用引擎
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _print_info():
    import pv
    print("PaperViewer v%s" % pv.__version__)
    print("格式：PDF / EPUB / MOBI / AZW3 / CHM")
    try:
        import pymupdf
        print("PDF 引擎：PyMuPDF", getattr(pymupdf, "__version__", ""))
    except Exception:
        print("PDF 引擎：PyMuPDF 不可用")
    try:
        import pypdfium2
        print("PDF 引擎：pypdfium2", getattr(pypdfium2, "V_PYPDFIUM2", ""))
    except Exception:
        print("PDF 引擎：pypdfium2 不可用")
    for mod, label in (("ebooklib", "EPUB"), ("bs4", "HTML 解析")):
        try:
            __import__(mod)
            print("%s：%s 可用" % (label, mod))
        except Exception:
            print("%s：%s 不可用" % (label, mod))
    import shutil
    print("CHM：7z ->", shutil.which("7z") or shutil.which("7za") or "未安装")


def main():
    argv = sys.argv[1:]
    import pv
    if "--version" in argv:
        print("PaperViewer v%s" % pv.__version__)
        return 0
    if "--formats" in argv:
        _print_info()
        return 0

    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("PaperViewer")
    app.setApplicationVersion(pv.__version__)
    app.setApplicationDisplayName("PaperViewer")
    app.setOrganizationName("DarkBlueLinux")
    app.setWindowIcon(_load_icon())

    from pv.ui import MainWindow
    win = MainWindow()
    win.show()

    files = [a for a in argv if not a.startswith("-")]
    if files:
        win.open_file(os.path.abspath(files[0]))

    return app.exec_()


def _load_icon():
    from PyQt5.QtGui import QIcon
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "data", "paperviewer.svg"),
              "/usr/share/icons/hicolor/scalable/apps/paperviewer.svg",
              "/usr/share/pixmaps/paperviewer.svg"):
        if os.path.exists(p):
            return QIcon(p)
    return QIcon()


if __name__ == "__main__":
    sys.exit(main())
