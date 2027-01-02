# -*- coding: utf-8 -*-
"""离线神经网络 TTS 封装（sherpa-onnx）。

支持两种引擎：
  * ZipVoice（默认）：零样本真人音色克隆，中英双语，语气自然，靠参考音频决定音色；
    自带多段真人参考音色，也可导入自己的 WAV + 逐字稿作为音色。
  * Kokoro：v1.1-zh 103 音色（3~57 中文女声，58~102 中文男声，0~2 英文女声），
    作为备选/兜底。

完全离线本地推理，不联网。
"""

import glob
import json
import os
import shutil
import threading
import wave

import numpy as np

ENGINE_ZIPVOICE = "zipvoice"
ENGINE_KOKORO = "kokoro"
DEFAULT_ENGINE = ENGINE_ZIPVOICE

KOKORO_MODEL_NAME = "kokoro-int8-multi-lang-v1_1"
ZIPVOICE_MODEL_NAME = "zipvoice"

# Kokoro v1.1-zh 说话人分区（见 k2-fsa/sherpa-onnx PR #1942）
KOKORO_EN_F = range(0, 3)
KOKORO_ZH_F = range(3, 58)
KOKORO_ZH_M = range(58, 103)

# Kokoro 默认音色：旁白=中文男声，对白=中文女声，温柔=中文女声
DEFAULT_VOICES = {
    "narrator": 60,      # 中文男声
    "dialogue": 12,      # 中文女声
    "gentle": 20,        # 中文女声
}

# ZipVoice 默认参考音色下标：0 是用户本人录音「我的声音·春望」（见模型目录 voices/voices.json），
# 旁白 / 对白 / 温柔三个槽位默认都用用户自己的声音；其余槽位可在面板里换。
DEFAULT_ZIPVOICE_VOICES = {"narrator": 0, "dialogue": 0, "gentle": 0}


class TtsError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def read_wav_f32(path):
    """读 PCM 16/24/32 WAV → (float32 单声道, 采样率)。"""
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) |
             (b[:, 2].astype(np.int32) << 16))
        v = np.where(v >= 0x800000, v - 0x1000000, v)
        x = v.astype(np.float32) / 8388608.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise TtsError("不支持的 WAV 位宽：%d" % sw)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return np.ascontiguousarray(x, dtype=np.float32), sr


def _candidate_dirs(name):
    here = os.path.dirname(os.path.abspath(__file__))
    app_root = os.path.normpath(os.path.join(here, "..", "..", ".."))   # /opt/audiobook
    roots = [os.environ.get("PV_AUDIOBOOK_MODEL"),
             os.path.join(app_root, "models", name),
             os.path.join("/opt/audiobook/models", name),
             os.path.join(os.path.expanduser("~"), ".local", "share", "audiobook", "models", name)]
    out = []
    for r in roots:
        if r:
            r = os.path.normpath(r)
            if r not in out:
                out.append(r)
    return out


def find_zipvoice_dir(explicit=None):
    for d in ([explicit] if explicit else []) + _candidate_dirs(ZIPVOICE_MODEL_NAME):
        if d and os.path.isfile(os.path.join(d, "decoder.int8.onnx")) and \
                os.path.isfile(os.path.join(d, "vocos_24khz.onnx")):
            return d
    return None


def find_kokoro_dir(explicit=None):
    for d in ([explicit] if explicit else []) + _candidate_dirs(KOKORO_MODEL_NAME):
        if d and os.path.isfile(os.path.join(d, "voices.bin")) and \
                os.path.isfile(os.path.join(d, "tokens.txt")) and \
                any(glob.glob(os.path.join(d, "model*.onnx"))):
            return d
    return None


def available_engines():
    out = []
    if find_zipvoice_dir():
        out.append(ENGINE_ZIPVOICE)
    if find_kokoro_dir():
        out.append(ENGINE_KOKORO)
    return out


