# -*- coding: utf-8 -*-
"""LZ77 回溯距离变体实验：用「每个 record 解压后应为 4096 字节」做判定。"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader  # noqa: E402

VARIANTS = {
    "A: dist=(c>>3)&0x7FF, src=len-dist-1": (0x7FF, 1),
    "B: dist=(c>>3)&0x7FF, src=len-dist":   (0x7FF, 0),
    "C: dist=(c>>3)&0x1FFF, src=len-dist-1": (0x1FFF, 1),
    "D: dist=(c>>3)&0x1FFF, src=len-dist":   (0x1FFF, 0),
    "E: dist=(c>>3)&0x3FF,  src=len-dist-1": (0x3FF, 1),
    "F: dist=(c>>3)&0x3FF,  src=len-dist":   (0x3FF, 0),
}


def lz77(data, mask, bias):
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
        else:
            if i >= n:
                break
            c = (c << 8) | data[i]
            i += 1
            length = 3 + (c & 0x07)
            dist = (c >> 3) & mask
            src = len(out) - dist - bias
            if src < 0:
                return None
            for k in range(length):
                out.append(out[src + k])
    return bytes(out)


def main():
    path = sys.argv[1]
    data = open(path, "rb").read()
    pdb = PDB(data)
    hdr = MobiHeader(pdb.record(0))
    n = min(hdr.record_count, pdb.num_records - 1)
    recs = [pdb.record(i) for i in range(1, 1 + n)]
    print("文件: %s  text_length=%d  records=%d  record_size=%d"
          % (os.path.basename(path), hdr.text_length, n, hdr.record_size))
    print("压缩数据: %s" % ", ".join(str(len(r)) for r in recs))
    print()

    for name, (mask, bias) in VARIANTS.items():
        lens = []
        bad = False
        first = None
        for r in recs:
            o = lz77(r, mask, bias)
            if o is None:
                bad = True
                break
            lens.append(len(o))
            if first is None:
                first = o
        if bad:
            print("%-42s 越界失败" % name)
            continue
        total = sum(lens)
        head_ok = first[:5].lstrip()[:1] == b"<"
        full = len(recs) > 1 and all(x == 4096 for x in lens[:-1])
        print("%-42s 各记录=%s 总=%d (声明 %d, 差 %+d) 首记录以<开头=%s 前%d条均4096=%s"
              % (name, lens, total, hdr.text_length, total - hdr.text_length,
                 head_ok, len(lens) - 1, full))
        print("      开头: %r" % first[:80])


if __name__ == "__main__":
    main()
