# -*- coding: utf-8 -*-
"""
MOBI / AZW3 解析器（自研实现）。

覆盖范围
--------
* Palm 数据库（PDB）头与记录表
* PalmDOC 头、MOBI 头、EXTH 扩展头
* 文本解压：无压缩(1) / PalmDOC LZ77(2) / HUFF+CDIC(17480)
* 图片记录抽取与类型识别
* KF8（AZW3）边界拆分，优先渲染 KF8 部分
* 输出「规范化 HTML + 资源目录」

HUFF/CDIC 解码遵循公开的 Kindle 格式规范；本文件为独立实现，
未复制任何第三方代码。
"""

import os
import re
import struct

__all__ = ["MobiError", "MobiBook", "load_mobi"]


class MobiError(Exception):
    pass


# --------------------------------------------------------------------------- #
# PDB
# --------------------------------------------------------------------------- #
class PDB:
    """Palm 数据库容器。base 用于 KF8 边界拆分后的二次解析。"""

    def __init__(self, data, base=0):
        self.data = data
        self.base = base
        if len(data) < 78:
            raise MobiError("文件过短，不是合法的 PDB")
        self.name = data[0:32].split(b"\x00")[0].decode("latin-1", "replace")
        self.num_records = struct.unpack_from(">H", data, 76)[0]
        if self.num_records == 0 or self.num_records > 65535:
            raise MobiError("记录数异常：%d" % self.num_records)
        if 78 + self.num_records * 8 > len(data):
            raise MobiError("记录表越界")

        raw = []
        off = 78
        for _ in range(self.num_records):
            o = struct.unpack_from(">I", data, off)[0]
            raw.append(o)
            off += 8
        self.offsets = raw
        self.ends = raw[1:] + [len(data)]

    def record(self, i):
        if i < 0 or i >= self.num_records:
            raise MobiError("记录索引越界：%d" % i)
        return self.data[self.offsets[i]:self.ends[i]]

    def has(self, i):
        return 0 <= i < self.num_records


# --------------------------------------------------------------------------- #
# MOBI 头
# --------------------------------------------------------------------------- #
class MobiHeader:
    def __init__(self, rec0):
        d = rec0
        if len(d) < 16:
            raise MobiError("record 0 过短")
        self.compression = struct.unpack_from(">H", d, 0)[0]
        self.text_length = struct.unpack_from(">I", d, 4)[0]
        self.record_count = struct.unpack_from(">H", d, 8)[0]
        self.record_size = struct.unpack_from(">H", d, 10)[0]
        self.encryption = struct.unpack_from(">H", d, 12)[0]

        self.has_mobi = d[16:20] == b"MOBI"
        if self.has_mobi and len(d) < 16 + 0x74:
            raise MobiError("MOBI 头过短")
        if not self.has_mobi:
            # 纯 PalmDOC 文本
            self.header_length = 0
            self.mobi_type = 0
            self.text_encoding = 1252
            self.file_version = 0
            self.first_non_book_index = 0
            self.full_name_offset = 0
            self.full_name_length = 0
            self.first_image_index = 0
            self.huffman_record_offset = 0
            self.huffman_record_count = 0
            self.exth_flags = 0
            return

        m = 16
        self.header_length = struct.unpack_from(">I", d, m + 0x04)[0]
        self.mobi_type = struct.unpack_from(">I", d, m + 0x08)[0]
        self.text_encoding = struct.unpack_from(">I", d, m + 0x0C)[0]
        self.file_version = struct.unpack_from(">I", d, m + 0x14)[0]
        self.first_non_book_index = struct.unpack_from(">I", d, m + 0x40)[0]
        self.full_name_offset = struct.unpack_from(">I", d, m + 0x44)[0]
        self.full_name_length = struct.unpack_from(">I", d, m + 0x48)[0]
        self.first_image_index = struct.unpack_from(">I", d, m + 0x5C)[0]
        self.huffman_record_offset = struct.unpack_from(">I", d, m + 0x60)[0]
        self.huffman_record_count = struct.unpack_from(">I", d, m + 0x64)[0]
        self.exth_flags = struct.unpack_from(">I", d, m + 0x70)[0]

    def exth(self, rec0):
        """返回 {type: [bytes, ...]}，无 EXTH 时返回空字典。"""
        if not self.has_mobi or not (self.exth_flags & 0x40):
            return {}
        off = 16 + self.header_length
        if off + 12 > len(rec0) or rec0[off:off + 4] != b"EXTH":
            return {}
        _hlen, count = struct.unpack_from(">II", rec0, off + 4)
        p = off + 12
        out = {}
        for _ in range(count):
            if p + 8 > len(rec0):
                break
            t, ln = struct.unpack_from(">II", rec0, p)
            if ln < 8 or p + ln > len(rec0):
                break
            out.setdefault(t, []).append(rec0[p + 8:p + ln])
            p += ln
        return out


