# -*- coding: utf-8 -*-
"""轻量 DSP 工具：变调（WSOLA）、增益、软限幅、淡入淡出、响度归一化。

只依赖 numpy。所有信号都是单声道 float32 / float64，幅度范围约 [-1, 1]。
"""

import math

import numpy as np


def to_f32(x):
    a = np.asarray(x, dtype=np.float32)
    if a.ndim > 1:
        a = a.reshape(-1)
    return a


def trim_silence(x, sr, thresh_db=-48.0, pad_ms=30):
    """去掉首尾静音（保留 pad_ms 的余量）。"""
    x = to_f32(x)
    if x.size == 0:
        return x
    thr = 10.0 ** (thresh_db / 20.0)
    idx = np.flatnonzero(np.abs(x) > thr)
    if idx.size == 0:
        return x[:0]
    pad = int(sr * pad_ms / 1000.0)
    a = max(0, int(idx[0]) - pad)
    b = min(x.size, int(idx[-1]) + pad + 1)
    return x[a:b].copy()


def change_gain(x, db):
    if abs(db) < 1e-3:
        return to_f32(x)
    return to_f32(to_f32(x) * np.float32(10.0 ** (db / 20.0)))


def soft_clip(x, drive=1.0):
    """tanh 软限幅：轻微提升响度并给强情绪语句带来一点“推满”的质感。"""
    x = to_f32(x)
    if drive <= 1.01:
        return x
    y = np.tanh(x * drive) / np.tanh(drive)
    return y.astype(np.float32)


def fade(x, sr, in_ms=0, out_ms=0):
    x = to_f32(x).copy()
    if in_ms > 0:
        n = min(x.size, int(sr * in_ms / 1000.0))
        if n > 1:
            x[:n] *= np.linspace(0.0, 1.0, n, dtype=np.float32)
    if out_ms > 0:
        n = min(x.size, int(sr * out_ms / 1000.0))
        if n > 1:
            x[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)
    return x


def silence(sr, seconds):
    n = max(0, int(round(sr * seconds)))
    return np.zeros(n, dtype=np.float32)


def normalize_peak(x, target_db=-1.0):
    """把峰值归一到 target_db（默认 -1 dBFS）。"""
    x = to_f32(x)
    if x.size == 0:
        return x
    peak = float(np.max(np.abs(x)))
    if peak < 1e-6:
        return x
    target = 10.0 ** (target_db / 20.0)
    return (x * np.float32(target / peak)).astype(np.float32)


def resample_linear(x, ratio):
    """线性插值重采样。ratio > 1 表示输出变长（音高降低）。"""
    x = to_f32(x)
    n = x.size
    if n == 0 or abs(ratio - 1.0) < 1e-6:
        return x.copy()
    out_n = max(1, int(round(n / ratio)))
    pos = np.arange(out_n, dtype=np.float64) * ratio
    i0 = np.floor(pos).astype(np.int64)
    frac = (pos - i0).astype(np.float32)
    i0 = np.clip(i0, 0, n - 1)
    i1 = np.clip(i0 + 1, 0, n - 1)
    return (x[i0] * (1.0 - frac) + x[i1] * frac).astype(np.float32)


def wsola(x, sr, rate):
    """WSOLA 时域伸缩：输出长度 = len(x) * rate，音高不变。"""
    x = to_f32(x)
    n = x.size
    if n < 256 or abs(rate - 1.0) < 1e-3:
        return x.copy()
    frame = int(sr * 0.036)          # 36ms 窗
    if frame % 2:
        frame += 1
    hop = frame // 2                 # 50% 重叠
    search = int(sr * 0.010)         # ±10ms 搜索
    out_len = max(1, int(round(n * rate)))
    pad = frame + search + 2
    xp = np.concatenate([np.zeros(pad, np.float32), x,
                         np.zeros(pad + frame + search + int(n * abs(rate - 1.0)) + 4,
                                  np.float32)])
    win = np.hanning(frame).astype(np.float32)
    out = np.zeros(out_len + 2 * frame + 2 * search + 8, np.float32)
    wsum = np.zeros_like(out)

    ana = float(pad)                 # 当前分析帧起点（float）
    prev_start = None
    k = 0
    max_k = int(math.ceil(out_len / float(hop))) + 1
    while k < max_k:
        s = k * hop
        base = int(round(ana))
        if base + frame + search + 1 >= xp.size:
            break
        if prev_start is None:
            best = base
        else:
            # 目标：上一帧的自然延续
            tgt = xp[prev_start + hop: prev_start + hop + frame]
            lo = base - search
            hi = base + search
            if lo < 0:
                lo = 0
            if hi + frame >= xp.size:
                hi = xp.size - frame - 1
            # 用 FFT 批量互相关（帧长很小，直接逐点也可，这里用累加）
            seg = xp[lo:hi + frame]
            c = np.correlate(seg, tgt, mode="valid")
            # 能量归一化，避免偏向高能量位置
            e = np.sqrt(np.convolve(seg * seg, np.ones(frame, np.float32), mode="valid")) + 1e-6
            c = c / e
            best = lo + int(np.argmax(c))
        seg = xp[best:best + frame] * win
        if seg.size < frame:
            break
        out[s:s + frame] += seg
        wsum[s:s + frame] += win
        prev_start = best
        ana += hop / max(rate, 1e-3)
        k += 1

    wsum = np.where(wsum < 1e-3, 1.0, wsum)
    y = (out / wsum)[:min(out_len, out.size)]
    if y.size < out_len:
        y = np.concatenate([y, np.zeros(out_len - y.size, np.float32)])
    return y.astype(np.float32)


def pitch_shift(x, sr, semitones):
    """变调不变速。semitones 为半音数（正=升调）。"""
    x = to_f32(x)
    if abs(semitones) < 0.05 or x.size < 512:
        return x.copy()
    semitones = max(-6.0, min(6.0, float(semitones)))
    r = 2.0 ** (semitones / 12.0)
    # 先重采样（音高 × r、时长 ÷ r），再 WSOLA 拉回原时长，音高保持在 × r
    short = resample_linear(x, r)          # 长度 n / r，音高 × r
    stretched = wsola(short, sr, r)        # 长度再 × r → n
    n = x.size
    if stretched.size < n:
        stretched = np.concatenate([stretched, np.zeros(n - stretched.size, np.float32)])
    return stretched[:n].astype(np.float32)


def concat(parts):
    parts = [to_f32(p) for p in parts if p is not None and len(p)]
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts).astype(np.float32)
