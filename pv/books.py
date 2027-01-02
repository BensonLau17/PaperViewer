# -*- coding: utf-8 -*-
"""
统一文档模型与各格式加载器。

PDF  —— 保持原样，用 PDF 引擎逐页渲染（固定版面，不转 HTML）
EPUB / MOBI / AZW3 / CHM —— 解包/转换后用 WebEngine 渲染 HTML
"""

import os
import re
import shutil
import struct
import subprocess
import urllib.parse
import zipfile

from .mobi import MobiBook, MobiError

__all__ = ["Book", "PdfBook", "HtmlBook", "open_book", "SUPPORTED"]


class Book:
    kind = "html"

    def __init__(self, path, title=""):
        self.path = path
        self.title = title or os.path.basename(path)
        self.author = ""
        self.toc = []        # [(title, target)]  html: 相对路径或 (path, anchor)
        self.start = 0       # 起始章节索引

    def close(self):
        pass


# --------------------------------------------------------------------------- #
# HTML 类书籍
# --------------------------------------------------------------------------- #
class HtmlBook(Book):
    kind = "html"

    def __init__(self, path, root, title=""):
        Book.__init__(self, path, title)
        self.root = root

    def entry_path(self, idx):
        if not self.toc:
            return os.path.join(self.root, "index.html")
        t = self.toc[idx][1]
        if isinstance(t, tuple):
            p, anchor = t
            full = os.path.join(self.root, p)
        else:
            full, anchor = os.path.join(self.root, t), ""
        if not os.path.exists(full):
            # 退化为第一个存在的文件
            for item in self.toc:
                tt = item[1]
                p2 = tt[0] if isinstance(tt, tuple) else tt
                cand = os.path.join(self.root, p2)
                if os.path.exists(cand):
                    full = cand
                    break
        return full + (("#" + anchor) if anchor else "")


# --------------------------------------------------------------------------- #
# EPUB
# --------------------------------------------------------------------------- #
def _opf_location(out):
    """返回 (opf 相对路径, opf 所在目录)。"""
    opf_rel = None
    try:
        with open(os.path.join(out, "META-INF", "container.xml"),
                  encoding="utf-8", errors="replace") as f:
            x = f.read()
        m = re.search(r'full-path\s*=\s*["\']([^"\']+)["\']', x)
        if m:
            opf_rel = m.group(1)
    except OSError:
        pass
    if not opf_rel:
        for dp, _dn, fn in os.walk(out):
            for f in fn:
                if f.lower().endswith(".opf"):
                    opf_rel = os.path.relpath(os.path.join(dp, f), out)
                    break
            if opf_rel:
                break
    if not opf_rel:
        raise RuntimeError("EPUB 缺少 OPF")
    opf_rel = opf_rel.replace("\\", "/")
    return opf_rel, os.path.dirname(opf_rel).replace("\\", "/")


def _parse_opf(opf_path):
    """解析 OPF，返回 (manifest{id: href}, spine[href...], css[href...])。"""
    from lxml import etree

    manifest, spine, css = {}, [], []
    try:
        tree = etree.parse(opf_path)
    except Exception:
        return manifest, spine, css
    root = tree.getroot()

    def tagname(el):
        t = el.tag
        # root.iter() 也会产出 XML 注释 / 处理指令节点，它们的 tag 不是字符串
        # （lxml 中是工厂函数），不能做 "}" in t，直接跳过。
        if not isinstance(t, str):
            return ""
        return t.split("}")[-1] if "}" in t else t

    for el in root.iter():
        n = tagname(el)
        if not n:
            continue
        if n == "item":
            iid = el.get("id")
            href = el.get("href")
            if iid and href:
                manifest[iid] = href
                if (el.get("media-type") or "").lower() == "text/css":
                    css.append(href)
        elif n == "itemref":
            idref = el.get("idref")
            if idref and idref in manifest:
                spine.append(manifest[idref])
    return manifest, spine, css


