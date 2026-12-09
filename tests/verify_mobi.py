# -*- coding: utf-8 -*-
"""用 MobiBook 实际路径校验解压正确性（含 KF8 选择与逐记录截断）。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import MobiBook  # noqa: E402


def check(path):
    name = os.path.basename(path)
    print("=" * 70)
    print(name)
    try:
        b = MobiBook(path)
    except Exception as e:
        print("  FAIL %s: %s" % (type(e).__name__, e))
        return False

    comp = {1: "无压缩", 2: "LZ77", 17480: "HUFF/CDIC"}.get(b.compression, "?")
    ok = (len(b.text) == b.text_length_declared)
    print("  压缩=%s(%d)  KF8=%s  记录大小=%d"
          % (comp, b.compression, b.is_kf8, b.record_size))
    print("  声明文本长度=%d  实际解压=%d  -> %s"
          % (b.text_length_declared, len(b.text),
             "一致 ✓" if ok else "差 %+d ✗" % (len(b.text) - b.text_length_declared)))
    print("  标题=%r  作者=%r  图片=%d  编码=%s"
          % (b.title, b.author, len(b.images), b.encoding))

    try:
        txt = b.text.decode(b.encoding)
    except Exception:
        txt = b.text.decode("utf-8", "replace")
    plain = re.sub(r"<[^>]+>", " ", txt)
    plain = re.sub(r"\s+", " ", plain).strip()
    print("  可读字符=%d" % len(plain))
    print("  开头: %s" % plain[:120])
    tags = sorted(set(t.lower() for t in re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)", txt)))
    print("  标签: %s" % ", ".join(tags[:16]))
    bad = [t for t in tags if len(t) > 12 or re.search(r"\d{3,}", t)]
    if bad:
        print("  可疑标签: %s" % ", ".join(bad[:8]))
        ok = False
    return ok


def main():
    res = [check(p) for p in sys.argv[1:]]
    print("\n合计 %d/%d 通过" % (sum(1 for r in res if r), len(res)))
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
