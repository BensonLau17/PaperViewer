# -*- coding: utf-8 -*-
"""回归测试：OPF 里带 XML 注释 / 处理指令时 _parse_opf 不能崩。

之前 root.iter() 会把注释节点也交出来，el.tag 是 lxml 的工厂函数（不是字符串），
"}" in el.tag 直接 TypeError，导致（例如）含注释的《神曲》epub 打不开。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.books import _parse_opf  # noqa: E402

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package version="2.0" xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>测试书</dc:title>
<!-- Extra MetaData from RESC -->
<meta name="cover" content="cover"/><?pi test?>
</metadata>
<manifest>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="c1" href="Text/ch1.xhtml" media-type="application/xhtml+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
</manifest>
<spine toc="ncx"><itemref idref="c1"/></spine>
</package>
"""


def main():
    d = tempfile.mkdtemp(prefix="pv_opf_")
    p = os.path.join(d, "content.opf")
    with open(p, "w", encoding="utf-8") as f:
        f.write(OPF)
    manifest, spine, css = _parse_opf(p)
    assert spine == ["Text/ch1.xhtml"], spine
    assert css == ["style.css"], css
    assert manifest.get("c1") == "Text/ch1.xhtml" and manifest.get("ncx") == "toc.ncx"
    print("OPF comment test OK: manifest=%d spine=%d css=%d" % (len(manifest), len(spine), len(css)))


if __name__ == "__main__":
    main()
