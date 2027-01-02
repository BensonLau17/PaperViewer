# PaperViewer 有声书（离线神经网络情感朗读）

在 DarkBlueLinux 自带的 **PaperViewer** 阅读器上加了一个「有声书」面板：用**完全离线**的神经网络 TTS
把 PDF / EPUB / MOBI / AZW3 / CHM 里的文字**有感情地**读出来，支持字幕跟随、自动翻页/切章、
旁白与对白角色配音，还能把整本书导出成 WAV / MP3。

默认引擎为 **ZipVoice**（零样本真人音色克隆，中英双语，语音自然度和韵律明显优于传统合成音色），
保留 **Kokoro v1.1-zh** 作为备选引擎。

**默认音色是用户本人录音**：用《春望》《山海经》《庐山谣寄卢侍御虚舟》三段自录音频各截取 6~12 秒的干净片段
（裁掉首尾静音、峰值归一到 0.9、24 kHz / 16-bit / 单声道 WAV）并配上逐字稿，作为内置参考音色
「我的声音·春望 / 我的声音·山海经 / 我的声音·庐山谣」。旁白、对白、温柔三个槽位默认都用
「我的声音·春望」，朗读任何书都是用户自己的音色；面板里可随时切到另外两段或原来的三段真人参考音色。
这三段参考 WAV 属个人声音数据，**不在仓库里**（见 `voices/zipvoice/.gitignore`）；把它们放到
`models/zipvoice/voices/` 下、文件名保持 `mine_chunwang.wav` / `mine_shanhaijing.wav` / `mine_lushan.wav` 即自动成为默认音色，
缺失时程序跳过这些条目，默认下标 0 回退到模型自带 `test_wavs/` 的「新闻女声·清亮」。

> 原有 `/opt/paperviewer` 与 `/usr/bin/paperviewer` 未做任何修改；
> 有声书是独立包 `/opt/audiobook`，入口 `paperviewer-audiobook`，窗口内嵌 PaperViewer 主界面。

> **仓库位置（分支 `feature/audiobook`）**：全部源码在本目录 `audiobook/`（Python 包 `audiobook/`、`install.sh`、
> 桌面图标 `data/`、首启自检 `tests/`、参考音色清单 `voices/zipvoice/voices.json`）。模型权重、离线依赖
> （`site/`、`models/`，约 400 MB）与用户个人录音不入库，安装前需放到 `/opt/audiobook/` 下，详见第 8 节。
> 安装：在仓库根目录执行 `sudo sh audiobook/install.sh`。

---

## 1. 启动方式

- 应用程序菜单 → **PaperViewer 有声书**（蓝色书本 + 声波图标），或桌面快捷方式
- 终端：`paperviewer-audiobook [书籍文件]`
  - `paperviewer-audiobook --no-panel 书.epub`：以普通 PaperViewer 启动
  - `paperviewer-audiobook --batch …`：命令行批处理，见第 5 节

打开书后，右侧停靠面板 **「有声书 · 离线情感朗读」**：

| 控件 | 作用 |
| --- | --- |
| **F9** / 工具栏「朗读」 | 显示/聚焦有声书面板 |
| **Ctrl+Alt+P** / 「开始朗读」 | 从当前页/当前章开始朗读；再次按下 = 暂停/继续 |
| 停止 / 上一句 / 下一句 | 断点停在下句，方便回听 |
| 语音引擎 | `ZipVoice · 真人音色克隆（推荐）` / `Kokoro · 103 音色（备选）` |
| 语速 0.70×~1.40× | 基准语速，由模型原生 `speed` 控制（每句随情绪上下浮动） |
| 情感强度 0~1.6 | 0 = 平铺直叙，1.0 = 标准，1.6 = 更明显 |
| 情感朗读 | 关掉后所有句子都用平静的默认语气 |
| 对白用角色音色 | 引号里的人物对白改用「对白」音色，旁白保持「旁白」音色 |
| 旁白 / 对白 / 温柔 | 三个音色槽位：ZipVoice 下默认均为「我的声音·春望」，可切到「我的声音·山海经 / 庐山谣」或男声/女声参考音色；Kokoro 下选 103 个合成音色 |
| 导入自己的参考音色 | ZipVoice 下导入 5~15 秒清晰人声 WAV + 对应的逐字稿，克隆你喜欢的音色 |
| 跟随朗读自动翻页/切章 | 读到哪页/哪章，PaperViewer 自动翻到哪（同步更新阅读进度） |
| 导出本章 / 导出整本 | 按章生成音频文件（有 `ffmpeg` 时自动转 MP3，否则 WAV），附 `playlist.m3u` |

