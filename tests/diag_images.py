# -*- coding: utf-8 -*-
"""诊断 MOBI 图片记录定位。"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader, _image_ext  # noqa: E402

path = sys.argv[1]
data = open(path, "rb").read()
pdb = PDB(data)
rec0 = pdb.record(0)
hdr = MobiHeader(rec0)
exth = hdr.exth(rec0)

print("记录总数            : %d" % pdb.num_records)
print("first_image_index   : %d" % hdr.first_image_index)
print("first_non_book_index: %d" % hdr.first_non_book_index)
print("huffman_record_off  : %d (count %d)"
      % (hdr.huffman_record_offset, hdr.huffman_record_count))
print("text records        : 1 .. %d" % hdr.record_count)
print("EXTH 121(KF8边界)   : %s" % ("有" if 121 in exth else "无"))
print("EXTH 129(封面)      : %s"
      % (struct.unpack(">I", exth[129][0][:4])[0] if 129 in exth else "无"))
print("EXTH 131(缩略图)    : %s"
      % (struct.unpack(">I", exth[131][0][:4])[0] if 131 in exth else "无"))
print()
print("全部记录概览：")
for i in range(pdb.num_records):
    r = pdb.record(i)
    ext = _image_ext(r)
    magic = r[:4].hex()
    kind = "IMG(%s)" % ext if ext else ("TEXT" if 1 <= i <= hdr.record_count
                                        else "?")
    if r[:4] in (b"INDX", b"FLIS", b"FCIS", b"DATP", b"SRCS", b"CMET"):
        kind = "IDX/" + r[:4].decode()
    print("  rec%-4d len=%-8d magic=%-10s %s" % (i, len(r), magic, kind))

print()
print("正文中的图片引用:")
try:
    txt = data  # 占位
    from pv.mobi import MobiBook
    b = MobiBook(path)
    html = b.text.decode(b.encoding, "replace")
    import re
    refs = re.findall(r'(?:recindex|lowrecindex|hirecindex)\s*=\s*["\']?(\d+)',
                      html)
    print("  引用计数=%d 值=%s" % (len(refs), sorted(set(refs))[:20]))
    print("  img 标签数=%d" % len(re.findall(r"<img\b", html, re.I)))
except Exception as e:
    print("  解析失败:", e)
