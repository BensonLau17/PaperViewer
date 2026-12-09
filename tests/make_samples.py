# -*- coding: utf-8 -*-
"""生成 PDF / EPUB 测试样本。"""
import os
import sys

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/pv-samples"
os.makedirs(out, exist_ok=True)

# ---------------- PDF ----------------
import pymupdf

doc = pymupdf.open()
for i in range(3):
    page = doc.new_page(width=595, height=842)
    page.insert_text((60, 90), "PaperViewer PDF Sample", fontsize=22)
    page.insert_text((60, 130), "Page %d of 3" % (i + 1), fontsize=14)
    page.insert_text((60, 180), "Fixed layout, rendered by the PDF engine.",
                     fontsize=12)
    page.insert_text((60, 210), "No HTML conversion is performed for PDF.",
                     fontsize=12)
    page.draw_rect(pymupdf.Rect(60, 250, 300, 400), color=(0.2, 0.4, 0.7), width=2)
    page.insert_text((70, 320), "vector box", fontsize=11)
doc.set_metadata({"title": "PaperViewer PDF Sample", "author": "ScienceLinux"})
doc.set_toc([[1, "封面", 1], [1, "正文", 2], [1, "结尾", 3]])
pdf_path = os.path.join(out, "sample.pdf")
doc.save(pdf_path)
doc.close()
print("PDF  ->", pdf_path)

# ---------------- EPUB ----------------
from ebooklib import epub

book = epub.EpubBook()
book.set_identifier("pv-sample-001")
book.set_title("PaperViewer EPUB 样本")
book.set_language("zh")
book.add_author("ScienceLinux")

css = """
body { font-family: sans-serif; line-height: 1.7; margin: 2em auto; max-width: 40em; }
h1 { color: #1B4B72; }
.note { background: #F3F6F9; border-left: 4px solid #2E6DA4; padding: .6em 1em; }
"""
book.add_item(epub.EpubItem(uid="style", file_name="style/main.css",
                            media_type="text/css", content=css))

c1 = epub.EpubHtml(title="第一章", file_name="ch1.xhtml", lang="zh")
c1.content = ("<html><head><link rel='stylesheet' href='style/main.css'/>"
              "</head><body><h1>第一章　开始</h1>"
              "<p>这是 EPUB 样本的第一章，由 ebooklib 解析、QWebEngineView 渲染。</p>"
              "<p class='note'>EPUB 走 HTML/CSS 渲染路径。</p>"
              "<p><a href='ch2.xhtml'>下一章</a></p>"
              "</body></html>")
book.add_item(c1)

c2 = epub.EpubHtml(title="第二章", file_name="ch2.xhtml", lang="zh")
c2.content = ("<html><head><link rel='stylesheet' href='style/main.css'/>"
              "</head><body><h1>第二章　结束</h1>"
              "<p>第二章内容。</p>"
              "<p><a href='ch1.xhtml'>上一章</a></p>"
              "</body></html>")
book.add_item(c2)

book.toc = (epub.Link("ch1.xhtml", "第一章", "ch1"),
            epub.Link("ch2.xhtml", "第二章", "ch2"))
book.add_item(epub.EpubNcx())
book.add_item(epub.EpubNav())
book.spine = ["nav", c1, c2]

epub_path = os.path.join(out, "sample.epub")
epub.write_epub(epub_path, book)
print("EPUB ->", epub_path)
print("OK")