# --------------------------------------------------------------------------- #
# 参考音色清单
# --------------------------------------------------------------------------- #
def _load_voice_list(model_dir):
    """读取参考音色清单：voices/voices.json 或 test_wavs/*.wav + *.txt。"""
    voices = []
    vdir = os.path.join(model_dir, "voices")
    cfg = os.path.join(vdir, "voices.json")
    if os.path.isfile(cfg):
        try:
            data = json.load(open(cfg, encoding="utf-8"))
            for item in data:
                wav = item.get("wav") or ""
                if not os.path.isabs(wav):
                    wav = os.path.join(vdir, wav)
                if os.path.isfile(wav) and item.get("text"):
                    voices.append({"name": item.get("name") or os.path.basename(wav),
                                   "wav": wav, "text": item["text"], "builtin": True})
        except Exception:
            pass
    if not voices:
        tw = os.path.join(model_dir, "test_wavs")
        if os.path.isdir(tw):
            for wav in sorted(glob.glob(os.path.join(tw, "*.wav"))):
                txt = os.path.splitext(wav)[0] + ".txt"
                if os.path.isfile(txt):
                    t = open(txt, encoding="utf-8").read().strip()
                    if t:
                        voices.append({"name": os.path.basename(wav), "wav": wav,
                                       "text": t, "builtin": True})
    # 用户导入的参考音色
    udir = os.path.join(os.path.expanduser("~"), ".local", "share", "audiobook", "voices")
    ucfg = os.path.join(udir, "voices.json")
    if os.path.isfile(ucfg):
        try:
            data = json.load(open(ucfg, encoding="utf-8"))
            for item in data:
                wav = item.get("wav") or ""
                if not os.path.isabs(wav):
                    wav = os.path.join(udir, wav)
                if os.path.isfile(wav) and item.get("text"):
                    voices.append({"name": item.get("name") or os.path.basename(wav),
                                   "wav": wav, "text": item["text"], "builtin": False})
        except Exception:
            pass
    return voices


def add_custom_voice(name, wav_path, text):
    """导入用户自己的参考音色（WAV + 逐字稿）。"""
    udir = os.path.join(os.path.expanduser("~"), ".local", "share", "audiobook", "voices")
    os.makedirs(udir, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:40] or "voice"
    dst = os.path.join(udir, safe + ".wav")
    shutil.copyfile(wav_path, dst)
    cfg = os.path.join(udir, "voices.json")
    data = []
    if os.path.isfile(cfg):
        try:
            data = json.load(open(cfg, encoding="utf-8"))
        except Exception:
            data = []
    data = [d for d in data if d.get("name") != name]
    data.append({"name": name, "wav": safe + ".wav", "text": text.strip()})
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return dst


