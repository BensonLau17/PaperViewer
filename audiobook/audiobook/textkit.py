# -*- coding: utf-8 -*-
"""把 PaperViewer 的 Book 对象切分成适合朗读的“句子脚本”。

支持：
  * HtmlBook（EPUB / MOBI / AZW3 / CHM，底层都是解包后的 HTML 目录）
  * PdfBook（PyMuPDF，逐页取文本块）

每个句子是一条 dict（可直接 JSON 序列化）：
    i      全局序号
    ch     章节序号（toc 下标）
    cht    章节标题
    page   PDF 页码（HTML 书为 -1）
    text   用于字幕显示的原文
    speak  送给 TTS 的规范化文本
    dlg    是否为对白（引号内的台词）
"""

import html
import os
import re
from html.parser import HTMLParser

from . import emotion

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]")
_ZW_RE = re.compile(r"[\u200b-\u200f\ufeff\u2060]")
_WS_RE = re.compile(r"[ \t\u00a0\u3000]+")

_OPEN_Q = "“「『\"‘"
_CLOSE_Q = "”」』\"’"
_TERM = "。！？!?…"
_WEAK = "；;"
_CLOSERS = _CLOSE_Q + "）)】》〉]}"


# --------------------------------------------------------------------------- #
# HTML → 段落
# --------------------------------------------------------------------------- #
class _ParagraphParser(HTMLParser):
    SKIP_TAGS = {"script", "style", "head", "title", "svg", "noscript",
                 "template", "audio", "video", "object", "iframe"}
    BLOCK_TAGS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3",
                  "h4", "h5", "h6", "blockquote", "tr", "td", "th", "table",
                  "section", "article", "header", "footer", "aside",
                  "figure", "figcaption", "pre", "hr", "dt", "dd", "dl",
                  "body", "main", "nav"}

    HEAD_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.paras = []
        self.heads = []          # 与 paras 平行：是否为标题
        self.buf = []
        self.skip_depth = 0
        self.head_depth = 0

    def _flush(self):
        if not self.buf:
            return
        text = "".join(self.buf)
        self.buf = []
        text = _ZW_RE.sub("", text)
        text = _WS_RE.sub(" ", text)
        text = re.sub(r"\s*\n\s*", " ", text).strip()
        if text and _WORD_RE.search(text):
            self.paras.append(text)
            self.heads.append(self.head_depth > 0)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in self.BLOCK_TAGS:
            self._flush()
        if tag in self.HEAD_TAGS:
            self.head_depth += 1

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if self.skip_depth:
            return
        if tag in self.BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag in self.BLOCK_TAGS:
            self._flush()
        if tag in self.HEAD_TAGS and self.head_depth > 0:
            self.head_depth -= 1

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.buf.append(data)

    def close(self):
        HTMLParser.close(self)
        self._flush()


def html_to_paragraphs(chunk):
    """返回 [(段落文本, 是否标题), ...]。"""
    p = _ParagraphParser()
    try:
        p.feed(chunk)
        p.close()
    except Exception:
        p._flush()
    return list(zip(p.paras, p.heads))


# --------------------------------------------------------------------------- #
# 句子切分与口语化清洗
# --------------------------------------------------------------------------- #
_SPEAKABLE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9]")


def split_sentences(para):
    """把一段话切成句子（中文标点为主，兼容英文）。

    引号内的问号/感叹号/句号不切句：只有引号闭合处或引号外才断句，
    这样 “你是谁？为什么把我引到这里来？” 会保持为一整句对白。
    """
    para = _WS_RE.sub(" ", para).strip()
    if not para:
        return []
    out = []
    buf = []
    n = len(para)
    i = 0
    q_depth = 0                      # buf 中尚未闭合的引号数
    while i < n:
        ch = para[i]
        buf.append(ch)
        if ch in "“「『":
            q_depth += 1
        elif ch in "”」』" and q_depth > 0:
            q_depth -= 1
        if ch in _TERM or ch in _WEAK:
            j = i + 1
            closed_here = (q_depth == 0)
            # 连续终止符（……、！？、？！）和右引号/括号一并归入本句
            while j < n and (para[j] in _TERM or para[j] in _WEAK
                             or para[j] in _CLOSERS or para[j] == "—"):
                c2 = para[j]
                if c2 == "—" and not (j + 1 < n and para[j + 1] == "—"):
                    break
                buf.append(c2)
                if c2 in "”」』" and q_depth > 0:
                    q_depth -= 1
                    if q_depth == 0:
                        closed_here = True
                j += 1
            if q_depth == 0 and closed_here:
                s = "".join(buf).strip()
                if s and _WORD_RE.search(s):
                    out.append(s)
                buf = []
                q_depth = 0
            i = j
            continue
        i += 1
    tail = "".join(buf).strip()
    if tail and _WORD_RE.search(tail):
        out.append(tail)

    # 过长的句子在逗号/顿号处再切，保证 TTS 单句不过长
    res = []
    for s in out:
        res.extend(_split_long(s))
    # 把没有实际读音的碎片并回上一句
    merged = []
    for s in res:
        if merged and not _SPEAKABLE.search(s):
            merged[-1] += s
        else:
            merged.append(s)
    return merged