# --------------------------------------------------------------------------- #
# PalmDOC LZ77
# --------------------------------------------------------------------------- #
def lz77_decompress(data):
    """PalmDOC LZ77 解压。

    字节分类（依据公开的 PalmDOC 规范）：
      0x00            字面量 0x00
      0x01 - 0x08     复制随后 N 个字节原样输出
      0x09 - 0x7F     字面量
      0x80 - 0xBF     双字节回溯引用：
                        v = (b1 << 8) | b2
                        长度 = 3 + (v & 0x07)
                        距离 = (v >> 3) & 0x07FF
                        源位置 = 当前输出长度 - 距离
      0xC0 - 0xFF     「空格 + 字符」压缩：输出 0x20 与 (b & 0x7F)
    """
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        c = data[i]
        i += 1
        if c == 0x00 or 0x09 <= c <= 0x7F:
            out.append(c)
        elif 0x01 <= c <= 0x08:
            out += data[i:i + c]
            i += c
        elif c >= 0xC0:
            out.append(0x20)
            out.append(c ^ 0x80)
        else:  # 0x80 .. 0xBF
            if i >= n:
                break
            v = (c << 8) | data[i]
            i += 1
            length = 3 + (v & 0x07)
            dist = (v >> 3) & 0x07FF
            src = len(out) - dist
            if src < 0 or src >= len(out):
                # 记录尾部的填充字节（或数据损坏）：停止本条记录
                break
            for k in range(length):
                out.append(out[src + k])
    return bytes(out)


# --------------------------------------------------------------------------- #
# HUFF / CDIC
# --------------------------------------------------------------------------- #
class HuffReader:
    """HUFF+CDIC 解码器。"""

    def __init__(self, huffs):
        if not huffs:
            raise MobiError("缺少 HUFF 记录")
        self._load_huff(huffs[0])
        self.dictionary = []
        for cdic in huffs[1:]:
            self._load_cdic(cdic)

    def _load_huff(self, huff):
        if len(huff) < 16 or huff[0:8] != b"HUFF\x00\x00\x00\x18":
            raise MobiError("HUFF 头非法")
        off1, off2 = struct.unpack_from(">LL", huff, 8)
        if off1 + 1024 > len(huff) or off2 + 256 > len(huff):
            raise MobiError("HUFF 表越界")

        dict1 = []
        for v in struct.unpack_from(">256L", huff, off1):
            codelen = v & 0x1F
            term = v & 0x80
            maxcode = v >> 8
            if codelen == 0:
                raise MobiError("HUFF 表含零码长")
            maxcode = ((maxcode + 1) << (32 - codelen)) - 1
            dict1.append((codelen, term, maxcode))
        self.dict1 = tuple(dict1)

        dict2 = struct.unpack_from(">64L", huff, off2)
        mincode = []
        maxcode = []
        for codelen, v in enumerate((0,) + dict2[0::2]):
            mincode.append(v << (32 - codelen))
        for codelen, v in enumerate((0,) + dict2[1::2]):
            maxcode.append(((v + 1) << (32 - codelen)) - 1)
        self.mincode = tuple(mincode)
        self.maxcode = tuple(maxcode)

    def _load_cdic(self, cdic):
        if len(cdic) < 16 or cdic[0:8] != b"CDIC\x00\x00\x00\x10":
            raise MobiError("CDIC 头非法")
        phrases, bits = struct.unpack_from(">LL", cdic, 8)
        n = min((1 << bits) if bits < 32 else phrases,
                phrases - len(self.dictionary))
        if n < 0 or 16 + 2 * n > len(cdic):
            raise MobiError("CDIC 表越界")
        for off in struct.unpack_from(">%dH" % n, cdic, 16):
            if 16 + off + 2 > len(cdic):
                raise MobiError("CDIC 词条越界")
            blen = struct.unpack_from(">H", cdic, 16 + off)[0]
            chunk = cdic[18 + off:18 + off + (blen & 0x7FFF)]
            self.dictionary.append((chunk, blen & 0x8000))

    def unpack(self, data, maxlen=None):
        q = struct.Struct(">Q").unpack_from
        bitsleft = len(data) * 8
        buf = data + b"\x00" * 8
        pos = 0
        x = q(buf, pos)[0]
        n = 32
        s = []
        total = 0
        while True:
            if n <= 0:
                pos += 4
                x = q(buf, pos)[0]
                n += 32
            code = (x >> n) & 0xFFFFFFFF
            codelen, term, maxcode = self.dict1[code >> 24]
            if not term:
                while code < self.mincode[codelen]:
                    codelen += 1
                    if codelen >= len(self.mincode):
                        raise MobiError("HUFF 码长越界")
                maxcode = self.maxcode[codelen]

            n -= codelen
            bitsleft -= codelen
            if bitsleft < 0:
                break

            r = (maxcode - code) >> (32 - codelen)
            if r < 0 or r >= len(self.dictionary):
                raise MobiError("CDIC 索引越界")
            entry = self.dictionary[r]
            if entry is None:
                raise MobiError("CDIC 词条循环引用")
            chunk, flag = entry
            if not flag:
                self.dictionary[r] = None
                chunk = self.unpack(chunk, maxlen)
                self.dictionary[r] = (chunk, 1)
            s.append(chunk)
            total += len(chunk)
            if maxlen is not None and total >= maxlen:
                break
        return b"".join(s)


