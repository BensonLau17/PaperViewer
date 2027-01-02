# -*- coding: utf-8 -*-
"""PaperViewer 有声书：离线神经网络 TTS + 情感朗读。

模块分工：
    textkit  书籍正文 → 句子脚本（章节、段落、对白标记）
    emotion  规则情感分析 → 每句的朗读计划（音色/语速/音高/增益/停顿）
    tts      sherpa-onnx + Kokoro 多语言离线模型封装
    synth    朗读渲染与缓存、整书导出
    player   PulseAudio（pacat）流式播放
    engine   预取合成 + 逐句播放的线程编排
    panel    PaperViewer 界面面板（PyQt5）
    app      带“有声书”面板的 PaperViewer 主窗口与入口
"""

__version__ = "1.0.0"
__all__ = ["dsp", "textkit", "emotion", "tts", "synth", "player", "engine"]


def start_index_for(utts, position, is_pdf):
    """把 PaperViewer 的当前位置（PDF 页码 / HTML 章节下标）映射到句子下标。"""
    if not utts:
        return 0
    pos = int(position or 0)
    if is_pdf:
        for k, u in enumerate(utts):
            if int(u.get("page", 0)) >= pos:
                return k
        return max(0, len(utts) - 1)
    for k, u in enumerate(utts):
        if int(u.get("ch", 0)) >= pos:
            return k
    return max(0, len(utts) - 1)


def utt_at_position(utts, position, is_pdf):
    """当前位置对应的第一句（找不到返回 -1）。"""
    if not utts:
        return -1
    pos = int(position or 0)
    for k, u in enumerate(utts):
        if is_pdf and int(u.get("page", 0)) == pos:
            return k
        if (not is_pdf) and int(u.get("ch", 0)) == pos:
            return k
    return -1
