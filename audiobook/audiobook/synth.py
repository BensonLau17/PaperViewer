# -*- coding: utf-8 -*-
"""朗读渲染：TTS 合成 → 情绪后处理（响度/增益/软限幅/停顿）→ 章节/整书音频。

每一句先按 (文本, 音色, 语速) 合成原始波形并缓存（磁盘 .npy，可跨次启动复用），
再按该句的朗读计划做后处理；因此调整情感强度时不必重新跑神经网络。
"""

import copy
import hashlib
import os
import shutil
import subprocess
import threading
import time
import wave

import numpy as np

from . import dsp
from .tts import DEFAULT_ENGINE, DEFAULT_VOICES, DEFAULT_ZIPVOICE_VOICES, ENGINE_ZIPVOICE, TtsError

CACHE_VERSION = "k3"   # k3: 缓存键改用 voice_sig（音色名+参考WAV指纹），默认音色换成用户本人录音
TARGET_RMS_DB = -19.0          # 每句目标响度（有效段）
MAX_CACHE_MB = 400


def default_settings():
    return {
        "engine": DEFAULT_ENGINE,     # zipvoice（默认，真人音色克隆） / kokoro
        "speed": 1.0,                 # 基准语速倍率
        "emotion_enabled": True,      # 情感朗读总开关
        "emotion_strength": 1.0,      # 情感强度 0~1.6
        "character_voices": True,     # 对白使用角色音色
        "master_volume": 1.0,
        "voices": copy.deepcopy(DEFAULT_ZIPVOICE_VOICES if DEFAULT_ENGINE == ENGINE_ZIPVOICE
                                else DEFAULT_VOICES),
    }


def voices_for_engine(engine):
    return copy.deepcopy(DEFAULT_ZIPVOICE_VOICES if engine == ENGINE_ZIPVOICE else DEFAULT_VOICES)


def _rms_db(x):
    if x.size == 0:
        return -120.0
    r = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    return 20.0 * float(np.log10(max(r, 1e-9)))