朗读时面板显示当前句字幕、句序号、旁白/对白、情绪标签（○ 平静 ☺ 喜悦 ♡ 温柔 ☂ 悲伤 ✹ 愤怒 ▲ 紧张 ？惊讶 ★ 激动 ◆ 庄重）与强度百分比、
实际使用的音色与合成进度。

首次朗读某句话需要跑一次神经网络；合成结果按「引擎 + 文本 + 音色 + 语速」缓存在
`~/.cache/audiobook/tts/`（上限约 400 MB，超出自动淘汰最久未用的），之后重听/重读是即时的。
缓存冷且 CPU 较慢时，句子之间可能有短暂等待（状态栏提示「正在合成第 N 句…」）。

---

## 2. 安装位置

```
/opt/audiobook/
├── app/audiobook/                 程序（纯 Python）
│   ├── app.py                     入口：PaperViewer 主窗口 + 有声书停靠面板
│   ├── panel.py                   面板 UI（PyQt5，含引擎切换与参考音色导入）
│   ├── engine.py                  预取合成 + 逐句播放的线程编排
│   ├── synth.py                   渲染、缓存、整书导出
│   ├── tts.py                     sherpa-onnx / ZipVoice + Kokoro 离线封装
│   ├── textkit.py                 正文抽取 → 句子脚本（章节/段落/对白/标题）
│   ├── emotion.py                 规则情感分析 → 每句的朗读计划
│   ├── player.py                  PulseAudio（pacat）流式播放，支持精确暂停/停止
│   ├── dsp.py                     纯 numpy DSP：修边、增益、软限幅、淡入淡出、WSOLA（备用）
│   └── cli.py                     命令行（--batch）
├── site/                          离线依赖：numpy 2.2.6、sherpa_onnx 2.0.4（含 core 与动态库）
├── models/zipvoice/               ZipVoice-distill-int8-zh-en-emilia + Vocos 24kHz 声码器
│   ├── encoder.int8.onnx  decoder.int8.onnx  vocos_24khz.onnx
│   ├── tokens.txt  lexicon.txt  lexicon-en-us.txt  espeak-ng-data/
│   ├── test_wavs/                 随模型附带的真人参考音频
│   └── voices/                    参考音色清单 voices.json（名称 / WAV / 逐字稿）
│       ├── mine_chunwang.wav      用户本人录音《春望》节选（默认旁白，10.2 s）
│       ├── mine_shanhaijing.wav   用户本人录音《山海经》节选（11.4 s）
│       ├── mine_lushan.wav        用户本人录音《庐山谣》节选（9.5 s）
│       └── 前 3 项排在最前（下标 0/1/2），后 3 项指向 test_wavs/ 的男声/女声
├── models/kokoro-int8-multi-lang-v1_1/
│   │                              Kokoro v1.1-zh int8（103 音色，24 kHz，备选引擎）
│   ├── model.int8.onnx  voices.bin  tokens.txt
│   ├── lexicon-zh.txt lexicon-us-en.txt lexicon-gb-en.txt
│   ├── date-zh.fst number-zh.fst phone-zh.fst
│   └── espeak-ng-data/  dict/
├── samples/                      示例书：wuhe.epub（《雾河》3 章 29 句）、wuhe.pdf（2 页 12 句）
├── tests/                        首启自检脚本
├── smoke/                        自检输出
└── README.md
/usr/bin/paperviewer-audiobook    -> /opt/audiobook/app/audiobook/app.py
/usr/share/applications/paperviewer-audiobook.desktop
/usr/share/icons/hicolor/scalable/apps/paperviewer-audiobook.svg
/usr/share/pixmaps/paperviewer-audiobook.svg
~/Desktop/paperviewer-audiobook.desktop        桌面快捷方式
```

