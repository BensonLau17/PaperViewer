# -*- coding: utf-8 -*-
"""有声书面板：嵌入 PaperViewer 主窗口的可停靠控件。

功能：
  * 开始 / 暂停 / 停止 / 上一句 / 下一句
  * 语速、情感强度、情感朗读开关、旁白/对白/温柔音色、对白角色音色、跟随翻页
  * 当前句字幕、情绪标签、合成进度
  * 导出本章 / 导出整本有声书（WAV，检测到 ffmpeg 时自动转 MP3）
"""

import os
import threading
import traceback

from PyQt5.QtCore import Qt, QObject, pyqtSignal, QTimer
from PyQt5.QtGui import QFont, QPalette
from PyQt5.QtWidgets import (
    QWidget, QLabel, QPushButton, QSlider, QComboBox, QCheckBox, QVBoxLayout,
    QHBoxLayout, QGridLayout, QGroupBox, QProgressBar, QFileDialog, QMessageBox,
    QProgressDialog, QApplication, QFrame, QSizePolicy, QInputDialog
)

from . import textkit, start_index_for
from .synth import Renderer, default_settings, voices_for_engine
from .tts import (
    ENGINE_ZIPVOICE, ENGINE_KOKORO, DEFAULT_ENGINE, KokoroTTS, TtsError,
    create_tts, available_engines, kokoro_voice_label, add_custom_voice,
    find_zipvoice_dir, find_kokoro_dir,
)
from .engine import AudioEngine

EMO_LABEL = {
    "calm": "平静", "joy": "喜悦", "gentle": "温柔", "sad": "悲伤", "angry": "愤怒",
    "tense": "紧张", "surprise": "惊讶", "excited": "激动", "solemn": "庄重",
}
EMO_ICON = {
    "calm": "○", "joy": "☺", "gentle": "♡", "sad": "☂", "angry": "✹",
    "tense": "▲", "surprise": "？", "excited": "★", "solemn": "◆",
}

ENGINE_LABELS = {
    ENGINE_ZIPVOICE: "ZipVoice · 真人音色克隆（推荐）",
    ENGINE_KOKORO: "Kokoro · 103 音色（备选）",
}


def voice_label(sid, tts=None):
    if tts is not None:
        names = tts.voice_names()
        if 0 <= int(sid) < len(names):
            return names[int(sid)]
    return kokoro_voice_label(sid)


def voice_short(sid, tts=None):
    return voice_label(sid, tts).split(" · ", 1)[-1]


def emo_text(u):
    e = u.get("emo", "calm")
    try:
        pct = int(round(100.0 * float(u.get("inten", 0.0) or 0.0)))
    except Exception:
        pct = 0
    if e == "calm" or pct <= 0:
        return "○ 平静"
    return "%s %s %d%%" % (EMO_ICON.get(e, "○"), EMO_LABEL.get(e, e), pct)


class _Bridge(QObject):
    engineEvent = pyqtSignal(str, object)
    scriptReady = pyqtSignal(int, object, object, str)
    modelReady = pyqtSignal(str)
    modelError = pyqtSignal(str)
    exportProgress = pyqtSignal(int, int)
    exportDone = pyqtSignal(object, bool)
    exportError = pyqtSignal(str)
    replanDone = pyqtSignal()