_LONG = 96


def _split_long(s):
    if len(s) <= _LONG:
        return [s]
    pieces = []
    rest = s
    while len(rest) > _LONG:
        cut = -1
        for m in re.finditer(r"[，,、：:]", rest[:_LONG]):
            cut = m.end()
        if cut <= 8:
            # 没找到逗号就硬切
            cut = _LONG
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return [p for p in pieces if p]


_STRIP_MAP = str.maketrans({
    "“": "", "”": "", "‘": "", "’": "", "「": "", "」": "",
    "『": "", "』": "", "\"": "", "'": "",
    "（": "，", "）": "，", "(": "，", ")": "，",
    "【": "，", "】": "，", "〔": "，", "〕": "，",
    "［": "，", "］": "，", "[": "，", "]": "，",
    "—": "，", "―": "，", "–": "，", "~": "，", "～": "，",
    "　": " ",
})


def to_speak(display):
    """原文 → 适合 TTS 的文本：去引号/括号，破折号转停顿，整理重复标点。"""
    s = _ZW_RE.sub("", display)
    s = s.translate(_STRIP_MAP)
    s = re.sub(r"…+", "…", s)
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"([。！？!?])[，,]+", r"\1", s)
    s = re.sub(r"[，,]+([。！？!?])", r"\1", s)
    s = re.sub(r"^[，,。．.、；;：:\s]+", "", s)
    s = re.sub(r"[，,、；;：:\s]+$", "", s)
    s = re.sub(r"\.{3,}", "…", s)
    if not s or not _SPEAKABLE.search(s):
        return ""
    if s[-1] not in "。！？!?…":
        s += "。"
    return s


def is_dialogue(display):
    """引号内容占主体 → 视为对白。"""
    if not display:
        return False
    q = 0
    in_q = False
    for ch in display:
        if ch in "“「『":
            in_q = True
            continue
        if ch in "”」』":
            in_q = False
            continue
        if in_q:
            q += 1
    return q >= max(2, int(len(display) * 0.45))


# --------------------------------------------------------------------------- #
# 章节切分
# --------------------------------------------------------------------------- #
def _anchor_positions(chunk):
    """返回 {anchor: 起始偏移}；偏移取锚点所在标签的 '<' 位置。"""
    res = {}
    for m in re.finditer(r'''(?:\bid|\bname)\s*=\s*["']([^"']+)["']''', chunk):
        name = m.group(1)
        if name in res:
            continue
        lt = chunk.rfind("<", 0, m.start())
        res[name] = lt if lt >= 0 else m.start()
    return res


def _target_of(toc_entry):
    t = toc_entry[1]
    if isinstance(t, tuple):
        return t[0], (t[1] or "")
    return (t or ""), ""


def _pdf_skip_line(line, repeated):
    s = line.strip()
    if not s:
        return True
    if not _WORD_RE.search(s):
        return True
    if re.match(r"^[\-—－·\s]*\d{1,4}[\-—－·\s]*$", s):
        return True
    if re.match(r"^(第\s*\d+\s*页|Page\s+\d+|共\s*\d+\s*页)", s, re.I):
        return True
    if s in repeated:
        return True
    return False