`/opt/audiobook` 在系统分区内，**运行时不需要联网**。系统依赖只有 PyQt5、python3、pulseaudio-utils(pacat)。

---

## 3. 为什么换掉 Kokoro，以及“有感情”是怎么做的

上一版用 Kokoro int8，存在三个明显问题：① 音色编号映射错误（sid 0~2 实际是英文女声，
却被当成中文温柔音色；3~57 才是中文女声，58~102 才是中文男声）；② int8 量化 + WSOLA 变调
带来金属感/机械腔；③ 过强的软限幅产生失真。

这一版改为：

1. **引擎**：ZipVoice（流匹配零样本语音克隆 + Vocos 声码器，中英双语），输入「文本 + 参考音频 +
   参考文本」生成语音。音色直接来自**真人录音片段**，不像合成音色那样发飘；语速用模型原生 `speed`
   控制，不经过变调/时间拉伸，不损伤原始音质。Kokoro 保留为备选，且已修正音色分区与默认音色。
2. **切分**（`textkit.py`）
   - EPUB/MOBI/AZW3/CHM：按目录切章，HTML 按块级标签切段，`<h1>~<h6>` 标记为标题；无目录按文件顺序兜底。
   - PDF：PyMuPDF 逐页取文本块，按出现频率（≥45% 页面）去掉页眉/页脚/页码，折行拼回段落；按目录页码分章。
   - 引号配对切句：引号内的 `？ ！ 。` 不断句，只在引号闭合或引号外断句；超过 96 字在逗号处再切。
3. **情感分析**（`emotion.py`，规则引擎，离线可解释）
   - 9 类情绪：平静 / 喜悦 / 温柔 / 悲伤 / 愤怒 / 紧张 / 惊讶 / 激动 / 庄重。
   - 情绪词表（最长优先）、说话动词（怒吼、轻声、哽咽、颤抖着、笑着说、沉声道…）、拟声感叹、
     程度副词、否定词、标点（连续 `！！`、`？`、`……`）、对白标记共同打分；
     整章先统计「章节基调」，无情绪句轻微借用（≤30%）；标题按平静处理并留 0.95 s 停顿。
4. **朗读计划**（每句一组参数，情绪强度 × 句子强度）

   | 情绪 | 语速 | 增益(dB) | 停顿倍率 | 句末加成(s) |
   | --- | --- | --- | --- | --- |
   | 平静 | 1.00 | 0.0 | 1.00 | 0.00 |
   | 喜悦 | 1.07 | +1.3 | 0.82 | −0.02 |
   | 温柔 | 0.93 | −1.4 | 1.22 | +0.10 |
   | 悲伤 | 0.87 | −2.0 | 1.38 | +0.16 |
   | 愤怒 | 1.11 | +2.6 | 0.74 | −0.04 |
   | 紧张 | 1.10 | +0.7 | 0.86 | 0.00 |
   | 惊讶 | 1.04 | +1.8 | 1.10 | +0.14 |
   | 激动 | 1.12 | +2.4 | 0.80 | −0.03 |
   | 庄重 | 0.89 | +0.3 | 1.24 | +0.18 |

   情绪通过**语速、句末停顿、轻柔的响度起伏、以及旁白/对白/温柔音色切换**表达；
   **不再做 WSOLA 变调或强软限幅**，避免破坏真人音色的自然度。句末停顿按情绪、标点、对白、段落末尾（+0.22 s）计算。