class AudioBookPanel(QWidget):
    def __init__(self, mainwin, parent=None):
        QWidget.__init__(self, parent or mainwin)
        self.mainwin = mainwin
        self.settings = default_settings()
        self.tts = None
        self.renderer = None
        self.engine = None
        self.utts = []
        self.chapters = []
        self._script_view = None
        self._book_gen = 0
        self._loading_script = False
        self._pending_play = False
        self._pending_export = None
        self._cur = -1
        self._exporting = False
        self._export_cancel = None
        self._export_dlg = None
        self._replan_timer = None
        self._settings_dirty = False
        self._last_engine_notice = ""

        self.bridge = _Bridge(self)
        self.bridge.engineEvent.connect(self._on_engine_event)
        self.bridge.scriptReady.connect(self._on_script_ready)
        self.bridge.modelReady.connect(self._on_model_ready)
        self.bridge.modelError.connect(self._on_model_error)
        self.bridge.exportProgress.connect(self._on_export_progress)
        self.bridge.exportDone.connect(self._on_export_done)
        self.bridge.exportError.connect(self._on_export_error)
        self.bridge.replanDone.connect(self._on_replan_done)

        self.setMinimumWidth(310)
        self._build_ui()
        self._init_engine()
        self._update_buttons()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        pal = self.palette()
        base = pal.color(QPalette.Base).name()
        text = pal.color(QPalette.Text).name()
        mid = pal.color(QPalette.Mid).name()
        gray = pal.color(QPalette.Disabled, QPalette.Text).name()

        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(8)

        self.lbl_book = QLabel("未打开书籍")
        f = self.lbl_book.font()
        f.setBold(True)
        self.lbl_book.setFont(f)
        self.lbl_book.setWordWrap(True)

        self.lbl_now = QLabel("打开一本书后，点击“开始朗读”。\n"
                              "离线神经网络 TTS 会根据文字里的情绪词、标点与对白自动调整语气。")
        self.lbl_now.setWordWrap(True)
        self.lbl_now.setMinimumHeight(86)
        self.lbl_now.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lbl_now.setStyleSheet(
            "QLabel { background: %s; color: %s; border: 1px solid %s; "
            "border-radius: 8px; padding: 10px; }" % (base, text, mid))
        f2 = self.lbl_now.font()
        f2.setPointSize(f2.pointSize() + 1)
        self.lbl_now.setFont(f2)

        self.lbl_meta = QLabel(" ")
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet("color: %s;" % gray)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setFormat("已合成 %v / %m 句")
        self.bar.setFixedHeight(16)

        v.addWidget(self.lbl_book)
        v.addWidget(self.lbl_now)
        v.addWidget(self.lbl_meta)
        v.addWidget(self.bar)

        # 播放控制
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_play = QPushButton("开始朗读")
        self.btn_play.setMinimumHeight(32)
        self.btn_play.clicked.connect(self.on_play_clicked)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.clicked.connect(self.on_stop_clicked)
        self.btn_prev = QPushButton("上一句")
        self.btn_prev.clicked.connect(self.on_prev_clicked)
        self.btn_next = QPushButton("下一句")
        self.btn_next.clicked.connect(self.on_next_clicked)
        row.addWidget(self.btn_play, 2)
        row.addWidget(self.btn_stop, 1)
        row.addWidget(self.btn_prev, 1)
        row.addWidget(self.btn_next, 1)
        v.addLayout(row)

        # 朗读设置
        g = QGroupBox("朗读设置")
        gl = QGridLayout(g)
        gl.setContentsMargins(8, 8, 8, 8)
        gl.setHorizontalSpacing(6)
        gl.setVerticalSpacing(6)

        gl.addWidget(QLabel("语音引擎"), 0, 0)
        self.cmb_engine = QComboBox()
        for e in available_engines():
            self.cmb_engine.addItem(ENGINE_LABELS.get(e, e), e)
        self.cmb_engine.setToolTip("ZipVoice：零样本真人音色克隆；Kokoro：103 个合成音色")
        gl.addWidget(self.cmb_engine, 0, 1, 1, 3)

        gl.addWidget(QLabel("语速"), 1, 0)
        self.sld_speed = QSlider(Qt.Horizontal)
        self.sld_speed.setRange(70, 140)
        self.sld_speed.setSingleStep(5)
        self.sld_speed.setPageStep(10)
        self.sld_speed.setValue(int(round(self.settings["speed"] * 100)))
        self.sld_speed.setToolTip("基准语速（0.70× ~ 1.40×）")
        self.lbl_speed = QLabel("1.00×")
        self.lbl_speed.setMinimumWidth(44)
        self.lbl_speed.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gl.addWidget(self.sld_speed, 1, 1, 1, 2)
        gl.addWidget(self.lbl_speed, 1, 3)

        gl.addWidget(QLabel("情感强度"), 2, 0)
        self.sld_emo = QSlider(Qt.Horizontal)
        self.sld_emo.setRange(0, 160)
        self.sld_emo.setSingleStep(10)
        self.sld_emo.setPageStep(20)
        self.sld_emo.setValue(int(round(self.settings["emotion_strength"] * 100)))
        self.sld_emo.setToolTip("0 = 完全平铺直叙，1.0 = 标准，1.6 = 夸张")
        self.lbl_emo = QLabel("1.00")
        self.lbl_emo.setMinimumWidth(44)
        self.lbl_emo.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gl.addWidget(self.sld_emo, 2, 1, 1, 2)
        gl.addWidget(self.lbl_emo, 2, 3)

        self.chk_emo = QCheckBox("情感朗读")
        self.chk_emo.setChecked(bool(self.settings["emotion_enabled"]))
        self.chk_emo.setToolTip("根据情绪词、标点与对白自动调整语气；关闭后使用平静的默认语气")
        self.chk_char = QCheckBox("对白用角色音色")
        self.chk_char.setChecked(bool(self.settings["character_voices"]))
        self.chk_char.setToolTip("引号里的人物对白改用“对白音色”，旁白保持“旁白音色”")
        gl.addWidget(self.chk_emo, 3, 0, 1, 2)
        gl.addWidget(self.chk_char, 3, 2, 1, 2)

        gl.addWidget(QLabel("旁白"), 4, 0)
        self.cmb_narr = QComboBox()
        self.cmb_narr.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_narr.setMinimumContentsLength(10)
        gl.addWidget(self.cmb_narr, 4, 1, 1, 3)
        gl.addWidget(QLabel("对白"), 5, 0)
        self.cmb_dlg = QComboBox()
        self.cmb_dlg.setMinimumContentsLength(10)
        gl.addWidget(self.cmb_dlg, 5, 1, 1, 3)
        gl.addWidget(QLabel("温柔"), 6, 0)
        self.cmb_gnt = QComboBox()
        self.cmb_gnt.setMinimumContentsLength(10)
        self.cmb_gnt.setToolTip("用于“温柔/轻声/微笑”等轻柔语气的句子")
        gl.addWidget(self.cmb_gnt, 6, 1, 1, 3)

        self.btn_import_voice = QPushButton("导入自己的参考音色（WAV + 逐字稿）")
        self.btn_import_voice.setToolTip("用 5~15 秒清晰人声 WAV 与对应文字，克隆你喜欢的音色")
        self.btn_import_voice.clicked.connect(self._on_import_voice)
        gl.addWidget(self.btn_import_voice, 7, 0, 1, 4)

        self.chk_follow = QCheckBox("跟随朗读自动翻页 / 切换章节")
        self.chk_follow.setChecked(True)
        gl.addWidget(self.chk_follow, 8, 0, 1, 4)
        v.addWidget(g)

        self.cmb_engine.currentIndexChanged.connect(self._on_engine_selected)
        self.sld_speed.valueChanged.connect(self._on_option_changed)
        self.sld_emo.valueChanged.connect(self._on_option_changed)
        self.chk_emo.toggled.connect(self._on_option_changed)
        self.chk_char.toggled.connect(self._on_option_changed)
        self.cmb_narr.currentIndexChanged.connect(self._on_option_changed)
        self.cmb_dlg.currentIndexChanged.connect(self._on_option_changed)
        self.cmb_gnt.currentIndexChanged.connect(self._on_option_changed)

        # 导出
        ge = QGroupBox("导出有声书")
        gh = QHBoxLayout(ge)
        gh.setContentsMargins(8, 8, 8, 8)
        self.btn_export_ch = QPushButton("导出本章")
        self.btn_export_ch.setToolTip("把当前章节合成为一个音频文件")
        self.btn_export_ch.clicked.connect(lambda: self._start_export("chapter"))
        self.btn_export_all = QPushButton("导出整本")
        self.btn_export_all.setToolTip("把整本书按章节分别合成为音频文件")
        self.btn_export_all.clicked.connect(lambda: self._start_export("book"))
        gh.addWidget(self.btn_export_ch)
        gh.addWidget(self.btn_export_all)
        v.addWidget(ge)

        self.lbl_status = QLabel("正在检查离线语音模型…")
        self.lbl_status.setWordWrap(True)
        f3 = self.lbl_status.font()
        f3.setPointSize(max(7, f3.pointSize() - 1))
        self.lbl_status.setFont(f3)
        v.addWidget(self.lbl_status)
        v.addStretch(1)

        self._replan_timer = QTimer(self)
        self._replan_timer.setSingleShot(True)
        self._replan_timer.setInterval(550)
        self._replan_timer.timeout.connect(self._apply_live_settings)

    # -------------------------------------------------------------- 引擎初始化
    def _init_engine(self):
        engs = available_engines()
        if not engs:
            self.lbl_status.setText("⚠ 未找到离线语音模型。\n请把 ZipVoice 或 Kokoro 模型放到 /opt/audiobook/models/ 下。")
            return
        engine = self.settings.get("engine", DEFAULT_ENGINE)
        if engine not in engs:
            engine = engs[0]
        self.settings["engine"] = engine
        self.settings["voices"] = voices_for_engine(engine)
        idx = self.cmb_engine.findData(engine)
        if idx >= 0:
            self.cmb_engine.blockSignals(True)
            self.cmb_engine.setCurrentIndex(idx)
            self.cmb_engine.blockSignals(False)
        try:
            self.tts = create_tts(engine)
            self.renderer = Renderer(self.tts)
            self.engine = AudioEngine(self.renderer, prefetch=3,
                                      on_event=self._engine_event)
        except Exception as e:
            self.lbl_status.setText("⚠ 初始化语音引擎失败：%s" % e)
            self.tts = None
            self.engine = None
            return
        self.lbl_status.setText("正在加载离线语音模型（CPU 推理，约需数秒）…")
        threading.Thread(target=self._preload_worker, daemon=True).start()

    def _on_engine_selected(self, _idx):
        eng = self.cmb_engine.currentData()
        if not eng or eng == self.settings.get("engine") or self.tts is None:
            return
        if self.engine is not None:
            self.engine.stop()
        self._script_view = None
        self.utts = []
        self.chapters = []
        self._pending_play = False
        self._pending_export = None
        self.settings["engine"] = eng
        self.settings["voices"] = voices_for_engine(eng)
        try:
            self.tts = create_tts(eng)
            self.renderer = Renderer(self.tts)
            self.engine = AudioEngine(self.renderer, prefetch=3,
                                      on_event=self._engine_event)
            self.lbl_status.setText("正在加载 %s 离线模型…" % eng)
            threading.Thread(target=self._preload_worker, daemon=True).start()
        except Exception as e:
            self.lbl_status.setText("⚠ 切换引擎失败：%s" % e)
            QMessageBox.warning(self, "有声书", "切换语音引擎失败：\n%s" % e)

    def _on_import_voice(self):
        if self.tts is None or getattr(self.tts, "engine", None) != ENGINE_ZIPVOICE:
            return
        wav, _ = QFileDialog.getOpenFileName(
            self, "选择参考音频（建议 5~15 秒清晰人声 WAV）",
            os.path.expanduser("~"), "WAV 音频 (*.wav)")
        if not wav:
            return
        text, ok = QInputDialog.getMultiLineText(
            self, "参考音频逐字稿",
            "请输入这段参考音频里说的原话（要逐字一致，否则音色会变差）：", "")
        if not ok or not text.strip():
            return
        name, ok = QInputDialog.getText(self, "音色名称", "给这个音色起个名字：",
                                        text=os.path.splitext(os.path.basename(wav))[0][:30])
        if not ok or not name.strip():
            return
        try:
            add_custom_voice(name.strip(), wav, text.strip())
            self.tts.refresh_voices()
            self._fill_voices()
            self.lbl_status.setText("已导入参考音色「%s」，可在旁白/对白/温柔里选用。" % name.strip())
        except Exception as e:
            QMessageBox.warning(self, "导入参考音色", "导入失败：\n%s" % e)

    def _preload_worker(self):
        try:
            self.tts.load()
            # 模型加载后顺手清理超出上限的旧缓存（不阻塞界面）
            try:
                self.renderer.prune_cache()
            except Exception:
                pass
            self.bridge.modelReady.emit("")
        except Exception as e:
            self.bridge.modelError.emit(str(e))

    def _on_model_ready(self, _msg):
        n = self.tts.num_speakers
        sr = self.tts.sample_rate
        label = ENGINE_LABELS.get(self.tts.engine, self.tts.engine)
        if self.tts.engine == ENGINE_ZIPVOICE:
            self.lbl_status.setText("模型就绪：%s · %d 个参考音色 · %d Hz · %d 线程"
                                    % (label, n, sr, self.tts.num_threads))
        else:
            self.lbl_status.setText("模型就绪：%s · %d 个音色 · %d Hz · %d 线程"
                                    % (label, n, sr, self.tts.num_threads))
        self._fill_voices()
        self._update_buttons()
        if self._pending_play:
            self._begin_play()
        elif self._pending_export:
            per = self._pending_export
            self._pending_export = None
            QTimer.singleShot(0, lambda: self._start_export(per))

    def _on_model_error(self, msg):
        self._pending_play = False
        self.lbl_status.setText("⚠ 模型加载失败：%s" % msg)
        QMessageBox.warning(self, "有声书", "离线语音模型加载失败：\n%s" % msg)

    def _fill_voices(self):
        n = max(1, self.tts.num_speakers)
        for combo, key in ((self.cmb_narr, "narrator"), (self.cmb_dlg, "dialogue"),
                           (self.cmb_gnt, "gentle")):
            combo.blockSignals(True)
            combo.clear()
            for sid in range(n):
                combo.addItem(voice_label(sid, self.tts), sid)
            sel = int(self.settings["voices"].get(key, 0)) % n
            combo.setCurrentIndex(sel)
            combo.blockSignals(False)

    # -------------------------------------------------------------- 设置
    def _on_option_changed(self, *_a):
        s = self.settings
        s["speed"] = round(self.sld_speed.value() / 100.0, 2)
        s["emotion_strength"] = round(self.sld_emo.value() / 100.0, 2)
        s["emotion_enabled"] = bool(self.chk_emo.isChecked())
        s["character_voices"] = bool(self.chk_char.isChecked())
        for combo, key in ((self.cmb_narr, "narrator"), (self.cmb_dlg, "dialogue"),
                           (self.cmb_gnt, "gentle")):
            if combo.count() > 0:
                s["voices"][key] = int(combo.currentData())
        self.lbl_speed.setText("%.2f×" % s["speed"])
        self.lbl_emo.setText("%.2f" % s["emotion_strength"])
        self._settings_dirty = True
        if self.utts and self.engine is not None and self.engine.state in ("playing", "paused"):
            self._replan_timer.start()
        elif self.utts:
            # 未在播放：只更新计划，等下次开始朗读生效
            try:
                textkit.plan(self.utts, self.chapters, self.settings)
            except Exception:
                pass

    def _apply_live_settings(self):
        """播放中调整了设置：重新规划并在当前句重新开始。"""
        if not self._settings_dirty or not self.utts or self.engine is None:
            return
        st = self.engine.state
        if st not in ("playing", "paused"):
            return
        idx = self.engine.current if self.engine.current >= 0 else self.engine.start_index
        was_paused = (st == "paused")
        gen = self._book_gen

        def worker():
            try:
                textkit.plan(self.utts, self.chapters, self.settings)
            except Exception:
                pass
            self.bridge.replanDone.emit()

        self._live_restart = (gen, idx, was_paused)
        threading.Thread(target=worker, daemon=True).start()

    def _on_replan_done(self):
        info = getattr(self, "_live_restart", None)
        if not info:
            return
        self._live_restart = None
        gen, idx, was_paused = info
        if gen != self._book_gen or self.engine is None:
            return
        if self.engine.state not in ("playing", "paused"):
            return
        self._settings_dirty = False
        self.engine.play_from(idx)
        if was_paused:
            self.engine.pause()

    # -------------------------------------------------------------- 书籍与脚本
    def current_view(self):
        try:
            v = self.mainwin.current_view()
        except Exception:
            return None
        if v is None or getattr(v, "book", None) is None:
            return None
        return v

    def on_tab_changed(self):
        v = self.current_view()
        if v is self._script_view:
            self._refresh_book_label()
            return
        # 换了书：停止朗读并作废旧脚本
        if self.engine is not None and self.engine.state != "idle":
            self.engine.stop()
        self._book_gen += 1
        self._loading_script = False
        self._pending_play = False
        self._pending_export = None
        self._script_view = None
        self.utts = []
        self.chapters = []
        self._cur = -1
        if self.engine is not None:
            self.engine.set_script([], [])
        self.lbl_now.setText("打开一本书后，点击“开始朗读”。\n"
                             "离线神经网络 TTS 会根据文字里的情绪词、标点与对白自动调整语气。")
        self.lbl_meta.setText(" ")
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self._refresh_book_label()
        self._update_buttons()

    def _refresh_book_label(self):
        v = self.current_view()
        if v is None:
            self.lbl_book.setText("未打开书籍")
            return
        title = v.title() or os.path.basename(v.path)
        extra = ""
        try:
            if v.is_pdf():
                extra = " · PDF 第 %d 页" % (v._pdf_index + 1)
            else:
                ch = v._chapter
                name = v.book.toc[ch][0] if (v.book.toc and 0 <= ch < len(v.book.toc)) else ""
                extra = " · 章节 %d/%d %s" % (ch + 1, max(1, len(v.book.toc)), name[:18])
        except Exception:
            pass
        if self._script_view is v and self.utts:
            self.lbl_book.setText("《%s》%s · 共 %d 句 / %d 章"
                                  % (title, extra, len(self.utts), len(self.chapters)))
        else:
            self.lbl_book.setText("《%s》%s" % (title, extra))

    def _ensure_script(self, autoplay=True):
        """为当前书构建句子脚本（后台线程）。完成后通过 scriptReady 回来。"""
        v = self.current_view()
        if v is None:
            self.lbl_status.setText("请先打开一本书。")
            return False
        if self._loading_script:
            return True
        if self._script_view is v and self.utts:
            return True
        gen = self._book_gen
        self._loading_script = True
        if autoplay:
            self._pending_play = True
        self.lbl_status.setText("正在分析全书文本与情绪（%s）…" % os.path.basename(v.path))
        self._update_buttons()

        def worker():
            try:
                utts, chapters = textkit.build_script(v.book, dict(self.settings))
                self.bridge.scriptReady.emit(gen, utts, chapters, "")
            except Exception as e:
                tb = traceback.format_exc(limit=4)
                self.bridge.scriptReady.emit(gen, None, None, "%s\n%s" % (e, tb))

        threading.Thread(target=worker, daemon=True, name="audiobook-script").start()
        return True

    def _on_script_ready(self, gen, utts, chapters, err):
        if gen != self._book_gen:
            return
        self._loading_script = False
        view = self.current_view()
        if err or not utts:
            self._pending_play = False
            msg = err or "这本书没有可朗读的文本（可能是扫描版图片 PDF）。"
            self.lbl_status.setText("⚠ 文本分析失败：%s" % msg.splitlines()[0])
            self._update_buttons()
            QMessageBox.warning(self, "有声书", "无法为这本书生成朗读脚本：\n%s" % msg)
            return
        self.utts = utts
        self.chapters = chapters
        self._script_view = view
        self._settings_dirty = False
        self.engine.set_script(utts, chapters)
        self.bar.setRange(0, len(utts))
        self.bar.setValue(0)
        self.lbl_status.setText("文本分析完成：共 %d 句，%d 个章节。"
                                % (len(utts), len(chapters)))
        self._refresh_book_label()
        self._update_buttons()
        if self._pending_play:
            self._begin_play()
        elif self._pending_export:
            per = self._pending_export
            self._pending_export = None
            QTimer.singleShot(0, lambda: self._start_export(per))

    # -------------------------------------------------------------- 播放控制
    def on_play_clicked(self):
        if self.engine is None or self.tts is None:
            self.lbl_status.setText("⚠ 语音引擎不可用（未找到离线模型）。")
            return
        st = self.engine.state
        if st == "playing":
            self.engine.pause()
            return
        if st == "paused":
            self.engine.resume()
            return
        v = self.current_view()
        if v is None:
            self.lbl_status.setText("请先打开一本书。")
            return
        # 书已经换过，但 tab 切换回调未触发（例如同一标签重新加载）
        if self._script_view is not v:
            self.utts = []
            self.chapters = []
        self._pending_play = True
        self._pending_export = None
        if not (self._script_view is v and self.utts):
            self._ensure_script()
            return
        if not self.tts.ready:
            self.lbl_status.setText("正在加载离线语音模型，稍候会自动开始朗读…")
            return
        self._begin_play()

    def _begin_play(self):
        v = self.current_view()
        if v is None or not self.utts or self.engine is None:
            self._pending_play = False
            return
        if not self.tts.ready:
            self.lbl_status.setText("正在加载离线语音模型，稍候会自动开始朗读…")
            return
        self._pending_play = False
        self._last_engine_notice = ""
        try:
            textkit.plan(self.utts, self.chapters, self.settings)
        except Exception as e:
            self.lbl_status.setText("⚠ 生成朗读计划失败：%s" % e)
            return
        self._settings_dirty = False
        idx = start_index_for(self.utts, v.position(), v.is_pdf())
        self.bar.setValue(0)
        self._cur = idx
        self.lbl_status.setText("开始朗读：第 %d 句" % (idx + 1))
        self.engine.play_from(idx)

    def on_stop_clicked(self):
        if self.engine is not None:
            self.engine.stop()

    def on_prev_clicked(self):
        if self.engine is not None and self.utts:
            if self.engine.state == "idle":
                v = self.current_view()
                idx = self.engine.current if self.engine.current >= 0 else (
                    start_index_for(self.utts, v.position(), v.is_pdf()) if v else 0)
                self.engine.play_from(max(0, idx - 1))
            else:
                self.engine.prev_sentence()

    def on_next_clicked(self):
        if self.engine is not None and self.utts:
            if self.engine.state == "idle":
                v = self.current_view()
                idx = self.engine.current if self.engine.current >= 0 else (
                    start_index_for(self.utts, v.position(), v.is_pdf()) if v else 0)
                self.engine.play_from(min(len(self.utts) - 1, idx + 1))
            else:
                self.engine.next_sentence()

    def toggle_play(self):
        self.on_play_clicked()

    # -------------------------------------------------------------- 引擎事件
    def _engine_event(self, kind, *args):
        # 工作线程 → UI 线程（队列连接）
        self.bridge.engineEvent.emit(kind, args)

    def _on_engine_event(self, kind, payload):
        if kind == "state":
            self._on_state(payload[0] if payload else "idle")
        elif kind == "utt":
            self._on_utt(payload[0], payload[1])
        elif kind == "progress":
            done = int(payload[0])
            if self.bar.maximum() < done:
                self.bar.setRange(0, max(done, 1))
            self.bar.setValue(done)
        elif kind == "error":
            self._on_play_error(str(payload[0]) if payload else "未知错误")
        elif kind == "buffering":
            flag = bool(payload[0]) if payload else False
            if flag:
                nxt = int(payload[1]) + 2 if len(payload) > 1 and payload[1] is not None else 0
                self.lbl_status.setText("正在合成第 %d 句…（首次朗读逐句合成，之后直接读缓存）" % max(1, nxt))
            elif self.engine is not None and self.engine.state == "playing":
                self.lbl_status.setText(self._last_engine_notice or "正在朗读…")
        elif kind == "done":
            self._last_engine_notice = "朗读完成"
            self.lbl_status.setText("朗读完成：共 %d 句。" % len(self.utts))

    def _on_state(self, st):
        if st == "playing":
            self.btn_play.setText("暂停")
            self.lbl_status.setText(self._last_engine_notice or "正在朗读…")
        elif st == "paused":
            self.btn_play.setText("继续")
            self.lbl_status.setText("已暂停")
        else:
            self.btn_play.setText("开始朗读")
        self._update_buttons()

    def _on_utt(self, i, u):
        self._cur = i
        text = (u.get("text") or "").strip()
        self.lbl_now.setText(text if len(text) <= 220 else text[:220] + "…")
        kind = "对白" if u.get("dlg") else "旁白"
        voice = u.get("voice", 0)
        ch = ""
        if u.get("cht"):
            ch = " · " + str(u.get("cht"))
        self.lbl_meta.setText("第 %d / %d 句 · %s · %s · %s%s"
                              % (i + 1, len(self.utts), kind, emo_text(u),
                                 voice_short(voice, self.tts), ch))
        self._refresh_book_label()
        self._follow_view(u)

    def _follow_view(self, u):
        if not self.chk_follow.isChecked():
            return
        v = self.current_view()
        if v is None or v is not self._script_view:
            return
        try:
            if v.is_pdf():
                pg = int(u.get("page", -1))
                if 0 <= pg < v.book.page_count and pg != v._pdf_index:
                    v._goto_pdf_page(pg)
            else:
                ch = int(u.get("ch", -1))
                if 0 <= ch < len(v.book.toc) and ch != v._chapter:
                    v._load_chapter(ch)
        except Exception:
            pass

    def _on_play_error(self, msg):
        self.lbl_status.setText("⚠ %s" % msg)
        self._update_buttons()
        QMessageBox.warning(self, "有声书", msg)

    # -------------------------------------------------------------- 导出
    def _start_export(self, per):
        if self._exporting:
            return
        v = self.current_view()
        if v is None:
            self.lbl_status.setText("请先打开一本书。")
            return
        if self.tts is None or not self.tts.ready:
            self._pending_export = per
            self.lbl_status.setText("正在加载离线语音模型，就绪后会自动开始导出…")
            return
        if self.engine is not None and self.engine.state != "idle":
            self.engine.stop()
        if not (self._script_view is v and self.utts):
            self._pending_export = per
            self._pending_play = False
            self._ensure_script(autoplay=False)
            if self._loading_script:
                self.lbl_status.setText("正在分析全书文本与情绪，完成后会自动开始导出…")
            return

        if per == "chapter":
            idx = self._cur if self._cur >= 0 else start_index_for(self.utts, v.position(), v.is_pdf())
            ci = self.utts[idx].get("c", 0)
            sel = [self.chapters[ci]] if 0 <= ci < len(self.chapters) else []
            base_name = "%s - %s" % (v.title() or "有声书", sel[0].get("title", "") if sel else "章节")
        else:
            sel = list(self.chapters)
            base_name = v.title() or "有声书"
        if not sel:
            return

        base_dir = os.path.join(os.path.expanduser("~"), "Music")
        if not os.path.isdir(base_dir):
            base_dir = os.path.expanduser("~")
        out_dir = QFileDialog.getExistingDirectory(
            self, "选择导出文件夹（每章一个音频文件）" if per == "book" else "选择导出文件夹",
            base_dir)
        if not out_dir:
            return
        sub = "".join("_" if c in '<>:"/\\|?*\r\n\t' else c for c in base_name).strip()[:60] or "audiobook"
        out_dir = os.path.join(out_dir, sub)
        os.makedirs(out_dir, exist_ok=True)

        cancel = threading.Event()
        self._export_cancel = cancel
        self._exporting = True
        total = sum(c["last"] - c["first"] + 1 for c in sel)
        dlg = QProgressDialog("正在导出有声书…\n首次导出需要逐句合成语音，之后相同句子会直接读取缓存。",
                              "取消", 0, max(1, total), self)
        dlg.setWindowTitle("导出有声书")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        dlg.canceled.connect(cancel.set)
        self._export_dlg = dlg
        self._update_buttons()
        self.lbl_status.setText("正在导出：%s" % out_dir)

        def worker():
            try:
                files = _export_worker(self.renderer, self.utts, sel, out_dir, per, cancel,
                                       lambda d, t: self.bridge.exportProgress.emit(d, t))
                self.bridge.exportDone.emit(files, cancel.is_set())
            except Exception as e:
                self.bridge.exportError.emit("%s" % e)

        threading.Thread(target=worker, daemon=True, name="audiobook-export").start()

    def _on_export_progress(self, done, total):
        if self._export_dlg is not None:
            self._export_dlg.setValue(int(done))
            self._export_dlg.setLabelText("正在导出有声书… %d / %d 句" % (done, total))

    def _finish_export_ui(self):
        self._exporting = False
        self._export_cancel = None
        dlg = self._export_dlg
        self._export_dlg = None
        if dlg is not None:
            try:
                dlg.reset()
                dlg.close()
            except Exception:
                pass
        self._update_buttons()

    def _on_export_done(self, files, cancelled):
        self._finish_export_ui()
        files = list(files or [])
        if not files:
            self.lbl_status.setText("导出已取消，没有生成文件。" if cancelled else "没有生成任何音频文件。")
            return
        self.lbl_status.setText("导出%s：%d 个文件 → %s"
                                % ("已取消（部分完成）" if cancelled else "完成",
                                   len(files), os.path.dirname(files[0])))
        if not cancelled:
            QMessageBox.information(self, "导出完成",
                                    "已生成 %d 个音频文件：\n%s\n\n%s"
                                    % (len(files), os.path.dirname(files[0]),
                                       "\n".join(os.path.basename(f) for f in files[:8])))

    def _on_export_error(self, msg):
        self._finish_export_ui()
        self.lbl_status.setText("⚠ 导出失败：%s" % msg)
        QMessageBox.warning(self, "导出失败", msg)

    # -------------------------------------------------------------- 状态
    def _update_buttons(self):
        st = self.engine.state if self.engine is not None else "idle"
        ready = self.tts is not None
        has_book = self.current_view() is not None
        has_script = bool(self.utts) and self._script_view is self.current_view()
        busy_export = self._exporting
        self.btn_play.setEnabled(ready and has_book and not busy_export)
        self.btn_stop.setEnabled(st in ("playing", "paused"))
        self.btn_prev.setEnabled(ready and has_script and not busy_export)
        self.btn_next.setEnabled(ready and has_script and not busy_export)
        self.btn_export_ch.setEnabled(ready and has_book and not busy_export
                                      and st == "idle" and self.tts.ready)
        self.btn_export_all.setEnabled(ready and has_book and not busy_export
                                       and st == "idle" and self.tts.ready)
        self.sld_speed.setEnabled(ready and not busy_export)
        self.sld_emo.setEnabled(ready and not busy_export)
        is_zip = ready and getattr(self.tts, "engine", None) == ENGINE_ZIPVOICE
        self.btn_import_voice.setEnabled(is_zip and self.tts.ready and not busy_export
                                         and st == "idle")

    def shutdown(self):
        if self._export_cancel is not None:
            self._export_cancel.set()
        if self.engine is not None:
            try:
                self.engine.stop(emit=False)
            except Exception:
                pass


def _export_worker(renderer, utts, sel, out_dir, per, cancel, progress_cb):
    """在后台线程里导出：按 sel 中的章节范围渲染并写文件。"""
    from . import synth

    os.makedirs(out_dir, exist_ok=True)
    files = []
    total = sum(c["last"] - c["first"] + 1 for c in sel)
    done = [0]
    for pos, c in enumerate(sel):
        if cancel.is_set():
            break
        a, b = int(c["first"]), int(c["last"]) + 1
        base = done[0]

        def _cb(k, t, i, base=base, a=a):
            progress_cb(base + (i - a + 1), total)

        x, sr = renderer.render_many(utts, a, b, progress=_cb, cancel=cancel)
        done[0] = base + (b - a)
        if x.size == 0:
            continue
        title = c.get("title") or "章节"
        name = synth._safe_name(title) if len(sel) == 1 else "%02d %s" % (pos + 1, synth._safe_name(title))
        files.append(synth.export_audio(x, sr, os.path.join(out_dir, name), mp3=True))
        progress_cb(done[0], total)
    try:
        with open(os.path.join(out_dir, "playlist.m3u"), "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for p in files:
                f.write(os.path.basename(p) + "\n")
    except OSError:
        pass
    return files
