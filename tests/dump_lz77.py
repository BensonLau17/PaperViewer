# -*- coding: utf-8 -*-
"""dump MOBI record 1 的原始字节并手工走一遍 LZ77，观察在何处出错。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader  # noqa: E402

path = sys.argv[1]
data = open(path, "rb").read()
pdb = PDB(data)
hdr = MobiHeader(pdb.record(0))

print("记录表 (前 6 条):")
for i in range(min(6, pdb.num_records)):
    print("  rec%-2d off=%-8d len=%-8d head=%s"
          % (i, pdb.offsets[i], pdb.ends[i] - pdb.offsets[i],
             pdb.record(i)[:12].hex()))

r1 = pdb.record(1)
print("\nrecord 1 前 96 字节 hex:")
for off in range(0, min(96, len(r1)), 16):
    chunk = r1[off:off + 16]
    print("  %04x  %-48s %s"
          % (off, chunk.hex(" "),
             "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)))

print("\n逐符号手工解码（前 40 个符号）:")
out = bytearray()
i = 0
count = 0
while i < len(r1) and count < 40:
    c = r1[i]
    start_i = i
    if c == 0x00 or 0x09 <= c <= 0x7F:
        out.append(c)
        print("  @%-4d literal   0x%02x %r" % (start_i, c, chr(c)))
        i += 1
    elif 0x01 <= c <= 0x08:
        seg = r1[i + 1:i + 1 + c]
        out += seg
        print("  @%-4d copy%-2d   %r" % (start_i, c, seg[:30]))
        i += 1 + c
    else:
        v = (c << 8) | r1[i + 1]
        length = 3 + (v & 0x07)
        dist = (v >> 3) & 0x07FF
        src = len(out) - dist - 1
        flag = "" if src >= 0 else "   <== 越界! outlen=%d" % len(out)
        print("  @%-4d backref   v=0x%04x len=%d dist=%d src=%d%s"
              % (start_i, v, length, dist, src, flag))
        if src < 0:
            break
        for k in range(length):
            out.append(out[src + k])
        i += 2
    count += 1

print("\n已解出 %d 字节: %r" % (len(out), bytes(out[:120])))