5. **合成与播放**（`tts.py` / `synth.py` / `player.py` / `engine.py`）
   - `sherpa_onnx.OfflineTts`（CPU，ONNX Runtime，线程数 = min(4, CPU 核数)）加载模型并生成 24 kHz 单声道波形。
   - 原始波形缓存为 `.npy`；后处理链：去首尾静音 → RMS 归一到 −19 dBFS → 温和增益 → 轻度防削波 → 淡入淡出 → 拼接停顿。
   - 生产者线程预取最多 3 句，消费者用 `pacat` 按实时节拍喂 PCM，暂停/停止在 ~0.15 s 内生效。

### 默认音色与导入自己的参考音色
内置参考音色已包含用户本人的三段录音（见上）。参考片段是从每段自录 m4a 里按停顿位置截取的连续朗读，
逐字稿与录音内容一一对应（如《春望》片段为“国破山河在，城春草木深。感时花溅泪，恨别鸟惊心。烽火连三月，家书抵万金。”），
已用语音识别回译核对过逐字一致；换用其它片段时，逐字稿必须与实际读出的内容完全一致。
分支里 `voices/zipvoice/voices.json` 的前 3 项指向上述 `mine_*.wav`（默认下标 0/1/2），后 3 项指向
`test_wavs/` 的男声/女声；`_load_voice_list` 只收录 WAV 实际存在的条目，所以没有放入个人录音时会自动回退到后 3 项。

也可以继续点「导入自己的参考音色」，选一段 5~15 秒、安静无背景音、发音清晰的人声 WAV（16-bit PCM），
再逐字输入这段音频里说的话，起个名字即可。之后可把它设为旁白/对白/温柔音色，朗读时会克隆这个声音。
导入的音色保存在 `~/.local/share/audiobook/voices/`，会排在 6 个内置音色之后。

---

## 4. 性能与缓存

- 虚拟机为 4 vCPU；ZipVoice 为 4 步流匹配蒸馏 + int8 量化，实测 RTF 见安装后的自检日志
  `/opt/audiobook/smoke/last_result.json`。缓存命中后每句 < 20 ms。
- 缓存目录 `~/.cache/audiobook/tts/<2位哈希>/<sha1>.npy`，按「缓存版本 + 引擎 + 模型 + 音色签名（音色名 + 参考 WAV 大小/修改时间）+ 语速 + 文本」隔离，
  换参考音频或调换音色顺序都不会串音；启动时自动清理到 ≤ 400 MB。删除 `~/.cache/audiobook/` 可清空缓存。
  当前缓存版本 `k3`（默认音色换成用户录音后已升版并清空旧 `k2` 缓存）。

---

## 5. 命令行（`--batch`）

```sh
paperviewer-audiobook --batch --engine zipvoice info                     # 模型/音色/后端状态
paperviewer-audiobook --batch script 书.epub --limit 40                  # 查看切句与情绪标注
paperviewer-audiobook --batch speak "他猛地推开门，怒吼道：“不行！”" --out /tmp/a.wav
paperviewer-audiobook --batch export 书.epub ~/Music/有声书 --limit 20   # 前 20 句试听
paperviewer-audiobook --batch export 书.epub ~/Music/有声书 --whole      # 整本合成一个文件
paperviewer-audiobook --batch --engine kokoro bench --sids 3,20,60,80    # 测 Kokoro 中文音色速度
```

通用选项：`--engine zipvoice|kokoro|auto`（默认 zipvoice）、`--speed 1.0`、`--strength 1.0`、
`--no-emotion`、`--no-char-voices`、`--narrator N --dialogue N --gentle N`（音色编号）、
`--threads N`、`--cache 目录`。

---

## 6. 自定义

- **换音色**：面板三个下拉框，或命令行 `--narrator/--dialogue/--gentle`；ZipVoice 可直接导入参考音色。
- **调情绪**：`app/audiobook/emotion.py` 的 `_LEX`（情绪词表）、`_SPEECH_VERB`（说话方式）、`_INTERJ`（感叹词）、
  `STYLE`（上表韵律参数）。
