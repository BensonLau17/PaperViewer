# -*- coding: utf-8 -*-
"""诊断 AZW3 的 KF8 边界与内嵌 PDB 的偏移基准（绝对 / 相对）。"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader  # noqa: E402

path = sys.argv[1]
data = open(path, "rb").read()
pdb = PDB(data)
rec0 = pdb.record(0)
hdr = MobiHeader(rec0)
exth = hdr.exth(rec0)

print("文件大小: %d  外层记录数: %d" % (len(data), pdb.num_records))
print("EXTH 类型: %s" % sorted(exth.keys()))
if 121 not in exth:
    print("无 EXTH 121 —— 不是 KF8 双格式")
    sys.exit(0)

b = struct.unpack(">I", exth[121][0][:4])[0]
print("KF8 boundary = %d (0x%x)" % (b, b))
print("boundary 处前 16 字节: %s" % data[b:b + 16].hex(" "))
print("boundary 处 PDB name: %r" % data[b:b + 32].split(b"\x00")[0])

if data[b:b + 4] in (b"BOOK", b"TEXt"):
    print("  -> boundary 指向 PDB type 字段")
if data[b + 60:b + 64] == b"BOOK":
    print("  -> boundary 指向完整 PDB 头（偏移 60 处是 type）")

# 尝试两种解析
for mode in ("绝对偏移", "相对 boundary"):
    try:
        if mode == "绝对偏移":
            sub = PDB(data, base=b)
        else:
            sub = PDB(data[b:], base=0)
        print("\n[%s] 记录数=%d" % (mode, sub.num_records))
        for i in range(min(4, sub.num_records)):
            r = sub.record(i)
            print("   rec%-2d off=%-8d len=%-6d head=%s"
                  % (i, sub.offsets[i], len(r), r[:12].hex(" ")))
        try:
            h = MobiHeader(sub.record(0))
            print("   压缩=%d text_length=%d record_count=%d encoding=%d "
                  "first_image=%d"
                  % (h.compression, h.text_length, h.record_count,
                     h.text_encoding, h.first_image_index))
        except Exception as e:
            print("   header 解析失败:", e)
    except Exception as e:
        print("\n[%s] 解析失败: %s: %s" % (mode, type(e).__name__, e))
