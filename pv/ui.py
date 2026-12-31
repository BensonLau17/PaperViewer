# -*- coding: utf-8 -*-
"""PaperViewer 主界面：书架页 + 多标签页，每本书一个 BookView。

每个 BookView 自带目录、PDF 画布或 WebEngine 视图，以及各自的阅读位置，
因此可以同时打开多本书并各自保持进度。
"""

import hashlib
import os
import shutil
import time

from PyQt5.QtCore import Qt, QRectF, pyqtSignal, QUrl, QTimer
from PyQt5.QtGui import QPainter, QColor
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QToolBar, QAction, QFileDialog, QTreeWidget,
    QTreeWidgetItem, QStackedWidget, QScrollArea, QWidget, QLabel, QMessageBox,
    QLineEdit, QInputDialog, QSizePolicy, QShortcut, QSplitter, QTabWidget,
    QListWidget, QListWidgetItem, QVBoxLayout, QHBoxLayout,
    QAbstractItemView, QMenu
)
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings

from .books import open_book, PdfBook
from .history import History

DPI = 96.0 / 72.0

# 探测滚动位置。scrollingElement 兼容标准模式与怪异模式。
_JS_PROBE = """
(function(){
  var el = document.scrollingElement || document.documentElement || document.body;
  if (!el) { return null; }
  return {top: el.scrollTop, h: el.scrollHeight, vh: el.clientHeight};
})()
"""


def _js_scroll_to(y):
    return """
(function(){
  var el = document.scrollingElement || document.documentElement || document.body;
  if (el) { el.scrollTop = %d; }
})()
""" % int(y)


def cache_dir_for(path):
    h = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]
    base = os.path.join(os.path.expanduser("~"), ".cache", "paperviewer", h)
    return base