def _extract_pdf(book):
    """返回 [(chapter_idx, chapter_title, [(page, para), ...]), ...]"""
    page_count = book.page_count
    # 目录页码 → 章节
    toc = []
    try:
        for e in book.toc:
            title, page = e[0], e[1]
            if isinstance(page, (list, tuple)):
                page = page[0] if page else 0
            page = int(page or 0)
            toc.append((title or "", max(0, min(page, page_count - 1))))
    except Exception:
        toc = []
    toc.sort(key=lambda x: x[1])

    # 逐页取文本块
    pages_blocks = []
    line_freq = {}
    for i in range(page_count):
        blocks = []
        try:
            page = book.doc[i]
            raw = page.get_text("blocks")
        except Exception:
            raw = []
        for b in raw:
            try:
                if len(b) >= 7 and b[6] != 0:
                    continue
                txt = b[4]
            except Exception:
                continue
            txt = _ZW_RE.sub("", txt or "")
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            if not lines:
                continue
            blocks.append(lines)
            for ln in (lines[0], lines[-1]):
                if len(ln) <= 40:
                    line_freq[ln] = line_freq.get(ln, 0) + 1
        pages_blocks.append(blocks)

    repeated = set()
    if page_count >= 8:
        th = max(3, int(page_count * 0.45))
        for ln, c in line_freq.items():
            if c >= th:
                repeated.add(ln)
    title_stripped = (book.title or "").strip()
    if title_stripped and len(title_stripped) <= 40:
        repeated.add(title_stripped)
    # 与目录标题相同的文本块视为章节标题（朗读时按标题处理）
    toc_title_set = set(t.strip() for t, _pg in toc if t and len(t.strip()) <= 40)

    # 组织为章节
    chapters = {}
    order = []
    for pi, blocks in enumerate(pages_blocks):
        ch = 0
        for k, (tt, pg) in enumerate(toc):
            if pg <= pi:
                ch = k
            else:
                break
        if ch not in chapters:
            chapters[ch] = []
            order.append(ch)
        for lines in blocks:
            lines = [ln for ln in lines
                     if not _pdf_skip_line(ln, repeated) or
                     (len(lines) == 1 and not _pdf_skip_line(ln, repeated))]
            # 上面过滤只去掉行级噪音；若整个块只剩噪音则丢掉
            if not lines:
                continue
            if all(_pdf_skip_line(ln, repeated) for ln in lines):
                continue
            para = "".join(_join_lines(lines))
            if para.strip():
                is_head = para.strip() in toc_title_set
                chapters[ch].append((pi, para.strip(), is_head))
    res = []
    for ch in order:
        if ch < len(toc):
            title = toc[ch][0] or ("第 %d 部分" % (ch + 1))
        else:
            title = "第 %d 部分" % (ch + 1)
        res.append((ch, title, chapters[ch]))
    if not res:
        # 没有 toc / 没有文本
        res = [(0, "正文", [])]
    return res


def _join_lines(lines):
    """把 PDF 的折行拼回段落：中文直接相连，英文间补空格，连字符断词合并。"""
    out = []
    for k, ln in enumerate(lines):
        if k == 0:
            out.append(ln)
            continue
        prev = out[-1]
        if prev.endswith("-") and ln[:1].isalpha():
            out[-1] = prev[:-1]
            out.append(ln)
        elif _CJK_RE.search(prev[-1:]) or _CJK_RE.search(ln[:1]):
            out.append(ln)
        else:
            out[-1] = prev + " " + ln
    return out


