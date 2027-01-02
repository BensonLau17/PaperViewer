# -*- coding: utf-8 -*-
"""朗读引擎：后台预取合成（生产者线程）+ 逐句播放（消费者线程）。

与界面解耦：所有状态变化通过 on_event(kind, *args) 回调发出：
    ("state", "idle"|"playing"|"paused")
    ("utt", index, utt_dict)          开始朗读某句
    ("progress", rendered_count, total)
    ("error", message)
    ("done",)
"""

import queue
import threading
import time

from .player import StreamPlayer


class AudioEngine(object):
    def __init__(self, renderer, prefetch=3, on_event=None):
        self.renderer = renderer
        self.prefetch = max(1, int(prefetch))
        self.on_event = on_event
        self.utts = []
        self.chapters = []
        self._lock = threading.RLock()
        self._token = 0
        self._state = "idle"
        self._cur = -1
        self._player = None
        self._thread = None
        self._start = 0

    # ---- 事件 ------------------------------------------------------------- #
    def _emit(self, kind, *args):
        cb = self.on_event
        if cb is not None:
            try:
                cb(kind, *args)
            except Exception:
                pass

    # ---- 属性 ------------------------------------------------------------- #
    @property
    def state(self):
        return self._state

    @property
    def current(self):
        return self._cur

    @property
    def start_index(self):
        return self._start

    # ---- 脚本 ------------------------------------------------------------- #
    def set_script(self, utts, chapters):
        self.stop()
        with self._lock:
            self.utts = list(utts or [])
            self.chapters = list(chapters or [])
            self._cur = -1
            self._start = 0

    # ---- 播放控制 --------------------------------------------------------- #
    def play_from(self, index=None, end=None):
        self._halt()
        with self._lock:
            if not self.utts:
                return False
            if index is None:
                index = self._cur if self._cur >= 0 else 0
            index = max(0, min(int(index), len(self.utts) - 1))
            self._token += 1
            token = self._token
            self._start = index
            self._cur = index
            self._state = "playing"
            self._end = len(self.utts) if end is None else max(index + 1, min(int(end), len(self.utts)))
            t = threading.Thread(target=self._run, args=(token, index, self._end),
                                 name="audiobook-engine", daemon=True)
            self._thread = t
            t.start()
        self._emit("state", "playing")
        return True

    def pause(self):
        with self._lock:
            if self._state != "playing":
                return
            self._state = "paused"
            p = self._player
            if p is not None:
                p.pause()
        self._emit("state", "paused")

    def resume(self):
        with self._lock:
            if self._state != "paused":
                return
            self._state = "playing"
            p = self._player
            if p is not None:
                p.resume()
        self._emit("state", "playing")

    def toggle_pause(self):
        if self._state == "playing":
            self.pause()
        elif self._state == "paused":
            self.resume()

    def stop(self, emit=True):
        with self._lock:
            was = self._state
            start = self._start
            has = bool(self.utts)
        self._halt()
        with self._lock:
            self._state = "idle"
            if self._cur < 0 and has:
                self._cur = start
        if emit and was != "idle":
            self._emit("state", "idle")

    def _halt(self):
        """停止当前播放/合成，使其线程退出。不会在持锁状态下等待线程。"""
        with self._lock:
            self._token += 1
            p = self._player
            self._player = None
            t = self._thread
            self._thread = None
        tts = getattr(self.renderer, "tts", None)
        try:
            if tts is not None and hasattr(tts, "cancel"):
                tts.cancel()
        except Exception:
            pass
        if p is not None:
            try:
                p.stop()
            except Exception:
                pass
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)

    def next_sentence(self):
        if not self.utts:
            return
        base = self._cur if self._cur >= 0 else self._start
        self.play_from(min(len(self.utts) - 1, base + 1))

    def prev_sentence(self):
        if not self.utts:
            return
        base = self._cur if self._cur >= 0 else self._start
        if base <= self._start and base > 0:
            # 已经回到本次起点时再往前退一句
            self.play_from(base - 1)
        elif self._state == "idle":
            self.play_from(max(0, base - 1))
        else:
            self.play_from(base)

    def jump(self, index):
        self.play_from(max(0, min(int(index), len(self.utts) - 1)))

    def wait(self, timeout=None):
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)

    # ---- 主循环 ----------------------------------------------------------- #
    def _run(self, token, start, end):
        player = StreamPlayer(stream_name="PaperViewer 有声书")
        with self._lock:
            if token != self._token:
                return
            self._player = player
        q = queue.Queue(maxsize=self.prefetch + 2)
        stop_prod = threading.Event()

        def producer():
            try:
                for i in range(start, end):
                    if stop_prod.is_set() or token != self._token:
                        return
                    u = self.utts[i]
                    x, sr = self.renderer.render(u)
                    if stop_prod.is_set() or token != self._token:
                        return
                    item = (i, x, sr)
                    while not stop_prod.is_set() and token == self._token:
                        try:
                            q.put(item, timeout=0.1)
                            break
                        except queue.Full:
                            continue
                    self._emit("progress", i + 1, len(self.utts))
            except Exception as e:      # 合成失败（模型/内存等）
                try:
                    q.put(("error", str(e)), timeout=0.5)
                except Exception:
                    pass
                return
            finally:
                pass
            while not stop_prod.is_set():
                try:
                    q.put(None, timeout=0.1)
                    break
                except queue.Full:
                    continue

        pt = threading.Thread(target=producer, name="audiobook-producer", daemon=True)
        pt.start()
        try:
            while True:
                if token != self._token:
                    break
                t_wait = time.monotonic()
                buffering = False
                item = None
                while True:
                    if token != self._token:
                        break
                    try:
                        item = q.get(timeout=0.05)
                        break
                    except queue.Empty:
                        if not pt.is_alive() and q.empty():
                            item = None
                            break
                        if not buffering and time.monotonic() - t_wait > 0.35:
                            buffering = True
                            self._emit("buffering", True, self._cur)
                if buffering:
                    self._emit("buffering", False, self._cur)
                if token != self._token:
                    break
                if item is None:
                    break
                if isinstance(item, tuple) and item and item[0] == "error":
                    self._emit("error", item[1])
                    break
                i, x, sr = item
                if token != self._token:
                    break
                self._cur = i
                self._emit("utt", i, self.utts[i])
                # 暂停状态下开始下一句：等恢复
                while self._state == "paused" and token == self._token:
                    time.sleep(0.03)
                if token != self._token:
                    break
                player.play(x, sr)
                while player.is_active():
                    if token != self._token:
                        player.stop()
                        break
                    if self._state == "paused":
                        player.pause()
                        while self._state == "paused" and token == self._token:
                            time.sleep(0.03)
                        if token != self._token:
                            player.stop()
                            break
                        player.resume()
                    time.sleep(0.02)
                if token != self._token:
                    break
                err = player.error()
                if err:
                    self._emit("error", err)
                    break
        finally:
            stop_prod.set()
            with self._lock:
                if token == self._token:
                    self._player = None
                    natural = (self._cur >= end - 1) and (self._state == "playing")
                    if self._state != "idle":
                        self._state = "idle"
                        self._emit("state", "idle")
                    if natural:
                        self._cur = -1
                        self._emit("done")
            pt.join(timeout=3.0)
