# -*- coding: utf-8 -*-
"""音频播放：通过 PulseAudio 的 pacat（或 alsa 的 aplay）子进程流式播放 float32 PCM。

自己按实时节拍向管道喂数据，因此暂停 = 停止喂数据（延迟约等于 latency_ms），
停止 = 淡出后结束进程，不依赖 QtMultimedia。
"""

import shutil
import subprocess
import threading
import time

import numpy as np


class PlayerError(RuntimeError):
    pass


def backend_available():
    return bool(shutil.which("pacat") or shutil.which("aplay"))


class StreamPlayer(object):
    """单句级别、可暂停/继续/停止的流式播放器。"""

    def __init__(self, latency_ms=130, stream_name="PaperViewer 有声书",
                 on_error=None):
        self.latency_ms = int(latency_ms)
        self.stream_name = stream_name
        self.on_error = on_error
        self._proc = None
        self._thread = None
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._state = "idle"       # idle / playing / paused
        self._pos = 0              # 已写入样本数
        self._total = 0
        self._sr = 24000
        self._err = None

    # ---- 查询 ------------------------------------------------------------- #
    @property
    def state(self):
        return self._state

    def is_active(self):
        t = self._thread
        return bool(t is not None and t.is_alive())

    def position(self):
        """已播放时长（秒，估算）。"""
        return self._pos / float(self._sr or 24000)

    def error(self):
        return self._err

    # ---- 控制 ------------------------------------------------------------- #
    def play(self, x, sr):
        """开始播放一段单声道 float32 波形（非阻塞）。"""
        self.wait()
        x = np.ascontiguousarray(np.asarray(x, dtype=np.float32).reshape(-1))
        self._err = None
        self._stop.clear()
        self._pause.clear()
        self._pos = 0
        self._total = int(x.size)
        self._sr = int(sr)
        self._state = "playing"
        self._thread = threading.Thread(target=self._run, args=(x, int(sr)),
                                        name="audiobook-player", daemon=True)
        self._thread.start()

    def pause(self):
        if self.is_active() and self._state == "playing":
            self._pause.set()
            self._state = "paused"

    def resume(self):
        if self._state == "paused":
            self._pause.clear()
            self._state = "playing"

    def stop(self, join_timeout=0.6):
        self._stop.set()
        self._pause.clear()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(join_timeout)
        self._state = "idle"

    def wait(self, timeout=None):
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)

    # ---- 内部 ------------------------------------------------------------- #
    def _cmd(self, sr):
        pacat = shutil.which("pacat")
        if pacat:
            cmd = [pacat, "--playback", "--raw", "--format=float32le",
                   "--rate=%d" % sr, "--channels=1",
                   "--latency-msec=%d" % self.latency_ms,
                   "--process-time-msec=%d" % max(20, self.latency_ms // 4),
                   "--client-name=audiobook",
                   "--stream-name=%s" % self.stream_name]
            return cmd
        aplay = shutil.which("aplay")
        if aplay:
            return [aplay, "-q", "-t", "raw", "-f", "FLOAT_LE", "-r", str(sr), "-c", "1"]
        return None

    def _fail(self, msg):
        self._err = msg
        if self.on_error is not None:
            try:
                self.on_error(msg)
            except Exception:
                pass

    def _run(self, x, sr):
        cmd = self._cmd(sr)
        if not cmd:
            self._fail("没有可用的音频输出工具（pacat / aplay）")
            self._state = "idle"
            return
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE)
        except Exception as e:
            self._fail("启动音频输出失败：%s" % e)
            self._state = "idle"
            return
        self._proc = proc
        n = int(x.size)
        chunk = max(128, int(sr * 0.020))          # 20ms 一块
        pos = 0
        t0 = time.monotonic() - pos / float(sr)
        ok = True
        try:
            while pos < n:
                # 暂停：停喂数据；恢复后重设节拍
                if self._pause.is_set():
                    while self._pause.is_set() and not self._stop.is_set():
                        time.sleep(0.015)
                    t0 = time.monotonic() - pos / float(sr)
                if self._stop.is_set():
                    break
                # 实时节拍，避免一次灌满管道
                due = t0 + pos / float(sr)
                now = time.monotonic()
                if due > now:
                    if self._stop.wait(min(due - now, 0.05)):
                        break
                    continue
                end = min(n, pos + chunk)
                data = x[pos:end].tobytes()
                try:
                    proc.stdin.write(data)
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    ok = False
                    break
                pos = end
                self._pos = pos
            if self._stop.is_set() and ok and proc.poll() is None:
                # 停止：把当前 30ms 淡出后收尾，避免爆音
                fn = min(n - pos, int(sr * 0.03)) if pos < n else 0
                if fn > 0:
                    ramp = np.linspace(1.0, 0.0, fn, dtype=np.float32)
                    try:
                        proc.stdin.write((x[pos:pos + fn] * ramp).tobytes())
                        proc.stdin.flush()
                    except Exception:
                        pass
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            if not self._stop.is_set():
                # 正常放完：等进程把缓冲播完（留一点余量），但不无限等
                deadline = time.monotonic() + self.latency_ms / 1000.0 + 1.0
                while proc.poll() is None and time.monotonic() < deadline:
                    if self._stop.is_set():
                        break
                    time.sleep(0.01)
        finally:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=0.4)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            if not ok and not self._stop.is_set():
                err = b""
                try:
                    if proc.stderr is not None:
                        err = proc.stderr.read() or b""
                except Exception:
                    pass
                msg = err.decode("utf-8", "replace").strip().splitlines()
                tail = msg[-1] if msg else "音频输出进程意外结束"
                self._fail("音频输出失败：%s（PulseAudio 是否在运行？）" % tail)
            try:
                if proc.stderr is not None:
                    proc.stderr.close()
            except Exception:
                pass
            self._state = "idle"
