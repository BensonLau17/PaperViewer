# -*- coding: utf-8 -*-
"""PaperViewer 阅读历史。

记录最近打开过的书籍及其阅读位置，启动时据此显示书架页。
存储位置：$XDG_CONFIG_HOME/paperviewer/history.json
"""

import json
import os
import time

MAX_ENTRIES = 60


def _config_home():
    base = os.environ.get("XDG_CONFIG_HOME")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return base


def history_path():
    return os.path.join(_config_home(), "paperviewer", "history.json")


class History(object):
    """阅读历史：按最近打开时间倒序，最多保留 MAX_ENTRIES 条。"""

    def __init__(self, path=None):
        self.path = path or history_path()
        self.entries = []
        self.load()

    # ---- 读写 ------------------------------------------------------------- #
    def load(self):
        self.entries = []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        items = data.get("books") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return
        for it in items:
            if not isinstance(it, dict):
                continue
            p = it.get("path")
            if not isinstance(p, str) or not p:
                continue
            try:
                position = int(it.get("position") or 0)
                opened = float(it.get("opened") or 0)
            except (TypeError, ValueError, OverflowError):
                continue
            if not 0 <= opened <= 4e9:
                opened = 0.0
            title = it.get("title")
            kind = it.get("kind")
            self.entries.append({
                "path": p,
                "title": (title if isinstance(title, str) and title
                          else os.path.basename(p)),
                "kind": kind if isinstance(kind, str) else "",
                "position": position,
                "opened": opened,
            })
        self._sort()

    def save(self):
        d = os.path.dirname(self.path)
        tmp = self.path + ".tmp"
        try:
            if d:
                os.makedirs(d, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "books": self.entries},
                          f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            # 历史写不进去不影响阅读，静默忽略。
            pass

    def _sort(self):
        self.entries.sort(key=lambda e: e.get("opened", 0), reverse=True)
        del self.entries[MAX_ENTRIES:]

    # ---- 查询 ------------------------------------------------------------- #
    def get(self, path):
        for e in self.entries:
            if e["path"] == path:
                return e
        return None

    def list_existing(self):
        """返回文件仍存在的条目。"""
        return [e for e in self.entries if os.path.exists(e["path"])]

    # ---- 更新 ------------------------------------------------------------- #
    def touch(self, path, title="", kind="", position=None):
        """记录一次打开。position 为 None 时保留原位置。"""
        now = time.time()
        e = self.get(path)
        if e is None:
            e = {"path": path, "title": title or os.path.basename(path),
                 "kind": kind or "", "position": 0, "opened": now}
            self.entries.append(e)
        e["opened"] = now
        if title:
            e["title"] = title
        if kind:
            e["kind"] = kind
        if position is not None:
            e["position"] = int(position)
        self._sort()
        self.save()
        return e

    def update_position(self, path, position):
        """只更新阅读位置，不改动打开时间顺序。"""
        e = self.get(path)
        if e is None:
            return
        if int(e.get("position") or 0) == int(position):
            return
        e["position"] = int(position)
        self.save()

    def remove(self, path):
        before = len(self.entries)
        self.entries = [e for e in self.entries if e["path"] != path]
        if len(self.entries) != before:
            self.save()
            return True
        return False

    def clear(self):
        self.entries = []
        self.save()