# --------------------------------------------------------------------------- #
# PDF 画布（只渲染可见页）
# --------------------------------------------------------------------------- #
class PdfCanvas(QWidget):
    def __init__(self, book, parent=None):
        QWidget.__init__(self, parent)
        self.book = book
        self.zoom = 1.0
        self.margin = 14
        self.spacing = 14
        self._sizes = []          # (w, h) 像素
        self._cache = {}
        self._cache_order = []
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
# 单本书的视图
# --------------------------------------------------------------------------- #
class BookView(QWidget):
    """一本书的完整界面：目录 + PDF 画布 / WebEngine 视图。

    持有该书自己的 book 对象、工作目录与阅读位置，多个实例互不干扰。
    """

    statusMessage = pyqtSignal(str, int)
    pageLabelChanged = pyqtSignal(str)
    titleChanged = pyqtSignal(str)
    positionChanged = pyqtSignal(int)
    loadFailed = pyqtSignal(str, str)

    def __init__(self, path, parent=None):
        QWidget.__init__(self, parent)
        self.path = path
        self.book = None
        self.workdir = None
        self.pdf_canvas = None
        self._chapter = 0
        self._pdf_index = 0
        self._nav_items = []
        self._last_top = 0
        self._pager_guard = 0.0
        self._paging = False

        self._build_ui()

        # EPUB 等 HTML 书籍没有页码，靠轮询滚动位置实现跨章翻页。
        self._pager = QTimer(self)
        self._pager.setInterval(220)
        self._pager.timeout.connect(self._probe_scroll)

    # ---- 构建 ------------------------------------------------------------- #
    def _build_ui(self):
        self.toc = QTreeWidget()
        self.toc.setHeaderHidden(True)
        self.toc.setMinimumWidth(220)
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

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(self.toc)
        self.splitter.addWidget(self.stack)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([250, 900])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.splitter)

    # ---- 打开与关闭 ------------------------------------------------------- #
    def load(self, restore_position=None):
        """解析并显示书籍。restore_position 为上次阅读位置（页码或章节序号）。"""
        if not os.path.exists(self.path):
            raise RuntimeError("文件不存在：%s" % self.path)

        workdir = cache_dir_for(self.path)
        if os.path.isdir(workdir):
            shutil.rmtree(workdir, ignore_errors=True)
        os.makedirs(workdir, exist_ok=True)
        self.book = open_book(self.path, workdir)
        self.workdir = workdir

        self._populate_toc()
        start = 0 if restore_position is None else int(restore_position)

        if isinstance(self.book, PdfBook):
            self.pdf_canvas = PdfCanvas(self.book)
            old = self.pdf_scroll.takeWidget()
            if old is not None:
                old.deleteLater()
            self.pdf_scroll.setWidget(self.pdf_canvas)
            self.stack.setCurrentIndex(0)
            self._pager.stop()
            self.zoom_fit()
            self._goto_pdf_page(max(0, min(start, self.book.page_count - 1)))
        else:
            self.stack.setCurrentIndex(1)
            self._chapter = max(0, min(start, max(0, len(self.book.toc) - 1)))
            self._load_chapter(self._chapter)
            self._pager.start()

        title = self.book.title or os.path.basename(self.path)
        self.titleChanged.emit(title)
        return title

    def close_book(self):
        self._pager.stop()
        if self.book is not None:
            try:
                self.book.close()
            except Exception:
                pass
        self.book = None
        self.pdf_canvas = None

    def title(self):
        if self.book is not None and self.book.title:
            return self.book.title
        return os.path.basename(self.path)

    def position(self):
        """当前阅读位置：PDF 为页码下标，HTML 为章节序号。"""
        if self.book is None:
            return 0
        return self._pdf_index if isinstance(self.book, PdfBook) else self._chapter

    def is_pdf(self):
        return isinstance(self.book, PdfBook)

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
            self._chapter = int(idx or 0)
            self._load_chapter(self._chapter)

    # ---- PDF 导航 --------------------------------------------------------- #
    def _goto_pdf_page(self, index):
        if self.pdf_canvas is None:
            return
        y = self.pdf_canvas.top_of(index)
        self.pdf_scroll.verticalScrollBar().setValue(int(y))
        self._pdf_index = index
        self._set_page_label(index)
        self.positionChanged.emit(index)

    def _on_pdf_scrolled(self, value):
        if self.pdf_canvas is None:
            return
        idx = self.pdf_canvas.page_at(value)
        if idx != self._pdf_index:
            self._pdf_index = idx
            self._set_page_label(idx)
            self.positionChanged.emit(idx)

    def _set_page_label(self, index):
        if isinstance(self.book, PdfBook):
            self.pageLabelChanged.emit("第 %d / %d 页"
                                       % (index + 1, self.book.page_count))

    # ---- HTML 导航 -------------------------------------------------------- #
    def _load_chapter(self, idx, scroll_to_bottom=False):
        if self.book is None or not self.book.toc:
            return
        idx = max(0, min(idx, len(self.book.toc) - 1))
        self._chapter = idx
        self._paging = True
        target = self.book.entry_path(idx)
        path, _, anchor = target.rpartition("#")
        if not path:
            path, anchor = target, ""
        url = QUrl.fromLocalFile(os.path.abspath(path))
        if anchor:
            url.setFragment(anchor)
        self.web.load(url)
        self._scroll_to_bottom_on_load = scroll_to_bottom

        title = self.book.toc[idx][0]
        self.pageLabelChanged.emit("章节 %d / %d：%s"
                                   % (idx + 1, len(self.book.toc), title[:40]))
        if 0 <= idx < len(self._nav_items):
            it = self._nav_items[idx]
            self.toc.setCurrentItem(it)
            self.toc.scrollToItem(it)
        self.positionChanged.emit(idx)

    def _on_web_loaded(self, ok):
        if not ok:
            self._paging = False
            self.statusMessage.emit("页面加载失败", 4000)
            return
        # 刚加载完时忽略滚动探测，避免把初始位置误判成用户滚动。
        self._last_top = 0
        self._pager_guard = time.time() + 0.6
        if getattr(self, "_scroll_to_bottom_on_load", False):
            self._scroll_to_bottom_on_load = False
            QTimer.singleShot(120, lambda: self.web.page().runJavaScript(
                _js_scroll_to(1 << 28)))
        self._paging = False

    def _probe_scroll(self):
        """轮询滚动位置：滚到底自动进入下一章，滚到顶回到上一章。"""
        if self.book is None or self.is_pdf() or self._paging:
            return
        if time.time() < self._pager_guard:
            return
        self.web.page().runJavaScript(_JS_PROBE, self._on_probe)

    def _on_probe(self, info):
        if self.book is None or not isinstance(info, dict):
            return
        try:
            top = float(info.get("top", 0))
            h = float(info.get("h", 0))
            vh = float(info.get("vh", 0))
        except (TypeError, ValueError):
            return
        if h <= vh + 2:
            # 内容不足一屏，没有翻页可言。
            self._last_top = top
            return

        at_top = top <= 1
        at_bottom = top + vh >= h - 2
        moved_down = top > self._last_top
        moved_up = top < self._last_top
        self._last_top = top

        if at_bottom and moved_down and self._chapter < len(self.book.toc) - 1:
            self._load_chapter(self._chapter + 1)
        elif at_top and moved_up and self._chapter > 0:
            # 回到上一章时落在章末，才能继续往上翻。
            self._load_chapter(self._chapter - 1, scroll_to_bottom=True)

    # ---- 通用动作 --------------------------------------------------------- #
    def prev(self):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook):
            self._goto_pdf_page(max(0, self._pdf_index - 1))
        else:
            self._load_chapter(self._chapter - 1)

    def next(self):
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
            self.pdf_canvas.set_zoom(avail / (w * DPI))
        elif self.book is not None:
            self.web.setZoomFactor(1.0)

    def goto(self, parent):
        if self.book is None:
            return
        if isinstance(self.book, PdfBook):
            n, ok = QInputDialog.getInt(parent, "跳转", "页码：",
                                        self._pdf_index + 1, 1,
                                        self.book.page_count, 1)
            if ok:
                self._goto_pdf_page(n - 1)
        else:
            n, ok = QInputDialog.getInt(parent, "跳转", "章节序号：",
                                        self._chapter + 1, 1,
                                        max(1, len(self.book.toc)), 1)
            if ok:
                self._load_chapter(n - 1)

    def search(self, text, parent):
        if not text or self.book is None:
            return
        if isinstance(self.book, PdfBook):
            if self.book.engine != "pymupdf":
                self.statusMessage.emit("当前 PDF 引擎不支持文字搜索", 4000)
                return
            hits = []
            try:
                for i in range(self.book.page_count):
                    if self.book.doc[i].search_for(text):
                        hits.append(i)
            except Exception:
                pass
            if hits:
                self._goto_pdf_page(hits[0])
                self.statusMessage.emit(
                    "在 %d 页中找到「%s」，已跳到第 %d 页"
                    % (len(hits), text, hits[0] + 1), 6000)
            else:
                self.statusMessage.emit("未找到「%s」" % text, 4000)
        else:
            self.web.findText(text)