# --------------------------------------------------------------------------- #
# 图片类型
# --------------------------------------------------------------------------- #
def _image_ext(b):
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if b[:2] == b"BM":
        return "bmp"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    if b[:2] == b"\x00\x00" and b[2:4] == b"\x00\x00":
        return None
    return None


_STOP_MAGIC = (b"HUFF", b"CDIC", b"INDX", b"FLIS", b"FCIS", b"DATP", b"SRCS",
               b"CMET", b"BOUND", b"\x00\x00\x00\x00")


# --------------------------------------------------------------------------- #
# 主体
# --------------------------------------------------------------------------- #
class MobiBook:
    """解析后的 MOBI/AZW3。"""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        self.title = os.path.basename(path)
        self.author = ""
        self.publisher = ""
        self.encoding = "utf-8"
        self.text = b""
        self.images = []          # [(bytes, ext)]
        self.cover_index = 0
        self.is_kf8 = False
        self.compression = 0
        self.text_length_declared = 0
        self.record_size = 4096
        self._parse()

    # ---- 解析 ------------------------------------------------------------- #
    def _parse(self):
        pdb = PDB(self.data)
        rec0 = pdb.record(0)
        hdr = MobiHeader(rec0)
        exth = hdr.exth(rec0)

        # 标题 / 作者
        if hdr.has_mobi and hdr.full_name_length and hdr.full_name_offset:
            try:
                name = rec0[hdr.full_name_offset:
                            hdr.full_name_offset + hdr.full_name_length]
                self.title = name.decode("utf-8", "replace").strip() or self.title
            except Exception:
                pass
        self.author = self._exth_str(exth, 100)
        self.publisher = self._exth_str(exth, 101)

        # KF8（AZW3）识别
        #
        # dual 格式：EXTH 121 存的是「KF8 header 所在记录的索引」，
        # 该索引的前一条记录内容必须是 b'BOUNDARY'。
        # KF8 与 MOBI6 共用同一张 PDB 记录表，KF8 的正文记录紧跟在
        # KF8 header 记录之后。
        kf8_index = None
        if 121 in exth and len(exth[121][0]) >= 4:
            k = struct.unpack(">I", exth[121][0][:4])[0]
            if (k != 0xFFFFFFFF and k > 0 and pdb.has(k - 1) and pdb.has(k)
                    and pdb.record(k - 1)[:8] == b"BOUNDARY"):
                kf8_index = k

        hdr_use = hdr
        text_start = 1
        if kf8_index is not None:
            try:
                krec0 = pdb.record(kf8_index)
                khdr = MobiHeader(krec0)
                if khdr.has_mobi and khdr.text_length > 0:
                    hdr_use = khdr
                    text_start = kf8_index + 1
                    self.is_kf8 = True
                    kexth = khdr.exth(krec0)
                    if not self.author:
                        self.author = self._exth_str(kexth, 100)
                    if not self.publisher:
                        self.publisher = self._exth_str(kexth, 101)
                    if 129 in kexth and len(kexth[129][0]) >= 4:
                        self.cover_index = struct.unpack(
                            ">I", kexth[129][0][:4])[0]
            except MobiError:
                pass

        self.encoding = "utf-8" if hdr_use.text_encoding == 65001 else "cp1252"
        self.compression = hdr_use.compression
        self.text_length_declared = hdr_use.text_length
        self.record_size = hdr_use.record_size or 4096

        if hdr_use.encryption:
            raise MobiError("该文件带 DRM 加密，无法解析")

        # 文本
        self.text = self._extract_text(pdb, hdr_use, text_start)

        # 图片
        self.images = self._extract_images(pdb, hdr_use)

        # 封面索引（EXTH 129）
        if 129 in exth and len(exth[129][0]) >= 4:
            self.cover_index = struct.unpack(">I", exth[129][0][:4])[0]

    @staticmethod
    def _exth_str(exth, typ):
        vals = exth.get(typ)
        if not vals:
            return ""
        v = vals[0]
        if len(v) >= 4 and v[:4] == b"\x00\x00\x00\x00":
            return ""
        return v.decode("utf-8", "replace").strip("\x00").strip()

    def _extract_text(self, pdb, hdr, start=1):
        n = min(hdr.record_count, pdb.num_records - start)
        if n <= 0:
            raise MobiError("没有文本记录")
        recs = [pdb.record(i) for i in range(start, start + n)]
        rec_size = hdr.record_size or 4096

        if hdr.compression == 1:
            unpack = lambda b: b
        elif hdr.compression == 2:
            unpack = lz77_decompress
        elif hdr.compression == 17480:
            ho = hdr.huffman_record_offset
            hc = hdr.huffman_record_count or 1
            huffs = [pdb.record(ho + i) for i in range(hc)]
            reader = HuffReader(huffs)
            unpack = lambda b: reader.unpack(b, rec_size)
        else:
            raise MobiError("不支持的压缩类型：%d" % hdr.compression)

        # 每条记录解压后应恰为 record_size（末条除外），
        # 记录尾部常有填充字节，必须逐条截断，否则填充会混进正文。
        parts = []
        for r in recs:
            d = unpack(r)
            if len(d) > rec_size:
                d = d[:rec_size]
            parts.append(d)
        raw = b"".join(parts)

        if hdr.text_length and len(raw) > hdr.text_length:
            raw = raw[:hdr.text_length]
        return raw

    def _extract_images(self, pdb, hdr):
        """图片记录自 first_image_index 起连续存放，直到遇到索引区为止。

        注意：first_non_book_index 往往小于 first_image_index
        （索引区在正文之后、图片之前），不能用作上界。
        """
        start = hdr.first_image_index
        if not start or not pdb.has(start):
            return []
        out = []
        i = start
        while i < pdb.num_records:
            rec = pdb.record(i)
            if not rec:
                break
            if rec[:4] in _STOP_MAGIC:
                break
            ext = _image_ext(rec)
            if ext is None:
                break
            out.append((rec, ext))
            i += 1
        return out

    # ---- 输出 ------------------------------------------------------------- #
    def to_html(self):
        """返回规范化后的 HTML 文本（str）。"""
        raw = self.text
        enc = self.encoding

        # 1) 在字节层面插入 filepos 锚点（filepos 是文本字节偏移），
        #    插入点若落在 <...> 内部会破坏标签，必须后移到 '>' 之后。
        positions = set()
        for m in re.finditer(rb'filepos\s*=\s*["\']?(\d+)["\']?', raw):
            positions.add(int(m.group(1)))
        for p in sorted(positions, reverse=True):
            if 0 <= p <= len(raw):
                pos = p
                lt = raw.rfind(b"<", 0, pos)
                if lt != -1:
                    gt = raw.find(b">", lt)
                    if gt != -1 and lt < pos <= gt:
                        pos = gt + 1
                raw = raw[:pos] + b'<a id="fp%d"></a>' % p + raw[pos:]

        try:
            txt = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            txt = raw.decode("utf-8", "replace")

        # 2) filepos 链接 -> 锚点链接
        txt = re.sub(r'filepos\s*=\s*["\']?(\d+)["\']?',
                     lambda m: 'href="#fp%d"' % int(m.group(1)), txt)

        # 3) 图片：recindex -> 本地文件
        txt = self._rewrite_images(txt)

        # 4) 清理 Kindle 私有标签
        txt = re.sub(r"</?mbp:[a-zA-Z]+[^>]*>", "", txt)
        txt = re.sub(r"<guide>.*?</guide>", "", txt, flags=re.S | re.I)
        txt = re.sub(r"<a[^>]*filepos[^>]*>\s*</a>", "", txt)

        return self._normalize_document(txt)

    def toc_from_html(self, html):
        """从正文里抽取目录。

        优先 <h1>-<h3>；若没有，则取文档前 20% 内的内部锚点链接
        （MOBI 的目录页通常就是一组 filepos 链接）。
        """
        toc = []
        for m in re.finditer(r"<h([1-3])[^>]*>(.*?)</h\1>", html,
                             flags=re.S | re.I):
            text = re.sub(r"<[^>]+>", "", m.group(2))
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                toc.append((text[:80], "h"))

        if toc:
            return toc

        cutoff = len(html) // 5
        seen = set()
        for m in re.finditer(r'<a[^>]*href="#fp(\d+)"[^>]*>(.*?)</a>',
                             html, flags=re.S | re.I):
            if m.start() > cutoff:
                break
            anchor = m.group(1)
            if anchor in seen:
                continue
            text = re.sub(r"<[^>]+>", "", m.group(2))
            text = re.sub(r"\s+", " ", text).strip()
            if not text or len(text) > 120:
                continue
            seen.add(anchor)
            toc.append((text[:80], "fp" + anchor))
            if len(toc) >= 300:
                break
        return toc

    def _rewrite_images(self, txt):
        def repl(m):
            tag = m.group(0)
            rm = re.search(r'recindex\s*=\s*["\']?(\d+)["\']?', tag)
            if not rm:
                return tag
            idx = int(rm.group(1))
            if idx >= len(self.images):
                return ""
            ext = self.images[idx][1]
            tag = re.sub(r'\srecindex\s*=\s*["\']?\d+["\']?', "", tag)
            if "src=" in tag:
                return tag
            return tag[:-1] + ' src="images/%05d.%s">' % (idx, ext)

        txt = re.sub(r"<img\b[^>]*>", repl, txt, flags=re.I)
        return txt

    @staticmethod
    def _normalize_document(txt):
        """合并多个 HTML 文档为一个合法文档。"""
        styles = []
        for m in re.finditer(r"<style\b[^>]*>(.*?)</style>", txt, flags=re.S | re.I):
            styles.append(m.group(1))
        for m in re.finditer(r"<link\b[^>]*rel=[\"']?stylesheet[\"']?[^>]*>",
                             txt, flags=re.I):
            styles.append(m.group(0))
        for m in re.finditer(r"<style\b[^>]*src=[\"']([^\"']+)[\"'][^>]*>",
                             txt, flags=re.I):
            styles.append('@import url("%s");' % m.group(1))

        body = re.sub(r"<head\b[^>]*>.*?</head>", "", txt, flags=re.S | re.I)
        body = re.sub(r"</?html[^>]*>", "", body, flags=re.I)
        body = re.sub(r"</?body[^>]*>", "", body, flags=re.I)
        body = re.sub(r"<head\b[^>]*>", "", body, flags=re.I)
        body = re.sub(r"</?head[^>]*>", "", body, flags=re.I)
        body = re.sub(r"<\?xml[^>]*\?>", "", body)
        body = re.sub(r"<!DOCTYPE[^>]*>", "", body, flags=re.I)

        head = "<meta charset=\"utf-8\">\n"
        for s in styles:
            head += s + "\n"

        result = ("<html><head>%s</head><body>%s</body></html>"
                  % (head, body))

        # MOBI 正文里常有非法嵌套（例如 </tr><a></a></table>），
        # 浏览器会做 foster parenting 把内容挪出表格，造成「属性值被当成
        # 文本显示」之类的错位。用 lxml 解析一遍以修复结构。
        try:
            from lxml import html as lhtml
            doc = lhtml.fromstring(result)
            result = lhtml.tostring(doc, encoding="unicode")
        except Exception:
            pass
        return result

    def write_to(self, outdir):
        """写出 index.html 与 images/，返回入口文件路径。"""
        os.makedirs(outdir, exist_ok=True)
        imgdir = os.path.join(outdir, "images")
        os.makedirs(imgdir, exist_ok=True)
        for i, (blob, ext) in enumerate(self.images):
            with open(os.path.join(imgdir, "%05d.%s" % (i, ext)), "wb") as f:
                f.write(blob)
        # 封面（EXTH 129 指向相对 first_image_index 的偏移）
        if self.images and 0 <= self.cover_index < len(self.images):
            blob, ext = self.images[self.cover_index]
            with open(os.path.join(outdir, "cover.%s" % ext), "wb") as f:
                f.write(blob)
        html = self.to_html()
        index = os.path.join(outdir, "index.html")
        with open(index, "w", encoding="utf-8") as f:
            f.write(html)
        return index


def load_mobi(path):
    return MobiBook(path)
