# -*- coding: utf-8 -*-
"""PaperViewer 主界面：左侧目录 + 右侧 PDF 画布 / WebEngine 视图。"""

import hashlib
import os
import shutil

from PyQt5.QtCore import Qt, QRectF, pyqtSignal, QUrl, QTimer
from PyQt5.QtGui import QImage, QPainter, QColor, QFont
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QToolBar, QAction, QFileDialog, QTreeWidget,
    QTreeWidgetItem, QStackedWidget, QScrollArea, QWidget, QLabel, QMessageBox,
    QLineEdit, QInputDialog, QSizePolicy, QShortcut
)
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings

from .books import open_book, PdfBook, HtmlBook

DPI = 96.0 / 72.0


def cache_dir_for(path):
    h = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]
    base = os.path.join(os.path.expanduser("~"), ".cache", "paperviewer", h)
    return base


# --------------------------------------------------------------------------- #
# PDF 画布（只渲染可见页）
# --------------------------------------------------------------------------- #
class PdfCanvas(QWidget):
    pageChanged = pyqtSignal(int)

    def __init__(self, book, parent=None):
        QWidget.__init__(self, parent)
        self.book = book
        self.zoom = 1.0
        self.margin = 14
        self.spacing = 14
        self._sizes = []          # (w, h) 像素
        self._cache = {}
        self._cache_order = []
        self._current = 0
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self._recompute()

    # ---- 布局 ------------------------------------------------------------- #
    def _recompute(self):
        self._sizes = []
        for i in range(self.book.page_count):
            w, h = self.book.page_size(i)
            self._sizes.append((w * self.zoom * DPI, h * self.zoom * DPI))
        self._cache.clear()
        self._cache_order = []
        if self._sizes:
            self.setFixedSize(int(max(s[0] for s in self._sizes) + self.margin * 2),
                              int(self._content_height()))
        self.update()

    def _content_height(self):
        if not self._sizes:
            return 0
        return sum(s[1] for s in self._sizes) + \
            self.spacing * (len(self._sizes) - 1) + self.margin * 2

    def _page_top(self, index):
        y = self.margin
        for i in range(index):
            y += self._sizes[i][1] + self.spacing
        return y

    # ---- 渲染 ------------------------------------------------------------- #
    def _image(self, index):
        if index in self._cache:
            return self._cache[index]
        img = self.book.render(index, self.zoom * DPI)
        self._cache[index] = img
        self._cache_order.append(index)
        while len(self._cache_order) > 12:
            old = self._cache_order.pop(0)
            self._cache.pop(old, None)
        return img

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0x4A, 0x4A, 0x4A))
        if not self._sizes:
            return
        area = ev.rect()
        y = self.margin
        maxw = max(s[0] for s in self._sizes)
        for i, (w, h) in enumerate(self._sizes):
            top = y
            if top + h >= area.top() and top <= area.bottom():
                x = self.margin + (maxw - w) / 2.0
                img = self._image(i)
                p.drawImage(QRectF(x, top, w, h), img)
                p.setPen(QColor(0x2B, 0x2B, 0x2B))
                p.drawRect(QRectF(x - 0.5, top - 0.5, w + 1, h + 1))
            y += h + self.spacing
        p.end()

    # ---- 交互 ------------------------------------------------------------- #
    def set_zoom(self, z):
        z = max(0.2, min(6.0, z))
        if abs(z - self.zoom) < 1e-6:
            return
        self.zoom = z
        self._recompute()

    def page_at(self, scroll_y):
        y = self.margin
        for i, (_w, h) in enumerate(self._sizes):
            if scroll_y < y + h:
                return i
            y += h + self.spacing
        return max(0, len(self._sizes) - 1)

    def top_of(self, index):
        return self._page_top(index)

    def page_count(self):
        return self.book.page_count


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.book = None
        self.workdir = None
        self.pdf_canvas = None
        self._chapter = 0
        self._pdf_index = 0

        self.setWindowTitle("PaperViewer")
        self.resize(1180, 800)

        self._build_ui()
        self._build_toolbar()
        self._build_shortcuts()
        self.statusBar().showMessage("就绪 —— 打开 PDF / EPUB / MOBI / AZW3 / CHM")

    # ---- 构建 ------------------------------------------------------------- #
    def _build_ui(self):
        self.toc = QTreeWidget()
        self.toc.setHeaderHidden(True)
        self.toc.setMinimumWidth(240)
        self.toc.setMaximumWidth(360)
        self.toc.itemActivated.connect(self._on_toc_activated)
        self.toc.itemClicked.connect(self._on_toc_activated)

        self.web = QWebEngineView()
        s = self.web.settings()
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
        s.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        s.setAttribute(QWebEngineSettings.PluginsEnabled, False)
        s.setAttribute(QWebEngineSettings.PdfViewerEnabled, False)
        self.web.loadFinished.connect(self._on_web_loaded)

        self.pdf_scroll = QScrollArea()
        self.pdf_scroll.setWidgetResizable(False)
        self.pdf_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.pdf_scroll.verticalScrollBar().valueChanged.connect(
            self._on_pdf_scrolled)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.pdf_scroll)   # 0
        self.stack.addWidget(self.web)          # 1

        from PyQt5.QtWidgets import QSplitter
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.toc)
        self.splitter.addWidget(self.stack)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([260, 920])
        self.setCentralWidget(self.splitter)

        self.page_label = QLabel("")
        self.statusBar().addPermanentWidget(self.page_label)

    def _build_toolbar(self):
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        self.addToolBar(tb)

        def act(text, slot, tip=""):
            a = QAction(text, self)
            if tip:
                a.setToolTip(tip)
            a.triggered.connect(slot)
            tb.addAction(a)
            return a

        act("打开", self.open_dialog, "打开文件 (Ctrl+O)")
        tb.addSeparator()
        self.act_toc = act("目录", self.toggle_toc, "显示/隐藏目录 (F5)")
        tb.addSeparator()
        self.act_prev = act("上一章", self.prev_chapter, "上一章 / 上一页 (Ctrl+PgUp)")
        self.act_next = act("下一章", self.next_chapter, "下一章 / 下一页 (Ctrl+PgDn)")
        tb.addSeparator()
        self.act_zin = act("放大", self.zoom_in, "放大 (Ctrl++)")
        self.act_zout = act("缩小", self.zoom_out, "缩小 (Ctrl+-)")
        self.act_zfit = act("适合宽度", self.zoom_fit, "适合宽度 (Ctrl+0)")
        tb.addSeparator()
        self.act_goto = act("跳转", self.goto, "跳转到页/章节 (Ctrl+G)")
        tb.addSeparator()

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("搜索页面文字…")
        self.search_box.setFixedWidth(200)
        self.search_box.returnPressed.connect(self.do_search)
        tb.addWidget(self.search_box)
        act("搜索", self.do_search, "搜索 (Ctrl+F)")
        tb.addSeparator()
        act("关于", self.show_about, "关于 PaperViewer")

        self._update_actions()

    def _build_shortcuts(self):
        for seq, slot in (
            ("Ctrl+O", self.open_dialog),
            ("Ctrl+PgUp", self.prev_chapter),
            ("Ctrl+PgDown", self.next_chapter),
            ("Ctrl+=", self.zoom_in),
            ("Ctrl++", self.zoom_in),
            ("Ctrl+-", self.zoom_out),
            ("Ctrl+0", self.zoom_fit),
            ("Ctrl+G", self.goto),
            ("Ctrl+F", lambda: self.search_box.setFocus()),
            ("F5", self.toggle_toc),
        ):
            QShortcut(seq, self, activated=slot)

    def _update_actions(self):
        has = self.book is not None
        for a in (self.act_prev, self.act_next, self.act_zin,
                  self.act_zout, self.act_zfit, self.act_goto):
            a.setEnabled(has)
        is_pdf = isinstance(self.book, PdfBook)
        self.act_prev.setText("上一页" if is_pdf else "上一章")
        self.act_next.setText("下一页" if is_pdf else "下一章")

    # ---- 关于 ------------------------------------------------------------- #
    def show_about(self):
        from . import __version__, __author__, __email__, __license__

        text = (
            "<h2>PaperViewer v%s</h2>"
            "<p>支持 PDF / EPUB / MOBI / AZW3 / CHM 的电子书阅读器。</p>"
            "<p><b>作者：</b>%s &lt;%s&gt;</p>"
            "<p><b>许可：</b>%s<br>"
            "GNU Affero General Public License, version 3 or later。</p>"
            % (__version__, __author__, __email__, __license__)
        )
        QMessageBox.about(self, "关于 PaperViewer", text)

    # ---- 打开 ------------------------------------------------------------- #
    def open_dialog(self):
        filt = ("电子书 (*.pdf *.epub *.mobi *.azw3 *.azw *.prc *.chm);;"
                "PDF (*.pdf);;EPUB (*.epub);;MOBI/AZW3 (*.mobi *.azw3 *.azw *.prc);;"
                "CHM (*.chm);;所有文件 (*)")
        path, _ = QFileDialog.getOpenFileName(self, "打开文件", os.path.expanduser("~"), filt)
        if path:
            self.open_file(path)

    def open_file(self, path):
        if not os.path.exists(path):
            QMessageBox.warning(self, "PaperViewer", "文件不存在：\n%s" % path)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage("正在解析：%s" % os.path.basename(path))
        QApplication.processEvents()
        try:
            self._close_book()
            workdir = cache_dir_for(path)
            if os.path.isdir(workdir):
                shutil.rmtree(workdir, ignore_errors=True)
            os.makedirs(workdir, exist_ok=True)
            book = open_book(path, workdir)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "打开失败",
                                 "无法解析该文件：\n%s\n\n%s" % (path, e))
            self.statusBar().showMessage("打开失败")
            return
        QApplication.restoreOverrideCursor()

        self.book = book
        self.workdir = workdir
        self._populate_toc()

        if isinstance(book, PdfBook):
            self.pdf_canvas = PdfCanvas(book)
            old = self.pdf_scroll.takeWidget()
            if old is not None:
                old.deleteLater()
            self.pdf_scroll.setWidget(self.pdf_canvas)
            self.stack.setCurrentIndex(0)
            self.zoom_fit()
            self._goto_pdf_page(0)
        else:
            self.stack.setCurrentIndex(1)
            self._chapter = max(0, getattr(book, "start", 0))
            self._load_chapter(self._chapter)

        title = book.title or os.path.basename(path)
        self.setWindowTitle("%s — PaperViewer" % title)
        self._update_actions()
        self.statusBar().showMessage("已打开：%s" % os.path.basename(path), 5000)

    def _close_book(self):
        if self.book is not None:
            try:
                self.book.close()
            except Exception:
                pass
        self.book = None
        self.pdf_canvas = None
        self.toc.clear()

    # ---- 目录 ------------------------------------------------------------- #
    def _populate_toc(self):
        self.toc.clear()
        self._nav_items = []
        if self.book is None:
            return
        stack = []
        for entry in self.book.toc:
            title, target = entry[0], entry[1]
            depth = entry[2] if len(entry) > 2 else 0
            while len(stack) > depth:
                stack.pop()
            parent = stack[-1] if stack else self.toc
            it = QTreeWidgetItem(parent, [title or "(无标题)"])
            it.setData(0, Qt.UserRole, target)
            it.setData(0, Qt.UserRole + 1, len(self._nav_items))
            self._nav_items.append(it)
            stack.append(it)
        self.toc.expandAll()
        if self._nav_items:
            self.toc.setCurrentItem(self._nav_items[0])

    def toggle_toc(self):
        self.toc.setVisible(not self.toc.isVisible())

    def _on_toc_activated(self, item, _col=0):
        if self.book is None or item is None:
            return
        target = item.data(0, Qt.UserRole)
        if isinstance(self.book, PdfBook):
            page = int(target) if isinstance(target, int) else 0
            self._goto_pdf_page(max(0, min(page, self.book.page_count - 1)))
        else:
            idx = item.data(0, Qt.UserRole + 1)
            if idx is None:
                idx = 0
            self._chapter = int(idx)
            self._load_chapter(self._chapter)

    # ---- PDF 导航 --------------------------------------------------------- #
    def _goto_pdf_page(self, index):
        if self.pdf_canvas is None:
            return
        y = self.pdf_canvas.top_of(index)
        self.pdf_scroll.verticalScrollBar().setValue(int(y))
        self._set_page_label(index)

    def _on_pdf_scrolled(self, value):
        if self.pdf_canvas is None:
            return
        idx = self.pdf_canvas.page_at(value)
        if idx != getattr(self, "_pdf_index", -1):
            self._pdf_index = idx
            self._set_page_label(idx)

    def _set_page_label(self, index):
        if isinstance(self.book, PdfBook):
            self.page_label.setText("第 %d / %d 页"
                                    % (index + 1, self.book.page_count))

    # ---- HTML 导航 -------------------------------------------------------- #
    def _load_chapter(self, idx):
        if self.book is None or not self.book.toc:
            return
        idx = max(0, min(idx, len(self.book.toc) - 1))
        self._chapter = idx
        target = self.book.entry_path(idx)
        path, _, anchor = target.rpartition("#")
        if not path:
            path, anchor = target, ""
        url = QUrl.fromLocalFile(os.path.abspath(path))
        if anchor:
            url.setFragment(anchor)
        self.web.load(url)
        title = self.book.toc[idx][0]
        self.page_label.setText("章节 %d / %d：%s"
                                % (idx + 1, len(self.book.toc), title[:40]))
        if 0 <= idx < len(getattr(self, "_nav_items", [])):
            it = self._nav_items[idx]
            self.toc.setCurrentItem(it)
            self.toc.scrollToItem(it)

    def _on_web_loaded(self, ok):
        if not ok:
            self.statusBar().showMessage("页面加载失败", 4000)

    # ---- 通用动作 --------------------------------------------------------- #
    def prev_chapter(self):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook):
            self._goto_pdf_page(max(0, self._pdf_index - 1))
        else:
            self._load_chapter(self._chapter - 1)

    def next_chapter(self):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook):
            self._goto_pdf_page(min(self.book.page_count - 1, self._pdf_index + 1))
        else:
            self._load_chapter(self._chapter + 1)

    def zoom_in(self):
        self._zoom_by(1.2)

    def zoom_out(self):
        self._zoom_by(1 / 1.2)

    def _zoom_by(self, factor):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook) and self.pdf_canvas is not None:
            bar = self.pdf_scroll.verticalScrollBar()
            anchor = bar.value()
            self.pdf_canvas.set_zoom(self.pdf_canvas.zoom * factor)
            QTimer.singleShot(0, lambda: bar.setValue(int(anchor * factor)))
        else:
            z = self.web.zoomFactor()
            self.web.setZoomFactor(max(0.3, min(5.0, z * factor)))

    def zoom_fit(self):
        if isinstance(self.book, PdfBook) and self.pdf_canvas is not None:
            w, _h = self.book.page_size(0)
            avail = max(200, self.pdf_scroll.viewport().width() - 60)
            z = avail / (w * DPI)
            self.pdf_canvas.set_zoom(z)
        elif self.book is not None:
            self.web.setZoomFactor(1.0)

    def goto(self):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook):
            n, ok = QInputDialog.getInt(self, "跳转", "页码：", 1, 1,
                                        self.book.page_count, 1)
            if ok:
                self._goto_pdf_page(n - 1)
        else:
            n, ok = QInputDialog.getInt(self, "跳转", "章节序号：",
                                        self._chapter + 1, 1,
                                        max(1, len(self.book.toc)), 1)
            if ok:
                self._load_chapter(n - 1)

    def do_search(self):
        text = self.search_box.text().strip()
        if not text or self.book is None:
            return
        if isinstance(self.book, PdfBook):
            hits = []
            try:
                for i in range(self.book.page_count):
                    page = self.book.doc[i]
                    if self.book.engine == "pymupdf":
                        if page.search_for(text):
                            hits.append(i)
            except Exception:
                pass
            if hits:
                self._goto_pdf_page(hits[0])
                self.statusBar().showMessage("在 %d 页中找到「%s」，已跳到第 %d 页"
                                             % (len(hits), text, hits[0] + 1), 6000)
            else:
                self.statusBar().showMessage("未找到「%s」" % text, 4000)
        else:
            self.web.findText(text)

    def closeEvent(self, ev):
        self._close_book()
        QMainWindow.closeEvent(self, ev)
