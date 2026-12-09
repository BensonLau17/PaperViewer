# -*- coding: utf-8 -*-
"""诊断 dual MOBI 的 KF8 部分：EXTH 121 是记录索引，KF8 是内嵌 PDB。"""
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

print("文件 %d 字节，外层 %d 条记录" % (len(data), pdb.num_records))
print("mobi_version(file_version)=%d  mobi_type=%d"
      % (hdr.file_version, hdr.mobi_type))
print("EXTH 121 原始: %r" % (exth.get(121),))

if 121 not in exth:
    print("无 121")
    sys.exit(0)

k = struct.unpack(">I", exth[121][0][:4])[0]
print("EXTH121 = %d (记录索引)" % k)
print("  record[%d-1=%d] 内容 = %r"
      % (k, k - 1, pdb.record(k - 1)[:32] if pdb.has(k - 1) else None))
print("  record[%d] 偏移 = %d，内容头 = %s"
      % (k, pdb.offsets[k] if pdb.has(k) else -1,
         pdb.record(k)[:24].hex(" ") if pdb.has(k) else "-"))

print("\n全部外层记录:")
for i in range(pdb.num_records):
    r = pdb.record(i)
    print("  rec%-3d off=%-8d len=%-7d head=%-24s %r"
          % (i, pdb.offsets[i], len(r), r[:12].hex(" "),
             r[:16].split(b"\x00")[0][:16]))

# KF8 内嵌 PDB：从 record k 的偏移开始
if pdb.has(k):
    koff = pdb.offsets[k]
    print("\nKF8 起始偏移 = %d" % koff)
    print("该处前 80 字节:")
    for o in range(0, 80, 16):
        chunk = data[koff + o:koff + o + 16]
        print("   %04x  %-48s %s"
              % (o, chunk.hex(" "),
                 "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)))
    # 尝试 A：KF8 PDB 记录表偏移是绝对文件偏移
    # 尝试 B：相对 koff
    for mode in ("绝对", "相对"):
        try:
            if mode == "绝对":
                # 在 koff 处找 PDB 头
                sub = PDB(data[koff:], base=0)
                sub_offsets = [o + koff for o in sub.offsets]
            else:
                sub = PDB(data[koff:], base=0)
                sub_offsets = list(sub.offsets)
            print("\n[KF8 PDB %s] 记录数=%d" % (mode, sub.num_records))
            for i in range(min(3, sub.num_records)):
                print("   rec%-2d off=%-8d len=%-6d head=%s"
                      % (i, sub.offsets[i], len(sub.record(i)),
                         sub.record(i)[:12].hex(" ")))
            h = MobiHeader(sub.record(0))
            print("   压缩=%d text_length=%d record_count=%d enc=%d "
                  "file_version=%d"
                  % (h.compression, h.text_length, h.record_count,
                     h.text_encoding, h.file_version))
        except Exception as e:
            print("\n[KF8 PDB %s] 失败: %s: %s" % (mode, type(e).__name__, e))