# --------------------------------------------------------------------------- #
# ZipVoice：零样本真人音色克隆
# --------------------------------------------------------------------------- #
class ZipVoiceTTS(object):
    """sherpa-onnx ZipVoice 离线零样本 TTS。"""

    engine = ENGINE_ZIPVOICE
    apply_native_speed = True
    apply_pitch = False          # 保持真人参考音色的原始音高，不做变调

    def __init__(self, model_dir=None, num_threads=0, debug=False):
        self.model_dir = find_zipvoice_dir(model_dir)
        if not self.model_dir:
            raise TtsError("找不到 ZipVoice 模型目录（%s）" % ZIPVOICE_MODEL_NAME)
        self.num_threads = int(num_threads or max(1, min(4, os.cpu_count() or 2)))
        self.debug = bool(debug)
        self.num_steps = 4
        self._tts = None
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._sr = 24000
        self.refresh_voices()

    def refresh_voices(self):
        self._voices = _load_voice_list(self.model_dir)
        self._ref_cache = {}

    @property
    def ready(self):
        return self._tts is not None

    @property
    def sample_rate(self):
        return self._sr

    @property
    def num_speakers(self):
        return len(self._voices)

    def voice_names(self):
        return [v["name"] for v in self._voices]

    def voice_sig(self, sid):
        """音色签名（名称 + 参考 WAV 大小/修改时间），用于缓存键，换参考音频不会串音。"""
        if not self._voices:
            return "none"
        v = self._voices[int(sid) % len(self._voices)]
        try:
            st = os.stat(v["wav"])
            return "%s|%d|%d" % (v["name"], st.st_size, int(st.st_mtime))
        except Exception:
            return v["name"]

    def model_tag(self):
        return "zipvoice:%s:%s" % (os.path.basename(self.model_dir), self.num_steps)

    def load(self):
        with self._lock:
            if self._tts is not None:
                return self
            try:
                import sherpa_onnx
            except Exception as e:
                raise TtsError("无法导入 sherpa_onnx：%s" % e)
            d = self.model_dir
            lex = os.path.join(d, "lexicon.txt")
            en = os.path.join(d, "lexicon-en-us.txt")
            lexicon = lex + ("," + en if os.path.isfile(en) else "")
            kw = dict(
                encoder=os.path.join(d, "encoder.int8.onnx"),
                decoder=os.path.join(d, "decoder.int8.onnx"),
                vocoder=os.path.join(d, "vocos_24khz.onnx"),
                tokens=os.path.join(d, "tokens.txt"),
                lexicon=lexicon,
            )
            data_dir = os.path.join(d, "espeak-ng-data")
            if os.path.isdir(data_dir):
                kw["data_dir"] = data_dir
            try:
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        zipvoice=sherpa_onnx.OfflineTtsZipvoiceModelConfig(**kw),
                        num_threads=self.num_threads, provider="cpu", debug=self.debug),
                    max_num_sentences=1,
                )
                v = getattr(cfg, "validate", None)
                if callable(v) and v() is False:
                    raise TtsError("ZipVoice 配置校验失败")
                tts = sherpa_onnx.OfflineTts(cfg)
            except TtsError:
                raise
            except Exception as e:
                raise TtsError("加载 ZipVoice 模型失败：%s" % e)
            self._tts = tts
            try:
                self._sr = int(tts.sample_rate)
            except Exception:
                self._sr = 24000
            for v in self._voices:
                try:
                    self._ref_cache[v["wav"]] = read_wav_f32(v["wav"])
                except Exception:
                    pass
            return self

    def cancel(self):
        self._cancel.set()

    def clear_cancel(self):
        self._cancel.clear()

    def synth(self, text, sid=0, speed=1.0, progress=None):
        text = (text or "").strip()
        self.load()
        if not text:
            return np.zeros(0, dtype=np.float32), self._sr
        if not self._voices:
            raise TtsError("ZipVoice 缺少参考音色（voices/voices.json 或 test_wavs/）")
        try:
            voice = self._voices[int(sid) % len(self._voices)]
        except Exception:
            voice = self._voices[0]
        ref = self._ref_cache.get(voice["wav"])
        if ref is None:
            ref = read_wav_f32(voice["wav"])
            self._ref_cache[voice["wav"]] = ref
        ref_audio, ref_sr = ref
        import sherpa_onnx
        g = sherpa_onnx.GenerationConfig()
        g.reference_audio = ref_audio
        g.reference_sample_rate = ref_sr
        g.reference_text = voice["text"]
        g.num_steps = int(self.num_steps)
        g.speed = max(0.6, min(1.6, float(speed or 1.0)))
        with self._lock:
            self._cancel.clear()
            cb = None
            if progress is not None:
                def cb(samples, p):
                    try:
                        progress(float(p))
                    except Exception:
                        pass
                    return 0 if self._cancel.is_set() else 1
            audio = self._tts.generate(text, g, cb)
            x = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
            sr = int(audio.sample_rate) if audio.sample_rate else self._sr
            return x, sr


# --------------------------------------------------------------------------- #
# Kokoro：103 音色多语言（备选）
# --------------------------------------------------------------------------- #
def kokoro_voice_label(sid):
    sid = int(sid)
    if sid in KOKORO_EN_F:
        return "%d · 英文女声" % sid
    if sid in KOKORO_ZH_F:
        return "%d · 中文女声" % sid
    return "%d · 中文男声" % sid


