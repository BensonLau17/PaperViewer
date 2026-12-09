# -*- coding: utf-8 -*-
"""无 GUI 加载测试：验证各格式能被解析并给出可渲染入口。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.books import open_book, PdfBook, HtmlBook  # noqa: E402


def check(path):
    name = os.path.basename(path)
    work = "/tmp/pv-work/" + os.path.splitext(name)[0]
    try:
        b = open_book(path, work)
    except Exception as e:
        print("FAIL %-18s %s: %s" % (name, type(e).__name__, e))
        return False

    if isinstance(b, PdfBook):
        ok = b.page_count > 0
        print("%s %-18s engine=%-8s pages=%d toc=%d title=%r"
              % ("PASS" if ok else "FAIL", name, b.engine, b.page_count,
                 len(b.toc), b.title))
        # 实际渲染第一页，确认能出图
        try:
            from PyQt5.QtGui import QImage  # noqa: F401
            img = b.render(0, 1.0)
            print("       render page1 -> %dx%d" % (img.width(), img.height()))
        except Exception as e:
            print("       render FAIL:", e)
            ok = False
        b.close()
        return ok

    ok = bool(b.toc)
    entry = b.entry_path(0) if b.toc else ""
    exists = os.path.exists(entry.split("#")[0]) if entry else False
    depths = [t[2] if len(t) > 2 else 0 for t in b.toc]
    print("%s %-18s html  chapters=%d maxdepth=%d title=%r author=%r"
          % ("PASS" if (ok and exists) else "FAIL", name, len(b.toc),
             max(depths) if depths else 0, b.title, b.author))
    print("       entry=%s exists=%s" % (entry[:90], exists))
    if not exists:
        ok = False
    # 统计资源
    imgs = 0
    for dp, _dn, fn in os.walk(b.root):
        imgs += len([f for f in fn if f.lower().endswith(
            (".jpg", ".png", ".gif", ".bmp", ".webp"))])
    print("       assets: %d 张图片" % imgs)
    return ok


def main():
    paths = sys.argv[1:]
    if not paths:
        print("用法: test_load.py <文件>...")
        return 2
    results = [check(p) for p in paths]
    print("\n合计 %d/%d 通过" % (sum(1 for r in results if r), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