def _inject_css(chapter_path, css_paths):
    """把 manifest 里声明、但章节未引用的样式表补进 <head>。

    有些 EPUB（含 ebooklib 生成的）只在 OPF 里声明 CSS，章节 XHTML
    并不写 <link>，导致渲染时样式全部丢失。
    """
    if not css_paths or not os.path.exists(chapter_path):
        return
    try:
        with open(chapter_path, encoding="utf-8", errors="replace") as f:
            html = f.read()
    except OSError:
        return

    base = os.path.dirname(chapter_path)
    links = []
    for c in css_paths:
        rel = os.path.relpath(c, base).replace("\\", "/")
        if rel in html:
            continue
        links.append('<link rel="stylesheet" type="text/css" href="%s"/>'
                     % urllib.parse.quote(rel))
    if not links:
        return
    inject = "".join(links)
    if "</head>" in html:
        html = html.replace("</head>", inject + "</head>", 1)
    elif "<head" in html:
        i = html.find(">", html.find("<head"))
        if i > 0:
            html = html[:i + 1] + inject + html[i + 1:]
    else:
        html = inject + html
    try:
        with open(chapter_path, "w", encoding="utf-8") as f:
            f.write(html)
    except OSError:
        pass


def load_epub(path, workdir):
    from ebooklib import epub

    out = os.path.join(workdir, "epub")
    os.makedirs(out, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if (len(infos) > 20000 or
                sum(i.file_size for i in infos) > 512 * 1024 * 1024):
            raise RuntimeError("EPUB 解压后过大，拒绝展开")
        z.extractall(out)

    opf_rel, opf_dir = _opf_location(out)
    manifest, spine_hrefs, css_hrefs = _parse_opf(os.path.join(out, opf_rel))

    # 样式表绝对路径（相对 out），用于补注入
    css_abs = []
    for href in css_hrefs:
        rel = os.path.normpath(os.path.join(opf_dir,
                                           urllib.parse.unquote(href)))
        rel = rel.replace("\\", "/")
        if os.path.exists(os.path.join(out, rel)):
            css_abs.append(os.path.join(out, rel))

    # 元信息与目录来自 ebooklib
    title = ""
    author = ""
    eb_toc = []
    try:
        eb = epub.read_epub(path, options={"ignore_ncx": False})
        t = eb.get_metadata("DC", "title")
        if t:
            title = t[0][0]
        a = eb.get_metadata("DC", "creator")
        if a:
            author = a[0][0]

        def walk(node, acc):
            for item in node:
                if isinstance(item, (tuple, list)) and len(item) == 2:
                    head, children = item
                    if hasattr(head, "href"):
                        acc.append((getattr(head, "title", "") or "", head.href))
                    elif isinstance(head, str):
                        acc.append((head, ""))
                    if children:
                        walk(children, acc)
                elif hasattr(item, "href"):
                    acc.append((getattr(item, "title", "") or "", item.href))

        walk(eb.toc, eb_toc)
    except Exception:
        pass

    def resolve(href):
        """把 manifest href 解析为相对 out 的真实路径。"""
        if not href:
            return None, ""
        p, _, anchor = href.partition("#")
        p = urllib.parse.unquote(p)
        if p.lower().startswith(("http://", "https://", "mailto:")):
            return None, ""
        rel = os.path.normpath(os.path.join(opf_dir, p)).replace("\\", "/")
        if rel.startswith(".."):
            return None, ""
        if not os.path.exists(os.path.join(out, rel)):
            base = os.path.basename(rel).lower()
            for dp, _dn, fn in os.walk(out):
                for f in fn:
                    if f.lower() == base:
                        return os.path.relpath(os.path.join(dp, f),
                                               out).replace("\\", "/"), anchor
            return None, anchor
        return rel, anchor

    toc = []
    for t_, href in eb_toc:
        rel, anchor = resolve(href)
        if rel:
            toc.append((t_ or os.path.basename(rel), (rel, anchor)))

    if not toc:
        for href in spine_hrefs:
            rel, anchor = resolve(href)
            if rel:
                toc.append((os.path.basename(rel), (rel, "")))

    if not toc:
        raise RuntimeError("EPUB 内未找到可读章节")

    # 为每个章节补注入 manifest 声明的样式表
    if css_abs:
        seen = set()
        for _t, target in toc:
            rel = target[0] if isinstance(target, tuple) else target
            if rel in seen:
                continue
            seen.add(rel)
            _inject_css(os.path.join(out, rel), css_abs)

    b = HtmlBook(path, out, title or os.path.basename(path))
    b.author = author
    b.toc = toc
    return b


# --------------------------------------------------------------------------- #
# MOBI / AZW3
# --------------------------------------------------------------------------- #
def load_mobi_file(path, workdir):
    out = os.path.join(workdir, "mobi")
    os.makedirs(out, exist_ok=True)
    mb = MobiBook(path)
    mb.write_to(out)

    index = os.path.join(out, "index.html")
    with open(index, encoding="utf-8", errors="replace") as f:
        html = f.read()

    # 目录：h1-h3 或正文前部的内部锚点链接
    raw_toc = mb.toc_from_html(html)
    toc = [(title, ("index.html", kind if kind.startswith("fp")
                    else "pv_h%d" % i))
           for i, (title, kind) in enumerate(raw_toc)]

    # 为标题型条目注入锚点（倒序插入，避免前面的偏移变化）
    if raw_toc and raw_toc[0][1] == "h":
        marks = []
        n = 0
        for m in re.finditer(r"<h([1-3])[^>]*>(.*?)</h\1>", html,
                             flags=re.S | re.I):
            text = re.sub(r"<[^>]+>", "", m.group(2))
            text = re.sub(r"\s+", " ", text).strip()
            if not text:
                continue
            marks.append((m.start(), n))
            n += 1
            if n >= len(raw_toc):
                break
        for pos, idx in reversed(marks):
            html = html[:pos] + '<a id="pv_h%d"></a>' % idx + html[pos:]
        if marks:
            with open(index, "w", encoding="utf-8") as f:
                f.write(html)

    b = HtmlBook(path, out, mb.title)
    b.author = mb.author
    b.toc = toc or [("正文", ("index.html", ""))]
    b.is_kf8 = mb.is_kf8
    return b


# --------------------------------------------------------------------------- #
# CHM
# --------------------------------------------------------------------------- #
def _read_text_auto(path):
    """按 utf-8 → gb18030 → big5 → latin-1 顺序解码。

    中文 CHM 的 .hhc / .hhk 绝大多数是 GB2312/GBK，
    直接按 utf-8 读会整片乱码。
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _chm_title(out):
    """从 #SYSTEM 读取 CHM 标题（UTF-16LE）。"""
    p = os.path.join(out, "#SYSTEM")
    if not os.path.exists(p):
        return ""
    try:
        with open(p, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    # #SYSTEM 由若干 (code:u32, len:u32, data) 组成；code 0 = 标题
    off = 0
    while off + 8 <= len(data):
        code, ln = struct.unpack_from("<II", data, off)
        off += 8
        if off + ln > len(data):
            break
        blob = data[off:off + ln]
        off += ln
        if code == 0 and ln:
            for enc in ("utf-16-le", "utf-8", "gb18030"):
                try:
                    t = blob.decode(enc).strip("\x00").strip()
                    if t:
                        return t
                except (UnicodeDecodeError, LookupError):
                    continue
    return ""


def load_chm(path, workdir):
    out = os.path.join(workdir, "chm")
    if os.path.isdir(out):
        shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)

    seven = None
    for cand in ("7z", "7za", "7zz", "7zr"):
        p = shutil.which(cand)
        if p:
            seven = p
            break
    if not seven:
        raise RuntimeError("需要 7z（p7zip-full / 7zip）来解包 CHM")

    r = subprocess.run([seven, "x", "-y", "-o" + out, "--", path],
                       capture_output=True, text=True)
    if r.returncode != 0 and not os.listdir(out):
        raise RuntimeError("7z 解包失败：\n" + (r.stderr or r.stdout)[-800:])

    # 收集 html 文件
    htmls = []
    for dp, _dn, fn in os.walk(out):
        for f in fn:
            if f.lower().endswith((".htm", ".html", ".xhtml")):
                rel = os.path.relpath(os.path.join(dp, f), out).replace("\\", "/")
                htmls.append(rel)
    if not htmls:
        raise RuntimeError("CHM 内未找到 HTML 文件")

    # 目录来自 .hhc（sitemap）；.hhk 是索引，常为 ASCII 化的残缺数据。
    # 多个候选时优先 .hhc，再取体积最大者。
    toc = []
    cands = []
    for dp, _dn, fn in os.walk(out):
        for f in fn:
            if f.lower().endswith((".hhc", ".hhk")):
                cands.append(os.path.join(dp, f))
    cands.sort(key=lambda p: (0 if p.lower().endswith(".hhc") else 1,
                             -os.path.getsize(p)))
    hhc = cands[0] if cands else None

    if hhc:
        try:
            raw = _read_text_auto(hhc)
            base = os.path.relpath(os.path.dirname(hhc), out).replace("\\", "/")

            # 逐 token 扫描，保留 UL/LI 的嵌套层级
            token_re = re.compile(
                r"<UL\s*>|</UL\s*>|<OBJECT[^>]*>(.*?)</OBJECT>",
                flags=re.S | re.I)
            depth = 0
            for m in token_re.finditer(raw):
                tok = m.group(0)
                up = tok.upper()
                if up.startswith("</UL"):
                    depth = max(0, depth - 1)
                    continue
                if up.startswith("<UL"):
                    depth += 1
                    continue

                o = m.group(1) or ""
                nm = re.search(r'name="Name"\s+value="([^"]*)"', o, flags=re.I)
                lc = re.search(r'name="Local"\s+value="([^"]*)"', o, flags=re.I)
                if not nm or not lc:
                    continue
                target = lc.group(1).strip()
                if not target:
                    continue
                if target.lower().startswith(
                        ("http://", "https://", "ms-its:", "::")):
                    continue
                target = target.split("#")[0]
                if not target.lower().endswith((".htm", ".html", ".xhtml")):
                    continue
                rel = None
                for cand in (target, urllib.parse.unquote(target)):
                    try:
                        r_ = os.path.normpath(os.path.join(base, cand))
                    except ValueError:
                        continue
                    r_ = r_.replace("\\", "/")
                    if r_.startswith("..") or os.path.isabs(r_):
                        continue
                    if os.path.exists(os.path.join(out, r_)):
                        rel = r_
                        break
                if rel is None:
                    want = os.path.basename(target).lower()
                    match = [h for h in htmls
                             if os.path.basename(h).lower() == want]
                    if not match:
                        want2 = os.path.basename(
                            urllib.parse.unquote(target)).lower()
                        match = [h for h in htmls
                                 if os.path.basename(h).lower() == want2]
                    if not match:
                        continue
                    rel = match[0]
                toc.append((nm.group(1).strip() or os.path.basename(rel),
                            (rel, ""), max(0, depth - 1)))
        except Exception:
            toc = []

    if not toc:
        toc = [(os.path.basename(h), (h, ""), 0) for h in sorted(htmls)]

    # 入口页
    entry = None
    for cand in ("index.html", "index.htm", "default.html", "default.htm",
                 "home.html", "home.htm"):
        for h in htmls:
            if os.path.basename(h).lower() == cand:
                entry = h
                break
        if entry:
            break

    title = _chm_title(out) or os.path.basename(path)
    b = HtmlBook(path, out, title)
    b.toc = toc
    if entry:
        for i, t in enumerate(toc):
            p = t[1][0] if isinstance(t[1], tuple) else t[1]
            if p == entry:
                b.start = i
                break
    return b


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
class PdfBook(Book):
    kind = "pdf"

    def __init__(self, path, engine="auto"):
        Book.__init__(self, path)
        self.engine = None
        self.doc = None
        self._pdfium = None

        if engine in ("auto", "pymupdf"):
            try:
                import pymupdf
                self.doc = pymupdf.open(path)
                self.engine = "pymupdf"
            except Exception:
                self.doc = None
        if self.doc is None and engine in ("auto", "pdfium"):
            try:
                import pypdfium2
                self._pdfium = pypdfium2
                self.doc = pypdfium2.PdfDocument(path)
                self.engine = "pdfium"
            except Exception:
                self.doc = None
        if self.doc is None:
            raise RuntimeError("无法打开 PDF：文件无法解析（可能已损坏），或缺少 PyMuPDF / pypdfium2")

        try:
            self.page_count = len(self.doc)
        except Exception:
            self.page_count = self.doc.page_count

        # 元信息
        try:
            if self.engine == "pymupdf":
                meta = self.doc.metadata or {}
                self.title = meta.get("title") or self.title
                self.author = meta.get("author") or ""
            else:
                self.title = self.title
        except Exception:
            pass

        # 目录
        self.toc = []
        try:
            if self.engine == "pymupdf":
                for lvl, title, page in self.doc.get_toc():
                    self.toc.append((title, page - 1))
            else:
                for item in self.doc.get_toc():
                    self.toc.append((item.title, item.page_index))
        except Exception:
            self.toc = []

    def page_size(self, index):
        """返回 (宽, 高)，单位：点。"""
        if self.engine == "pymupdf":
            r = self.doc[index].rect
            return r.width, r.height
        page = self.doc[index]
        return page.get_size()

    def render(self, index, zoom=1.0):
        """渲染为 QImage。"""
        from PyQt5.QtGui import QImage

        if self.engine == "pymupdf":
            import pymupdf
            page = self.doc[index]
            mat = pymupdf.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = QImage(pix.samples, pix.width, pix.height,
                         pix.stride, QImage.Format_RGB888)
            return img.copy()
        else:
            page = self.doc[index]
            bitmap = page.render(scale=zoom)
            pil = bitmap.to_pil()
            pil = pil.convert("RGBA")
            data = pil.tobytes("raw", "RGBA")
            img = QImage(data, pil.width, pil.height,
                         pil.width * 4, QImage.Format_RGBA8888)
            return img.copy()

    def close(self):
        try:
            if self.doc is not None:
                self.doc.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 分发
# --------------------------------------------------------------------------- #
SUPPORTED = {
    ".pdf": "pdf",
    ".epub": "epub",
    ".mobi": "mobi",
    ".azw3": "mobi",
    ".azw": "mobi",
    ".prc": "mobi",
    ".chm": "chm",
}


def detect(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in SUPPORTED:
        return SUPPORTED[ext]
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    if head[:4] == b"%PDF":
        return "pdf"
    if head[:2] == b"PK":
        return "epub"
    if head[:4] == b"ITSF":
        return "chm"
    return None


def open_book(path, workdir):
    kind = detect(path)
    if kind is None:
        raise RuntimeError("不支持的格式：%s" % os.path.basename(path))
    os.makedirs(workdir, exist_ok=True)
    if kind == "pdf":
        return PdfBook(path)
    if kind == "epub":
        return load_epub(path, workdir)
    if kind == "mobi":
        return load_mobi_file(path, workdir)
    if kind == "chm":
        return load_chm(path, workdir)
    raise RuntimeError("不支持的格式：%s" % kind)