class KokoroTTS(object):
    """Kokoro v1.1-zh 多语言离线 TTS（103 音色）。"""

    engine = ENGINE_KOKORO
    apply_native_speed = True
    apply_pitch = False          # WSOLA 变调会损伤音质，改为只用语速/音色表达情绪

    def __init__(self, model_dir=None, num_threads=0, debug=False):
        self.model_dir = find_kokoro_dir(model_dir)
        if not self.model_dir:
            raise TtsError("找不到 Kokoro 模型目录（%s）" % KOKORO_MODEL_NAME)
        self.num_threads = int(num_threads or max(1, min(4, os.cpu_count() or 2)))
        self.debug = bool(debug)
        self._tts = None
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._sr = 24000
        self._nspeakers = 103

    @property
    def ready(self):
        return self._tts is not None

    @property
    def sample_rate(self):
        return self._sr

    @property
    def num_speakers(self):
        return self._nspeakers

    def voice_names(self):
        return [kokoro_voice_label(i) for i in range(self._nspeakers)]

    def voice_sig(self, sid):
        return "kokoro:%d" % (int(sid) % max(1, self._nspeakers))

    def model_tag(self):
        return "kokoro:%s" % os.path.basename(self.model_dir)

    def load(self):
        with self._lock:
            if self._tts is not None:
                return self
            try:
                import sherpa_onnx
            except Exception as e:
                raise TtsError("无法导入 sherpa_onnx：%s" % e)
            d = self.model_dir
            mf = ""
            for cand in ("model.int8.onnx", "model.onnx", "model.fp16.onnx"):
                if os.path.exists(os.path.join(d, cand)):
                    mf = os.path.join(d, cand)
                    break
            if not mf:
                raise TtsError("Kokoro 模型文件缺失：%s" % d)
            lexicons = sorted(glob.glob(os.path.join(d, "lexicon-*.txt")))
            fsts = sorted(glob.glob(os.path.join(d, "*.fst")))
            kw = dict(model=mf, voices=os.path.join(d, "voices.bin"),
                      tokens=os.path.join(d, "tokens.txt"),
                      lexicon=",".join(lexicons))
            try:
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(**kw),
                        num_threads=self.num_threads, provider="cpu", debug=self.debug),
                    rule_fsts=",".join(fsts), max_num_sentences=1)
                v = getattr(cfg, "validate", None)
                if callable(v) and v() is False:
                    raise TtsError("Kokoro 配置校验失败")
                tts = sherpa_onnx.OfflineTts(cfg)
            except TtsError:
                raise
            except Exception as e:
                raise TtsError("加载 Kokoro 模型失败：%s" % e)
            self._tts = tts
            try:
                self._sr = int(tts.sample_rate)
                self._nspeakers = max(1, int(tts.num_speakers))
            except Exception:
                self._sr, self._nspeakers = 24000, 103
            return self

    def cancel(self):
        self._cancel.set()

    def clear_cancel(self):
        self._cancel.clear()

    def synth(self, text, sid=0, speed=1.0, progress=None):
        text = (text or "").strip()
        self.load()
        sr = self._sr
        if not text:
            return np.zeros(0, dtype=np.float32), sr
        speed = max(0.5, min(2.0, float(speed or 1.0)))
        sid = int(sid) % max(1, self._nspeakers)
        with self._lock:
            self._cancel.clear()
            cb = None
            if progress is not None:
                def cb(samples, p):
                    try:
                        progress(float(p))
                    except Exception:
                        pass
                    return 0 if self._cancel.is_set() else 1
            audio = self._tts.generate(text, sid, speed, cb)
            x = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
            if audio.sample_rate:
                sr = int(audio.sample_rate)
            return x, sr


def create_tts(engine=DEFAULT_ENGINE, num_threads=0, debug=False):
    if engine == ENGINE_ZIPVOICE or engine == "auto":
        if find_zipvoice_dir():
            return ZipVoiceTTS(num_threads=num_threads, debug=debug)
        if engine == ENGINE_ZIPVOICE:
            raise TtsError("ZipVoice 模型未安装")
    if engine == ENGINE_KOKORO or engine == "auto":
        if find_kokoro_dir():
            return KokoroTTS(num_threads=num_threads, debug=debug)
    raise TtsError("没有可用的离线 TTS 模型")
