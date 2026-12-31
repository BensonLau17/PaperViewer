# -*- coding: utf-8 -*-
"""PaperViewer 功能自检：多标签页、阅读历史、EPUB 跨章翻页。

在虚拟机内运行：
    python3 tests/test_features.py
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication

QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
app = QApplication(sys.argv)

from pv.ui import MainWindow, BookView
from pv.history import History

FAILS = []
CHECKS = [0]


def ok(cond, what):
    CHECKS[0] += 1
    print("  %s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        FAILS.append(what)


def find_books():
    """找一个 EPUB 和一个 PDF 作为测试样本。"""
    cands = []
    for root in ("/home/lhy/paperviewer-samples", "/home/lhy", "/home/lhy/Desktop"):
        if not os.path.isdir(root):
            continue
        for dp, _dn, fn in os.walk(root):
            for f in fn:
                low = f.lower()
                if low.endswith(".epub") or low.endswith(".pdf"):
                    cands.append(os.path.join(dp, f))
            if len(cands) > 40:
                break
    epub = next((c for c in cands if c.lower().endswith(".epub")), None)
    pdf = next((c for c in cands if c.lower().endswith(".pdf")), None)
    return epub, pdf


print("=== 1. 阅读历史 ===")
tmp_hist = os.path.join(tempfile.gettempdir(), "pv-selftest-history.json")
if os.path.exists(tmp_hist):
    os.remove(tmp_hist)
h = History(tmp_hist)
ok(len(h.entries) == 0, "初始为空")
h.touch("/tmp/x.pdf", title="甲", kind="pdf", position=5)
h.touch("/tmp/y.epub", title="乙", kind="html", position=2)
ok(len(h.entries) == 2, "写入两条")
ok(h.get("/tmp/x.pdf")["position"] == 5, "位置写入正确")
h.update_position("/tmp/x.pdf", 9)
ok(h.get("/tmp/x.pdf")["position"] == 9, "位置更新")
h2 = History(tmp_hist)
ok(len(h2.entries) == 2, "重新载入后仍为两条")
ok(h2.get("/tmp/x.pdf")["position"] == 9, "重新载入后位置保持")
ok(h2.get("/tmp/x.pdf")["title"] == "甲", "标题保持")
ok(h2.remove("/tmp/y.epub"), "移除成功")
ok(len(h2.entries) == 1, "移除后剩一条")
# 损坏文件不应让载入崩溃
with open(tmp_hist, "w") as f:
    f.write("{ 不是 JSON")
h3 = History(tmp_hist)
ok(len(h3.entries) == 0, "损坏文件不崩溃且视为空")
with open(tmp_hist, "w", encoding="utf-8") as f:
    f.write('{"books":[{"path":"/x.pdf","position":"abc","opened":"zz"}]}')
h4 = History(tmp_hist)
ok(len(h4.entries) == 0, "字段类型损坏不崩溃且跳过该条")

print("=== 2. 窗口与书架 ===")
win = MainWindow()
win.history = History(tmp_hist)
win.shelf.history = win.history
win.shelf.refresh()
ok(win.tabs.count() == 1, "启动时只有书架一个标签页")
ok(win.current_view() is None, "当前视图为空")
ok(win.tabs.tabText(0) == "书架", "首个标签为书架")

epub, pdf = find_books()
print("  样本 EPUB:", epub)
print("  样本 PDF :", pdf)

print("=== 3. 多本书同时打开 ===")
if epub and pdf:
    win.open_file(epub)
    ok(win.tabs.count() == 2, "打开 EPUB 后 2 个标签页")
    ok(isinstance(win.current_view(), BookView), "当前视图是 BookView")
    v1 = win.current_view()

    win.open_file(pdf)
    ok(win.tabs.count() == 3, "再打开 PDF 后 3 个标签页")
    v2 = win.current_view()
    ok(v2 is not v1, "两个视图是不同实例")

    # 重复打开同一本应切回已有标签页，不新增
    win.open_file(epub)
    ok(win.tabs.count() == 3, "重复打开不新增标签页")
    ok(win.current_view() is v1, "重复打开切回原标签页")

    # 两本书各自持有独立状态
    ok(v1.path != v2.path, "两本书路径不同")
    ok(v1.book is not None and v2.book is not None, "两本书都已解析")

    print("=== 4. EPUB 跨章翻页 ===")
    win.tabs.setCurrentWidget(v1)
    if not v1.is_pdf() and len(v1.book.toc) > 1:
        v1._chapter = 0
        total = len(v1.book.toc)
        ok(total > 1, "EPUB 章节数 > 1（%d）" % total)

        # 模拟滚到底部且向下滚动 → 应进入下一章
        v1._paging = False
        v1._pager_guard = 0
        v1._last_top = 100
        v1._on_probe({"top": 9999, "h": 10000, "vh": 500})
        ok(v1._chapter == 1, "滚到底进入下一章（现为 %d）" % v1._chapter)

        # 模拟滚到顶部且向上滚动 → 应回到上一章
        v1._paging = False
        v1._pager_guard = 0
        v1._last_top = 500
        v1._on_probe({"top": 0, "h": 10000, "vh": 500})
        ok(v1._chapter == 0, "滚到顶回到上一章（现为 %d）" % v1._chapter)

        # 停在底部但没有继续向下滚 → 不应触发
        v1._paging = False
        v1._pager_guard = 0
        v1._chapter = 0
        v1._last_top = 9999
        v1._on_probe({"top": 9999, "h": 10000, "vh": 500})
        ok(v1._chapter == 0, "停在底部不重复触发")

        # 内容不足一屏 → 不触发
        v1._paging = False
        v1._pager_guard = 0
        v1._chapter = 0
        v1._last_top = 0
        v1._on_probe({"top": 0, "h": 400, "vh": 500})
        ok(v1._chapter == 0, "内容不足一屏不触发")

        # 已是第一章时滚到顶 → 不越界
        v1._paging = False
        v1._pager_guard = 0
        v1._chapter = 0
        v1._last_top = 300
        v1._on_probe({"top": 0, "h": 10000, "vh": 500})
        ok(v1._chapter == 0, "首章滚到顶不越界")

        # 已是最后一章时滚到底 → 不越界
        v1._paging = False
        v1._pager_guard = 0
        v1._chapter = total - 1
        v1._last_top = 100
        v1._on_probe({"top": 9999, "h": 10000, "vh": 500})
        ok(v1._chapter == total - 1, "末章滚到底不越界")

        # 探测返回 None（页面未就绪）不应崩溃
        v1._on_probe(None)
        ok(True, "探测返回 None 不崩溃")
    else:
        print("  跳过：EPUB 章节不足")

    print("=== 5. 关闭标签页 ===")
    win._on_tab_close(0)
    ok(win.tabs.count() == 3, "书架页不可关闭")
    win._on_tab_close(2)
    ok(win.tabs.count() == 2, "关闭一本书后剩 2 个标签页")
else:
    print("  跳过：缺少测试样本")

print()
print("==== %d 项检查，%d 项失败 ====" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("  失败:", f)
sys.exit(1 if FAILS else 0)
