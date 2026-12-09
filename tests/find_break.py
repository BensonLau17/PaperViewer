# -*- coding: utf-8 -*-
"""精确定位 align="center" 被破坏的位置：对比原始解压字节与最终 HTML。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pv.mobi import MobiBook  # noqa: E402

path = sys.argv[1]
b = MobiBook(path)
raw = b.text

print("原始解压字节数: %d  声明: %d" % (len(raw), b.text_length_declared))

# 原始字节里 align="center" 的出现次数与是否被拆断
n_full = raw.count(b'align="center"')
n_break = len(re.findall(rb'align="c[^e"]', raw))
print('原始: align="center" 完整出现 %d 次，可疑断裂 %d 处' % (n_full, n_break))

for m in re.finditer(rb'align="c[^e"]', raw):
    s = max(0, m.start() - 60)
    print("  断裂@%d: %r" % (m.start(), raw[s:m.start() + 60]))

# 记录边界
print("\nrecord 边界 (4096 的倍数):")
for k in range(1, 5):
    off = k * 4096
    if off < len(raw):
        print("  %6d: %r" % (off, raw[off - 24:off + 24]))

html = b.to_html()
print("\n最终 HTML 中 align=\"c 断裂:")
for m in re.finditer(r'align="c[^e"]', html):
    s = max(0, m.start() - 80)
    print("  @%d: %r" % (m.start(), html[s:m.start() + 80]))

# 检查是否有换行插入
if '\n' in html:
    idxs = [i for i, ch in enumerate(html) if ch == "\n"]
    print("\nHTML 中换行数: %d，前 5 处: %s" % (len(idxs), idxs[:5]))
else:
    print("\nHTML 中无换行")
