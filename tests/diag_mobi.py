# -*- coding: utf-8 -*-
"""MOBI/AZW3 解压正确性诊断：比对 header 声明的文本长度与实际解压长度。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import PDB, MobiHeader, lz77_decompress, HuffReader  # noqa: E402


def diagnose(path):
    print("=" * 72)
    print(os.path.basename(path))
    data = open(path, "rb").read()
    pdb = PDB(data)
    rec0 = pdb.record(0)
    hdr = MobiHeader(rec0)
    exth = hdr.exth(rec0)
    print("  PDB 记录数        : %d" % pdb.num_records)
    print("  压缩类型          : %d (%s)" % (
        hdr.compression,
        {1: "无压缩", 2: "PalmDOC LZ77", 17480: "HUFF/CDIC"}.get(
            hdr.compression, "未知")))
    print("  声明文本长度      : %d 字节" % hdr.text_length)
    print("  文本记录数        : %d  (每条 %d 字节)" % (hdr.record_count,
                                                     hdr.record_size))
    print("  文本编码          : %d" % hdr.text_encoding)
    print("  EXTH 记录数       : %d" % len(exth))
    if 121 in exth:
        import struct
        b = struct.unpack(">I", exth[121][0][:4])[0]
        print("  KF8 边界          : %d" % b)
    print("  first_image_index : %d" % hdr.first_image_index)
    print("  huffman 记录      : off=%d count=%d" % (hdr.huffman_record_offset,
                                                    hdr.huffman_record_count))

    # 实际解压（不截断），验证长度
    n = min(hdr.record_count, pdb.num_records - 1)
    recs = [pdb.record(i) for i in range(1, 1 + n)]
    raw_len = sum(len(r) for r in recs)
    print("  压缩数据总长      : %d 字节" % raw_len)
    try:
        if hdr.compression == 1:
            out = b"".join(recs)
        elif hdr.compression == 2:
            out = b"".join(lz77_decompress(r) for r in recs)
        elif hdr.compression == 17480:
            ho = hdr.huffman_record_offset
            hc = hdr.huffman_record_count or 1
            huffs = [pdb.record(ho + i) for i in range(hc)]
            reader = HuffReader(huffs)
            out = b"".join(reader.unpack(r) for r in recs)
        else:
            out = b""
    except Exception as e:
        print("  解压失败          : %s: %s" % (type(e).__name__, e))
        return False

    ok = (len(out) == hdr.text_length)
    print("  实际解压长度      : %d 字节  -> %s"
          % (len(out), "与声明一致 ✓" if ok else
             "不一致（差 %+d）✗" % (len(out) - hdr.text_length)))

    enc = "utf-8" if hdr.text_encoding == 65001 else "cp1252"
    try:
        txt = out.decode(enc)
    except Exception:
        txt = out.decode("utf-8", "replace")
    plain = re.sub(r"<[^>]+>", " ", txt)
    plain = re.sub(r"\s+", " ", plain).strip()
    print("  正文可读字符数    : %d" % len(plain))
    print("  正文开头          : %s" % plain[:150])
    tags = re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)", txt)
    print("  常见标签          : %s" % ", ".join(
        sorted(set(t.lower() for t in tags))[:18]))
    return ok


def main():
    paths = sys.argv[1:]
    res = [diagnose(p) for p in paths]
    print("\n解压长度校验：%d/%d 一致" % (sum(1 for r in res if r), len(res)))
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