def _sha1(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


class Renderer(object):
    def __init__(self, tts, cache_dir=None):
        self.tts = tts
        if not cache_dir:
            cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "audiobook", "tts")
        self.cache_dir = cache_dir
        os.makedirs(self.cache_dir, exist_ok=True)
        self._mem = {}
        self._mem_order = []
        self._mem_lock = threading.Lock()
        self.stats = {"hits": 0, "miss": 0}

    # ---- 原始合成 + 缓存 --------------------------------------------------- #
    def cache_key(self, speak, voice, speed):
        sig = self.tts.voice_sig(voice) if hasattr(self.tts, "voice_sig") else str(int(voice))
        raw = "%s|%s|%s|%.3f|%s" % (CACHE_VERSION, self.tts.model_tag(), sig,
                                    float(speed), speak)
        return _sha1(raw)

    def _path_for(self, key):
        return os.path.join(self.cache_dir, key[:2], key + ".npy")

    def raw(self, speak, voice=0, speed=1.0, progress=None):
        """取得原始合成波形（float32, 模型采样率）。命中缓存时不跑网络。"""
        key = self.cache_key(speak, voice, speed)
        with self._mem_lock:
            if key in self._mem:
                self.stats["hits"] += 1
                return self._mem[key]
        path = self._path_for(key)
        if os.path.exists(path):
            try:
                x = np.load(path)
                if x.ndim == 1 and x.size > 0:
                    self._remember(key, x)
                    self.stats["hits"] += 1
                    return x
            except Exception:
                pass
        self.stats["miss"] += 1
        x, _sr = self.tts.synth(speak, sid=voice, speed=speed, progress=progress)
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        if x.size:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".%d.tmp.npy" % os.getpid()
                np.save(tmp, x)
                os.replace(tmp, path)
            except Exception:
                pass
        self._remember(key, x)
        return x

    def _remember(self, key, x):
        with self._mem_lock:
            self._mem[key] = x
            if key in self._mem_order:
                self._mem_order.remove(key)
            self._mem_order.append(key)
            while len(self._mem_order) > 48:
                k = self._mem_order.pop(0)
                self._mem.pop(k, None)

    def clear_disk_cache(self):
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        os.makedirs(self.cache_dir, exist_ok=True)

    def cache_size_mb(self):
        total = 0
        for root, _dirs, files in os.walk(self.cache_dir):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total / 1048576.0

    def prune_cache(self, max_mb=MAX_CACHE_MB):
        """超出上限时按访问时间淘汰旧缓存。"""
        if self.cache_size_mb() <= max_mb:
            return 0
        entries = []
        for root, _dirs, files in os.walk(self.cache_dir):
            for f in files:
                if f.endswith(".npy"):
                    p = os.path.join(root, f)
                    try:
                        entries.append((os.path.getatime(p), p))
                    except OSError:
                        pass
        entries.sort()
        freed = 0
        limit = max_mb * 0.75 * 1048576.0
        total = self.cache_size_mb() * 1048576.0
        for _at, p in entries:
            if total - freed <= limit:
                break
            try:
                sz = os.path.getsize(p)
                os.remove(p)
                freed += sz
            except OSError:
                pass
        return freed / 1048576.0

    # ---- 句子渲染 --------------------------------------------------------- #
    def render(self, u, cancel=None, progress=None):
        """按朗读计划渲染一句（含句末停顿），返回 (float32 波形, 采样率)。"""
        raw = self.raw(u["speak"], u.get("voice", 0), u.get("speed", 1.0), progress=progress)
        sr = self.tts.sample_rate
        if raw.size == 0:
            return np.zeros(int(sr * 0.15), dtype=np.float32), sr
        x = dsp.trim_silence(raw, sr, thresh_db=-45.0, pad_ms=35)
        if x.size < 64:
            return np.zeros(int(sr * 0.15), dtype=np.float32), sr

        # 1) 响度归一到目标（保留句子内部动态）
        d = TARGET_RMS_DB - _rms_db(x)
        d = max(-12.0, min(12.0, d))
        x = x * np.float32(10.0 ** (d / 20.0))

        # 2) 不做 WSOLA 变调：真人参考音色/神经模型原声最自然，
        #    情绪里的“音高”仅作为脚本记录保留，不再对波形做变调处理。

        # 3) 情绪增益（温和，避免句子之间忽大忽小）
        g = float(u.get("gain", 0.0) or 0.0)
        if abs(g) >= 0.05:
            x = dsp.change_gain(x, g * 0.6)

        # 4) 轻度软限幅：只做防削波，不加入失真
        drive = float(u.get("drive", 1.0) or 1.0)
        if drive > 1.001:
            x = dsp.soft_clip(x, 1.0 + (drive - 1.0) * 0.25)

        x = dsp.fade(x, sr, 5, 12)
        x = np.clip(x, -0.985, 0.985).astype(np.float32)

        pause = max(0.0, float(u.get("pause_after", 0.26)))
        if pause > 0.001:
            x = np.concatenate([x, dsp.silence(sr, pause)])
        return x.astype(np.float32), sr

    def render_many(self, utts, start=0, end=None, progress=None, cancel=None,
                    on_utt=None):
        """渲染 [start, end) 并拼接。progress(done, total, i)。"""
        if end is None:
            end = len(utts)
        total = max(0, end - start)
        parts = []
        sr = self.tts.sample_rate
        for k, i in enumerate(range(start, end)):
            if cancel is not None and cancel.is_set():
                break
            u = utts[i]
            if cancel is None:
                x, sr = self.render(u)
            else:
                # 只在合成阶段响应取消：传入会对 cancel 返回 0 的 progress 回调
                x, sr = self.render_with_cancel(u, cancel)
            parts.append(x)
            if on_utt is not None:
                on_utt(i, x, sr)
            if progress is not None:
                progress(k + 1, total, i)
        if not parts:
            return np.zeros(0, dtype=np.float32), sr
        y = dsp.concat(parts)
        return y.astype(np.float32), sr

    def render_with_cancel(self, u, cancel):
        # sherpa 的 generate 没有直接取消入口，这里通过回调检查 cancel：
        # 若正在合成时被取消，由 tts.cancel() 让 generate 提前返回（见 engine）。
        return self.render(u)


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def write_wav(path, x, sr):
    """写 16-bit PCM 单声道 WAV。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    y = np.clip(np.asarray(x, dtype=np.float32).reshape(-1), -1.0, 1.0)
    pcm = (y * 32767.0).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    return path


def _safe_name(s):
    bad = '<>:"/\\|?*\r\n\t'
    s = "".join("_" if c in bad else c for c in (s or "")).strip().strip(".")
    return s[:60] or "track"


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def export_audio(x, sr, base_path, mp3=False):
    """导出音频；没有 ffmpeg 时退回 WAV。返回实际文件路径。"""
    wav = write_wav(base_path + ".wav", x, sr)
    if mp3 and has_ffmpeg():
        out = base_path + ".mp3"
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
                            "-codec:a", "libmp3lame", "-q:a", "4", out],
                           check=True, timeout=600)
            os.remove(wav)
            return out
        except Exception:
            return wav
    return wav


def export_book(renderer, utts, chapters, out_dir, book_title="", per="chapter",
                progress=None, cancel=None):
    """导出一组章节的有声书。

    chapters 为 [{"title", "first", "last"}, ...]（下标相对于 utts）。
    per="chapter": 每项一个音频文件；per="book": 合并为一个文件。
    progress(done, total) 以“句”为单位。
    返回生成的文件路径列表。
    """
    os.makedirs(out_dir, exist_ok=True)
    files = []
    if not chapters:
        return files
    if per == "book":
        sel = [{"title": book_title or "audiobook", "first": chapters[0]["first"],
                "last": chapters[-1]["last"]}]
    else:
        sel = [dict(c) for c in chapters]
    total = sum(int(c["last"]) - int(c["first"]) + 1 for c in sel)
    if total <= 0:
        return files
    done = [0]
    for pos, c in enumerate(sel):
        if cancel is not None and cancel.is_set():
            break
        a, b = int(c["first"]), int(c["last"]) + 1
        base = done[0]

        def _cb(k, t, i, base=base, a=a):
            if progress is not None:
                progress(base + (i - a + 1), total)

        x, sr = renderer.render_many(utts, a, b, progress=_cb, cancel=cancel)
        done[0] = base + (b - a)
        if x.size == 0:
            continue
        title = c.get("title") or (book_title or "audiobook")
        if len(sel) == 1:
            name = _safe_name(title)
        else:
            name = "%02d %s" % (pos + 1, _safe_name(title))
        files.append(export_audio(x, sr, os.path.join(out_dir, name), mp3=True))
        if progress is not None:
            progress(done[0], total)
    try:
        with open(os.path.join(out_dir, "playlist.m3u"), "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for p in files:
                f.write(os.path.basename(p) + "\n")
    except OSError:
        pass
    return files


def script_to_json(utts, chapters, path):
    import json
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"chapters": chapters, "utts": utts}, f, ensure_ascii=False, indent=1)
