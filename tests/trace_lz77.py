# -*- coding: utf-8 -*-
"""定位 LZ77 解压出错的确切位置与上下文。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader  # noqa: E402


def lz77_trace(data, rec_index, limit=20):
    out = bytearray()
    i = 0
    n = len(data)
    errors = []
    steps = 0
    while i < n:
        c = data[i]
        start = i
        i += 1
        if c == 0x00 or 0x09 <= c <= 0x7F:
            out.append(c)
        elif 0x01 <= c <= 0x08:
            out += data[i:i + c]
            i += c
        elif c >= 0xC0:
            out.append(0x20)
            out.append(c ^ 0x80)
        else:
            if i >= n:
                errors.append((start, "截断：缺少低字节", c, None, len(out)))
                break
            v = (c << 8) | data[i]
            i += 1
            length = 3 + (v & 0x07)
            dist = (v >> 3) & 0x07FF
            src = len(out) - dist
            if src < 0 or src + length > len(out):
                errors.append((start, "越界", v, (length, dist, src), len(out)))
                if len(errors) >= limit:
                    break
                continue
            for k in range(length):
                out.append(out[src + k])
        steps += 1
    return out, errors, steps


def main():
    path = sys.argv[1]
    data = open(path, "rb").read()
    pdb = PDB(data)
    hdr = MobiHeader(pdb.record(0))
    n = min(hdr.record_count, pdb.num_records - 1)
    print("%s  records=%d  text_length=%d  record_size=%d"
          % (os.path.basename(path), n, hdr.text_length, hdr.record_size))
    total = 0
    for ri in range(1, 1 + n):
        rec = pdb.record(ri)
        out, errs, steps = lz77_trace(rec, ri)
        total += len(out)
        tag = "OK " if not errs else "ERR"
        print("  rec%-3d 压缩=%-6d 解压=%-6d %s"
              % (ri, len(rec), len(out), tag))
        for (off, kind, v, extra, outlen) in errs[:5]:
            print("      @%d %s  byte=0x%02x v=%s extra=%s outlen=%d"
                  % (off, kind, v if isinstance(v, int) else 0,
                     hex(v) if isinstance(v, int) else v, extra, outlen))
            ctx = rec[max(0, off - 8):off + 8]
            print("      上下文: %s" % ctx.hex(" "))
            print("      已输出尾部: %r" % bytes(out[-40:]))
    print("  合计解压=%d 声明=%d 差=%+d" % (total, hdr.text_length,
                                          total - hdr.text_length))


if __name__ == "__main__":
    main()