# --------------------------------------------------------------------------- #
# 书架页
# --------------------------------------------------------------------------- #
class ShelfPage(QWidget):
    """启动时显示的阅读历史页。"""

    bookChosen = pyqtSignal(str)

    def __init__(self, history, parent=None):
        QWidget.__init__(self, parent)
        self.history = history

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        # 标题行不再放「打开文件」按钮：工具栏上已有「打开」，避免重复入口。
        head = QHBoxLayout()
        title = QLabel("<h2 style='margin:0'>最近阅读</h2>")
        head.addWidget(title)
        head.addStretch(1)
        lay.addLayout(head)

        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.itemActivated.connect(self._on_activated)
        self.list.itemDoubleClicked.connect(self._on_activated)
        self.list.customContextMenuRequested.connect(self._on_context_menu)
        lay.addWidget(self.list, 1)

        self.empty_label = QLabel(
            "还没有阅读记录。\n\n点击工具栏的「打开」选择一本书，"
            "或者在命令行传入文件路径。")
        self.empty_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.empty_label, 1)

        self.refresh()

    def refresh(self):
        self.list.clear()
        entries = self.history.list_existing()
        self.list.setVisible(bool(entries))
        self.empty_label.setVisible(not entries)
        for e in entries:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("opened", 0)))
            kind = (e.get("kind") or "").upper()
            label = "%s\n%s   ·   %s" % (
                e.get("title") or os.path.basename(e["path"]),
                e["path"], when + (("   ·   " + kind) if kind else ""))
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, e["path"])
            it.setToolTip(e["path"])
            self.list.addItem(it)

    def _on_activated(self, item):
        if item is None:
            return
        self.bookChosen.emit(item.data(Qt.UserRole))

    def _on_context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        act_open = menu.addAction("打开")
        act_remove = menu.addAction("从历史中移除")
        chosen = menu.exec_(self.list.viewport().mapToGlobal(pos))
        if chosen == act_open:
            self.bookChosen.emit(item.data(Qt.UserRole))
        elif chosen == act_remove:
            self.history.remove(item.data(Qt.UserRole))
            self.refresh()


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        QMainWindow.__init__(self)
        self.history = History()

        self.setWindowTitle("PaperViewer")
        self.resize(1180, 800)

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(False)
        self.tabs.tabCloseRequested.connect(self._on_tab_close)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.setCentralWidget(self.tabs)

        self.page_label = QLabel("")
        self.statusBar().addPermanentWidget(self.page_label)

        # 工具栏必须先于第一个标签页建好：addTab 会触发 currentChanged，
        # 回调里要读写各动作。
        self._build_toolbar()
        self._build_shortcuts()

        self.shelf = ShelfPage(self.history)
        self.shelf.bookChosen.connect(self.open_file)
        self.tabs.addTab(self.shelf, "书架")
        # 书架页常驻，不允许关闭。
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().RightSide, None)

        self._update_actions()
        self.statusBar().showMessage("就绪 —— 打开 PDF / EPUB / MOBI / AZW3 / CHM")

    # ---- 构建 ------------------------------------------------------------- #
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
        self.act_toc = act("目录", self._on_toggle_toc, "显示/隐藏目录 (F5)")
        tb.addSeparator()
        self.act_prev = act("上一页", self._on_prev, "上一页 / 上一章 (Ctrl+PgUp)")
        self.act_next = act("下一页", self._on_next, "下一页 / 下一章 (Ctrl+PgDn)")
        tb.addSeparator()
        self.act_zin = act("放大", self._on_zoom_in, "放大 (Ctrl++)")
        self.act_zout = act("缩小", self._on_zoom_out, "缩小 (Ctrl+-)")
        self.act_zfit = act("适合宽度", self._on_zoom_fit, "适合宽度 (Ctrl+0)")
        tb.addSeparator()
        self.act_goto = act("跳转", self._on_goto, "跳转到页/章节 (Ctrl+G)")
        tb.addSeparator()

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("搜索页面文字…")
        self.search_box.setFixedWidth(200)
        self.search_box.returnPressed.connect(self._on_search)
        tb.addWidget(self.search_box)
        act("搜索", self._on_search, "搜索 (Ctrl+F)")
        tb.addSeparator()
        act("关于", self.show_about, "关于 PaperViewer")

    def _build_shortcuts(self):
        for seq, slot in (
            ("Ctrl+O", self.open_dialog),
            ("Ctrl+PgUp", self._on_prev),
            ("Ctrl+PgDown", self._on_next),
            ("Ctrl+=", self._on_zoom_in),
            ("Ctrl++", self._on_zoom_in),
            ("Ctrl+-", self._on_zoom_out),
            ("Ctrl+0", self._on_zoom_fit),
            ("Ctrl+G", self._on_goto),
            ("Ctrl+F", lambda: self.search_box.setFocus()),
            ("Ctrl+W", lambda: self._on_tab_close(self.tabs.currentIndex())),
            ("F5", self._on_toggle_toc),
        ):
            QShortcut(seq, self, activated=slot)

    def _update_actions(self):
        v = self.current_view()
        has = v is not None
        for a in (self.act_prev, self.act_next, self.act_zin,
                  self.act_zout, self.act_zfit, self.act_goto):
            a.setEnabled(has)
        is_pdf = has and v.is_pdf()
        self.act_prev.setText("上一页" if is_pdf else "上一章")
        self.act_next.setText("下一页" if is_pdf else "下一章")

    # ---- 标签页 ----------------------------------------------------------- #
    def current_view(self):
        w = self.tabs.currentWidget()
        return w if isinstance(w, BookView) else None

    def _view_index(self, path):
        ap = os.path.abspath(path)
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, BookView) and os.path.abspath(w.path) == ap:
                return i
        return -1

    def _on_tab_changed(self, _index):
        v = self.current_view()
        self._update_actions()
        if v is None:
            self.page_label.setText("")
            self.setWindowTitle("PaperViewer")
            self.shelf.refresh()
        else:
            self.setWindowTitle("%s — PaperViewer" % v.title())

    def _on_tab_close(self, index):
        if index <= 0:
            return          # 书架页不可关闭
        w = self.tabs.widget(index)
        if not isinstance(w, BookView):
            return
        self.history.update_position(w.path, w.position())
        w.close_book()
        self.tabs.removeTab(index)
        w.deleteLater()
        self._update_actions()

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
        paths, _ = QFileDialog.getOpenFileNames(
            self, "打开文件", os.path.expanduser("~"), filt)
        for path in paths:
            self.open_file(path)

    def open_file(self, path):
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            QMessageBox.warning(self, "PaperViewer",
                                "文件不存在或不是普通文件：\n%s" % path)
            return

        # 已经打开的书直接切到对应标签页，不重复解析。
        idx = self._view_index(path)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.statusBar().showMessage("正在解析：%s" % os.path.basename(path))
        QApplication.processEvents()

        view = BookView(path, self)
        entry = self.history.get(path)
        restore = entry.get("position") if entry else None
        try:
            title = view.load(restore_position=restore)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            view.deleteLater()
            QMessageBox.critical(self, "打开失败",
                                 "无法解析该文件：\n%s\n\n%s" % (path, e))
            self.statusBar().showMessage("打开失败")
            return
        QApplication.restoreOverrideCursor()

        view.statusMessage.connect(self.statusBar().showMessage)
        view.pageLabelChanged.connect(self.page_label.setText)
        view.positionChanged.connect(
            lambda pos, p=path: self.history.update_position(p, pos))

        kind = "pdf" if view.is_pdf() else "html"
        self.history.touch(path, title=title, kind=kind, position=view.position())

        idx = self.tabs.addTab(view, os.path.basename(path))
        self.tabs.setTabToolTip(idx, path)
        self.tabs.setCurrentIndex(idx)
        self._update_actions()
        self.statusBar().showMessage("已打开：%s" % os.path.basename(path), 5000)

    # ---- 动作转发到当前视图 ------------------------------------------------ #
    def _on_toggle_toc(self):
        v = self.current_view()
        if v is not None:
            v.toggle_toc()

    def _on_prev(self):
        v = self.current_view()
        if v is not None:
            v.prev()

    def _on_next(self):
        v = self.current_view()
        if v is not None:
            v.next()

    def _on_zoom_in(self):
        v = self.current_view()
        if v is not None:
            v.zoom_in()

    def _on_zoom_out(self):
        v = self.current_view()
        if v is not None:
            v.zoom_out()

    def _on_zoom_fit(self):
        v = self.current_view()
        if v is not None:
            v.zoom_fit()

    def _on_goto(self):
        v = self.current_view()
        if v is not None:
            v.goto(self)

    def _on_search(self):
        v = self.current_view()
        if v is not None:
            v.search(self.search_box.text().strip(), self)

    # ---- 退出 ------------------------------------------------------------- #
    def closeEvent(self, ev):
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, BookView):
                self.history.update_position(w.path, w.position())
                w.close_book()
        QMainWindow.closeEvent(self, ev)