def _extract_html(book):
    root = getattr(book, "root", None)
    if not root or not os.path.isdir(root):
        return []
    toc = list(book.toc or [])
    if not toc:
        # 没有目录：按文件名顺序扫描 xhtml/html，每个文件作为一章（跳过导航/封面页）
        skip_names = {"nav", "toc", "contents", "cover", "titlepage", "copyright"}
        files = []
        for dp, _dn, fn in os.walk(root):
            for f in fn:
                if f.lower().endswith((".xhtml", ".html", ".htm")):
                    stem = os.path.splitext(f)[0].lower()
                    if stem in skip_names:
                        continue
                    files.append(os.path.relpath(os.path.join(dp, f), root).replace("\\", "/"))
        files.sort()
        toc = [("", (rel, "")) for rel in files]
        if not toc:
            return []
    file_cache = {}
    info = []   # [(title, path, start_offset)]
    for entry in toc:
        title = entry[0] or ""
        rel, anchor = _target_of(entry)
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            continue
        if path not in file_cache:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    file_cache[path] = f.read()
            except OSError:
                continue
        chunk = file_cache[path]
        start = 0
        if anchor:
            pos = _anchor_positions(chunk)
            start = pos.get(anchor)
            if start is None:
                m = re.search(r'id\s*=\s*["\']%s["\']' % re.escape(anchor), chunk)
                start = m.start() if m else 0
        elif len([e for e in toc if _target_of(e)[1] == "" and _target_of(e)[0] == rel]) <= 1:
            # 同一文件被多个 toc 指向但没有锚点：仅在首次出现时给全量
            start = 0
        elif any(_target_of(e)[0] == rel for e in toc[:toc.index(entry)]):
            # 重复指向同一无锚点文件 → 跳过，避免重复朗读
            continue
        info.append((title, path, start))

    if not info:
        return []
    # 同一文件按 start 排序后切片
    by_file = {}
    for k, (title, path, start) in enumerate(info):
        by_file.setdefault(path, []).append((start, k))
    ranges = {}
    for path, lst in by_file.items():
        lst.sort()
        chunk = file_cache[path]
        for idx, (start, k) in enumerate(lst):
            end = lst[idx + 1][0] if idx + 1 < len(lst) else len(chunk)
            if end <= start:
                end = len(chunk)
            ranges[k] = (path, max(0, start), max(start, end))

    res = []
    for k, (title, path, _s) in enumerate(info):
        path, a, b = ranges[k]
        chunk = file_cache[path][a:b]
        # 让切片从完整标签开始
        lt = chunk.find("<")
        if lt > 0:
            chunk = chunk[lt:]
        paras = html_to_paragraphs(chunk)
        if not paras:
            continue
        items = [(-1, text, bool(is_head)) for text, is_head in paras]
        res.append((k, title or ("第 %d 部分" % (k + 1)), items))
    return res


# --------------------------------------------------------------------------- #
# 构建脚本
# --------------------------------------------------------------------------- #
def build_script(book, settings=None):
    """返回 (utterances, chapters)。

    settings 可含 emotion_strength / speed / voices 等，用于生成朗读计划。
    """
    settings = settings or {}
    kind = getattr(book, "kind", "html")
    if kind == "pdf":
        chapters_raw = _extract_pdf(book)
        pdf = True
    else:
        chapters_raw = _extract_html(book)
        pdf = False

    utts = []
    chapters = []
    for ch_idx, ch_title, items in chapters_raw:
        first = len(utts)
        for item in items:
            if len(item) == 3:
                page, para, is_head = item
            else:                        # 兼容旧格式
                page, para = item
                is_head = False
            if pdf and page is None:
                page = -1
            if not pdf:
                page = -1
            if is_head:
                # 标题单独成句：整段不切分
                sent = para.strip()
                speak = to_speak(sent)
                if speak:
                    utts.append({
                        "i": len(utts), "ch": ch_idx, "cht": ch_title,
                        "page": page, "text": sent, "speak": speak,
                        "dlg": False, "ps": True, "pe": True, "h": True,
                    })
                continue
            sents = []
            for sent in split_sentences(para):
                speak = to_speak(sent)
                if not speak:
                    continue
                sents.append((sent, speak))
            for k, (sent, speak) in enumerate(sents):
                u = {
                    "i": len(utts), "ch": ch_idx, "cht": ch_title,
                    "page": page, "text": sent, "speak": speak,
                    "dlg": is_dialogue(sent),
                    "ps": k == 0, "pe": k == len(sents) - 1,
                }
                utts.append(u)
        if len(utts) > first:
            chapters.append({
                "index": ch_idx, "title": ch_title,
                "first": first, "last": len(utts) - 1,
                "page": utts[first]["page"],
            })
    # 给每个句子一个“所属输出章节”的紧凑编号
    for ci, c in enumerate(chapters):
        for k in range(c["first"], c["last"] + 1):
            utts[k]["c"] = ci
    _plan_all(utts, chapters, settings)
    return utts, chapters


def plan(utts, chapters, settings=None):
    """按当前设置重新生成朗读计划（只改情绪/语速/音色参数，不重新切分文本）。"""
    _plan_all(utts, chapters or [], settings or {})


def _plan_all(utts, chapters, settings):
    """标注情绪并生成朗读计划（音色/语速/音高/增益/停顿）。"""
    ctx = emotion.ScriptContext(chapters)
    for u in utts:
        ctx.feed(u)
    for u in utts:
        emotion.plan_utterance(u, ctx, settings)
    # 段落之间的停顿由 u["pe"] 在 plan_utterance 中加到 pause_after 上。
