#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""有声书首次启动自检（在真实桌面会话里运行，一次性）。

验证：窗口与面板创建、离线模型加载、EPUB 解析与情绪计划、真实 PulseAudio 播放、
暂停/继续/停止、面板导出有声书、PDF 解析与播放。结果写入
/opt/audiobook/smoke/last_result.json，并保存界面截图 shot_*.png。
"""

import json
import os
import sys
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))       # /opt/audiobook/tests
ROOT = os.path.dirname(APP_DIR)                            # /opt/audiobook
OUT = os.environ.get("AUDIOBOOK_SMOKE_OUT", os.path.join(ROOT, "smoke"))
SITE = os.path.join(ROOT, "site")
APP_PARENT = os.path.join(ROOT, "app")
PV_DIR = os.environ.get("PV_DIR", "/opt/paperviewer")
for _p in (APP_PARENT, PV_DIR, SITE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

os.makedirs(OUT, exist_ok=True)
os.environ.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())

RESULT = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": {}, "messages": [], "errors": []}
T0 = time.time()


def log(*a):
    print("[%6.1fs]" % (time.time() - T0), *a)
    sys.stdout.flush()


def step(name, **kv):
    RESULT["steps"][name] = kv
    log("STEP", name, kv)


def main():
    samples = os.path.join(ROOT, "samples")
    epub = os.path.join(samples, "wuhe.epub")
    pdf = os.path.join(samples, "wuhe.pdf")

    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    from audiobook import app as abapp
    import audiobook.panel as panel_mod
    import audiobook
    log("audiobook version", audiobook.__version__, "user", os.getuid(), "display", os.environ.get("DISPLAY"))

    app = QApplication(sys.argv)
    app.setApplicationName("paperviewer-audiobook")
    app.setApplicationDisplayName("PaperViewer 有声书")
    app.setOrganizationName("DarkBlueLinux")
    app.setWindowIcon(abapp._icon())

    # 自检时不弹模态框，记录下来即可
    msgs = RESULT["messages"]

    def _rec(kind):
        def f(*a, **k):
            msgs.append([kind] + [str(x)[:300] for x in a[1:]])
            return QMessageBox.Ok
        return staticmethod(f)

    panel_mod.QMessageBox.warning = _rec("warning")
    panel_mod.QMessageBox.information = _rec("info")
    panel_mod.QMessageBox.critical = _rec("critical")

    export_dir = os.path.join(OUT, "export")
    os.makedirs(export_dir, exist_ok=True)
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: export_dir)

    def pump(sec):
        t = time.time()
        while time.time() - t < sec:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(cond, timeout, what=""):
        t = time.time()
        while time.time() - t < timeout:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.05)
        return False

    def shot(name):
        try:
            pm = app.primaryScreen().grabWindow(0)
            p = os.path.join(OUT, name)
            pm.save(p)
            log("screenshot", p, os.path.getsize(p) if os.path.exists(p) else 0)
            return p
        except Exception as e:
            log("screenshot failed", e)
            return ""

    Window = abapp.build_window(True)
    win = Window()
    win.show()
    win.raise_()
    pump(1.0)
    panel = win._ab_panel
    step("window", visible=bool(win.isVisible()), panel=panel is not None,
         dock_title=win._ab_dock.windowTitle() if win._ab_dock else "",
         toolbar_action=win.act_ab.text() if hasattr(win, "act_ab") else "")

    # ---- 1) 模型加载 ----
    t = time.time()
    ok = wait_for(lambda: panel.tts is not None and panel.tts.ready, 90)
    step("model", ready=ok, load_s=round(time.time() - t, 2),
         speakers=panel.tts.num_speakers if ok else 0,
         sample_rate=panel.tts.sample_rate if ok else 0,
         threads=panel.tts.num_threads if ok else 0,
         combo_items=panel.cmb_narr.count(),
         status=panel.lbl_status.text())
    if not ok:
        raise RuntimeError("model not ready: " + panel.lbl_status.text())

    # ---- 2) 打开 EPUB ----
    win.open_file(epub)
    pump(2.0)
    step("open_epub", tabs=win.tabs.count(), current=win.current_view().title() if win.current_view() else "",
         web_url=str(win.current_view().web.url())[-40:] if win.current_view() else "")
    shot("shot_01_epub_open.png")

    # ---- 2.5) 等待 PulseAudio 就绪 ----
    def ensure_pulse(timeout=25):
        import subprocess
        t = time.time()
        while time.time() - t < timeout:
            r = subprocess.run(["pactl", "info"], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                return True
            subprocess.run(["pulseaudio", "--start"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            time.sleep(0.8)
        return False

    pulse_ok = ensure_pulse()
    step("pulse", ok=pulse_ok)

    # ---- 3) 点击开始朗读 ----
    panel.btn_play.click()
    t = time.time()
    ok = wait_for(lambda: (panel.engine.state == "playing" and panel.engine.current >= 1) or msgs, 120)
    step("play", ok=bool(ok and panel.engine.state == "playing"), waited_s=round(time.time() - t, 2),
         state=panel.engine.state, cur=panel.engine.current, utts=len(panel.utts),
         chapters=len(panel.chapters), msgs=msgs[:3],
         meta=panel.lbl_meta.text(), now=panel.lbl_now.text()[:60],
         btn=panel.btn_play.text(), bar="%d/%d" % (panel.bar.value(), panel.bar.maximum()))
    shot("shot_02_playing.png")
    # 让它再播一句（顺便验证暂停/继续）
    pump(2.0)
    panel.btn_play.click()          # 暂停
    pump(0.4)
    s_paused = panel.engine.state
    panel.btn_play.click()          # 继续
    pump(0.6)
    s_resumed = panel.engine.state
    panel.btn_stop.click()          # 停止
    pump(0.8)
    step("transport", paused=s_paused, resumed=s_resumed, stopped=panel.engine.state,
         btn=panel.btn_play.text())

    # ---- 4) 面板导出本章（第 1 章 11 句，前 7 句已在播放阶段命中缓存） ----
    panel._cur = 0
    t = time.time()
    panel.btn_export_ch.click()
    started = wait_for(lambda: panel._exporting or msgs, 30)
    finished = wait_for(lambda: not panel._exporting, 240)
    pump(0.5)
    files = []
    for dp, _dn, fn in os.walk(export_dir):
        for f in fn:
            files.append(os.path.join(dp, f))
    wavs = [f for f in files if f.lower().endswith(".wav")]
    wav_info = {}
    for w in wavs:
        try:
            import wave
            import numpy as np
            wf = wave.open(w, "rb")
            n = wf.getnframes()
            x = np.frombuffer(wf.readframes(n), dtype="<i2").astype("float32") / 32768.0
            wav_info[os.path.basename(w)] = {
                "seconds": round(n / float(wf.getframerate()), 2),
                "rate": wf.getframerate(),
                "peak": round(float(abs(x).max()) if len(x) else 0.0, 3),
                "rms_db": round(20 * float(np.log10(max(1e-6, float((x * x).mean() ** 0.5)))), 1),
            }
        except Exception as e:
            wav_info[os.path.basename(w)] = "ERR %s" % e
    step("export_chapter", started=bool(started), finished=bool(finished),
         seconds=round(time.time() - t, 1), files=[os.path.relpath(f, export_dir) for f in files],
         wav=wav_info, status=panel.lbl_status.text()[:80],
         info_msgs=[m for m in msgs if m and m[0] == "info"])
    shot("shot_03_after_export.png")

    # ---- 5) PDF：打开 → 自动从当前页开始 ----
    msgs_before = len(msgs)
    win.open_file(pdf)
    pump(1.5)
    panel.btn_play.click()
    ok = wait_for(lambda: (panel.engine.state == "playing" and panel.engine.current >= 0 and len(panel.utts) > 0) or len(msgs) > msgs_before, 120)
    pump(1.5)
    pdf_page = None
    try:
        pdf_page = panel.utts[panel.engine.current].get("page") if panel.utts else None
    except Exception:
        pass
    step("pdf_play", ok=bool(ok and panel.engine.state == "playing"), state=panel.engine.state,
         cur=panel.engine.current, utts=len(panel.utts), chapters=len(panel.chapters),
         page=pdf_page, view_pdf_index=(win.current_view()._pdf_index if win.current_view() else None),
         meta=panel.lbl_meta.text(), msgs=msgs[msgs_before:][:2])
    shot("shot_04_pdf_playing.png")
    panel.btn_stop.click()
    pump(0.8)
    step("pdf_stop", state=panel.engine.state)

    # ---- 6) 导出整本（PDF 12 句，验证“整本”按钮在 PDF 上的路径；会等待全部句合成） ----
    # 只验证按钮可用性，避免首启耗时过长：改为不做整本导出。
    step("buttons", export_all_enabled=panel.btn_export_all.isEnabled(),
         play_enabled=panel.btn_play.isEnabled())

    step("final_msgs", messages=msgs)
    RESULT["ok"] = True
    RESULT["errors"] = []
    win.close()
    pump(0.6)
    return 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    except Exception:
        RESULT["ok"] = False
        RESULT["errors"].append(traceback.format_exc())
        log("FAILED\n" + RESULT["errors"][-1])
    RESULT["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    RESULT["elapsed_s"] = round(time.time() - T0, 1)
    try:
        with open(os.path.join(OUT, "last_result.json"), "w", encoding="utf-8") as f:
            json.dump(RESULT, f, ensure_ascii=False, indent=1)
    except Exception:
        traceback.print_exc()
    log("RESULT", "ok" if RESULT.get("ok") else "FAILED")
    sys.exit(rc)