- **换模型**：ZipVoice 目录 `/opt/audiobook/models/zipvoice`，Kokoro 目录 `/opt/audiobook/models/kokoro-int8-multi-lang-v1_1`；
  可用 `PV_AUDIOBOOK_MODEL` 覆盖。
- **设计取舍**：不做 WSOLA 变调、不做强软限幅，是为了保留参考音色的自然音质；情绪主要靠语速 + 停顿 + 音色切换 + 轻微响度变化表达。

---

## 7. 已知限制

- 扫描版（纯图片）PDF 没有文本层，无法朗读；会提示「没有可朗读的文本」。
- PDF 标题识别依赖目录标题；无目录的 PDF 全归「正文」一章。
- 无 `ffmpeg` 时只导出 WAV（16-bit / 24 kHz / 单声道，约 2.9 MB/分钟）。
- ZipVoice 参考音频要求逐字稿与实际语音一致；不一致会明显降低音色相似度。
- 情绪是规则引擎而非端到端情感 TTS 模型。
- 设置（语速、情感强度、音色、引擎）不做持久化，每次启动为默认值；阅读位置仍由 PaperViewer 记忆。

---

## 8. 安装与还原

```sh
git clone -b feature/audiobook https://github.com/BensonLau17/PaperViewer.git
cd PaperViewer
sudo sh audiobook/install.sh            # 安装/重装 /opt/audiobook，不动 site/ 与 models/
```

- 安装脚本把 `audiobook/` 目录内容装到 `/opt/audiobook/`（`app/audiobook/`、`tests/`、`data/`、`README.md`、`install.sh`），
  把 `voices/zipvoice/` 拷到 `/opt/audiobook/models/zipvoice/voices/`（`voices.json` + 已有的 `mine_*.wav`），
  再布置 `/usr/bin/paperviewer-audiobook`、菜单项、图标与 `/home/*/Desktop` 桌面快捷方式。
- 需预先就位、**不入库**的运行时：
  - `/opt/audiobook/site/`：numpy 2.2.6、sherpa_onnx 2.0.4（含 `sherpa_onnx_core` 与动态库）；
  - `/opt/audiobook/models/zipvoice/`：ZipVoice-distill-int8-zh-en-emilia（`encoder.int8.onnx`、`decoder.int8.onnx`、
    `vocos_24khz.onnx`、`tokens.txt`、`lexicon*.txt`、`espeak-ng-data/`、`test_wavs/`）；
  - `/opt/audiobook/models/kokoro-int8-multi-lang-v1_1/`：Kokoro v1.1-zh int8（备选引擎，可省略）。
- 本机（DarkBlueLinux 虚拟机）另做过两处与程序无关的虚拟机配置改动，仅供还原参考：
  `numvcpus` 2→4、`cpuid.coresPerSocket` 1→2（离线 TTS 需要多核 CPU）；`bios.bootOrder = "hdd,cdrom"`（硬盘优先）
  与 `ethernet0.connectionType = "nat"`。
- 若需重装：`sudo sh /opt/audiobook/install.sh`（原地重装，不动 site/ 与 models/）。

---

## 9. 修复记录

- 2027-01-03 修复 PaperViewer 打不开部分 EPUB（如《神曲》）的问题：`pv/books.py::_parse_opf` 用
  `root.iter()` 遍历 OPF 时会把 XML 注释 / 处理指令节点也交出来（lxml 里这类节点的 `.tag` 是工厂函数
  而不是字符串），`"}" in el.tag` 直接抛 `TypeError`，打开时报「无法解析该文件」。现改为跳过非元素节点。
  该修复已提交到主干 `main`（`fix: 修复 OPF 含 XML 注释时 EPUB 无法打开`），并新增回归测试
  `tests/test_opf_comment.py`；本分支基于已修复的 `main`，不重复包含这处改动。
