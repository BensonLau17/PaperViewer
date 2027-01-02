# -*- coding: utf-8 -*-
"""有声书命令行工具（无界面）：查模型、看脚本、合成片段、整书导出。

用法示例：
    paperviewer-audiobook --batch info
    paperviewer-audiobook --batch script 某书.epub --limit 20
    paperviewer-audiobook --batch speak "他猛地站起来，怒吼道：“不行！”" --out /tmp/a.wav
    paperviewer-audiobook --batch export 某书.epub ~/Music/有声书 --whole
    paperviewer-audiobook --batch bench --sids 0,1,2,3,4,5,6,7
"""

import argparse
import os
import shutil
import sys
import tempfile
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
APP_PARENT = os.path.dirname(APP_DIR)
SITE_DIR = os.path.normpath(os.path.join(APP_PARENT, "..", "site"))
PV_DIR = os.environ.get("PV_DIR", "/opt/paperviewer")
for _p in (SITE_DIR, PV_DIR, APP_PARENT):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from . import emotion, textkit, synth                      # noqa: E402
from .tts import (
    TtsError, create_tts, available_engines, DEFAULT_ENGINE,
    find_zipvoice_dir, find_kokoro_dir, add_custom_voice,
)
from .synth import Renderer, default_settings, voices_for_engine


def _settings(args):
    eng = getattr(args, "engine", None) or DEFAULT_ENGINE
    s = default_settings()
    s["engine"] = eng
    s["voices"] = voices_for_engine(eng)
    if getattr(args, "speed", None):
        s["speed"] = float(args.speed)
    if getattr(args, "strength", None) is not None:
        s["emotion_strength"] = float(args.strength)
    if getattr(args, "no_emotion", False):
        s["emotion_enabled"] = False
    if getattr(args, "no_char_voices", False):
        s["character_voices"] = False
    for k, attr in (("narrator", "narrator"), ("dialogue", "dialogue"), ("gentle", "gentle")):
        v = getattr(args, attr, None)
        if v is not None:
            s["voices"][k] = int(v)
    return s


def _load_book(path):
    from pv.books import open_book
    if not os.path.isfile(path):
        raise SystemExit("文件不存在：%s" % path)
    workdir = tempfile.mkdtemp(prefix="ab_book_")
    try:
        book = open_book(path, workdir)
    except Exception as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise SystemExit("无法解析书籍：%s（%s）" % (path, e))
    return book, workdir


def cmd_info(args):
    print("可用引擎：", ", ".join(available_engines()))
    for label, d in (("ZipVoice", find_zipvoice_dir()), ("Kokoro", find_kokoro_dir())):
        print("%s 模型：%s" % (label, d or "未安装"))
        if d:
            for f in sorted(os.listdir(d)):
                p = os.path.join(d, f)
                if os.path.isfile(p):
                    print("   %-28s %8.1f KB" % (f, os.path.getsize(p) / 1024.0))
                else:
                    n = sum(len(fs) for _r, _d, fs in os.walk(p))
                    print("   %-28s %8d files" % (f + "/", n))
    print("播放后端：", "pacat" if shutil.which("pacat") else ("aplay" if shutil.which("aplay") else "无"))
    print("ffmpeg：", shutil.which("ffmpeg") or "未安装（导出 WAV）")
    if not args.no_load:
        t0 = time.time()
        tts = create_tts(getattr(args, "engine", None) or DEFAULT_ENGINE,
                         num_threads=args.threads or 0)
        names = tts.voice_names()
        tts.load()
        print("引擎 %s 加载 %.2fs，采样率 %d，音色数 %d，线程 %d"
              % (tts.engine, time.time() - t0, tts.sample_rate, tts.num_speakers, tts.num_threads))
        if tts.engine == "zipvoice":
            for i, n in enumerate(names[:20]):
                print("   参考音色 %2d: %s" % (i, n))
    return 0


def _plan_single(text, settings):
    """用与整书相同的规则为单句生成朗读计划（含情绪分析）。"""
    utts = [{"i": 0, "ch": 0, "cht": "", "page": -1, "text": text,
             "speak": textkit.to_speak(text) or text, "dlg": textkit.is_dialogue(text),
             "ps": True, "pe": True}]
    chapters = [{"index": 0, "title": "", "first": 0, "last": 0, "page": -1}]
    textkit.plan(utts, chapters, settings)
    utts[0]["c"] = 0
    return utts, chapters


def cmd_speak(args):
    settings = _settings(args)
    text = " ".join(args.text).strip()
    if not text:
        raise SystemExit("请提供要朗读的文本")
    utts, _ch = _plan_single(text, settings)
    u = utts[0]
    print("文本：%s" % u["text"])
    print("朗读：%s（%s）" % (u["speak"], "对白" if u["dlg"] else "旁白"))
    print("情绪：%s %.2f  标记=%s" % (u["emo"], u["inten"], ",".join(u.get("flags", []))))
    print("计划：音色 #%d 语速 %.3f 音高 %+.2f 半音 增益 %+.1f dB 驱动 %.2f 停顿 %.2f s"
          % (u["voice"], u["speed"], u["pitch"], u["gain"], u["drive"], u["pause_after"]))
    tts = create_tts(settings["engine"], num_threads=args.threads or 0)
    t0 = time.time()
    renderer = Renderer(tts, cache_dir=args.cache or None)
    x, sr = renderer.render(u)
    t1 = time.time()
    dur = len(x) / float(sr)
    out = args.out or "speak.wav"
    synth.write_wav(out, x, sr)
    print("合成 %.2fs → 音频 %.2fs（RTF %.2f）→ %s" % (t1 - t0, dur, (t1 - t0) / max(dur, 1e-6), out))
    return 0


def cmd_script(args):
    settings = _settings(args)
    book, workdir = _load_book(args.book)
    try:
        t0 = time.time()
        utts, chapters = textkit.build_script(book, settings)
        print("解析+分析耗时 %.2fs：%d 句，%d 章" % (time.time() - t0, len(utts), len(chapters)))
        for c in chapters[:40]:
            print("  [%d] %s  (%d 句, 页 %s)" % (c["index"] if "index" in c else 0, c["title"],
                                             c["last"] - c["first"] + 1, c.get("page")))
        print("-" * 70)
        n = args.limit or len(utts)
        for u in utts[:n]:
            print("%4d %s %-4s %s%s"
                  % (u["i"], emotion.emoji_of(u["emo"]), "%d%%" % int(u["inten"] * 100),
                     "[对白]" if u["dlg"] else "", u["text"][:60]))
        if args.json:
            synth.script_to_json(utts, chapters, args.json)
            print("脚本已写入", args.json)
    finally:
        try:
            book.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    return 0


def cmd_export(args):
    settings = _settings(args)
    book, workdir = _load_book(args.book)
    try:
        t0 = time.time()
        utts, chapters = textkit.build_script(book, settings)
        title = getattr(book, "title", "") or os.path.splitext(os.path.basename(args.book))[0]
        print("《%s》%d 句，%d 章（分析 %.2fs）" % (title, len(utts), len(chapters), time.time() - t0))
        if not utts:
            print("没有可朗读的文本")
            return 1
        if args.limit:
            utts = utts[:args.limit]
            chapters = [c for c in chapters if c["first"] < len(utts)]
            for c in chapters:
                c["last"] = min(c["last"], len(utts) - 1)
        tts = create_tts(settings["engine"], num_threads=args.threads or 0)
        renderer = Renderer(tts, cache_dir=args.cache or None)
        sel = [{"title": title, "first": 0, "last": len(utts) - 1}] if args.whole else chapters
        last = [0.0]

        def prog(done, total):
            now = time.time()
            if now - last[0] > 1.0 or done >= total:
                last[0] = now
                print("  %d / %d 句 (%.0f%%)" % (done, total, 100.0 * done / max(1, total)))
                sys.stdout.flush()

        t1 = time.time()
        files = synth.export_book(renderer, utts, sel, args.out_dir, title,
                                  per="book" if args.whole else "chapter",
                                  progress=prog)
        print("导出 %d 个文件，用时 %.1fs，缓存命中 %d / 未命中 %d"
              % (len(files), time.time() - t1, renderer.stats["hits"], renderer.stats["miss"]))
        for f in files:
            print("  ", f)
    finally:
        try:
            book.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    return 0


def cmd_bench(args):
    text = args.text or "他猛地推开门，怒吼道：“你竟然敢骗我！”"
    sids = [int(x) for x in (args.sids or "0").split(",") if x.strip() != ""]
    tts = create_tts(getattr(args, "engine", None) or DEFAULT_ENGINE,
                     num_threads=args.threads or 0)
    t0 = time.time()
    tts.load()
    print("模型加载 %.2fs，音色数 %d，采样率 %d" % (time.time() - t0, tts.num_speakers, tts.sample_rate))
    for sid in sids:
        sid = sid % max(1, tts.num_speakers)
        t0 = time.time()
        x, sr = tts.synth(text, sid=sid, speed=1.0)
        dt = time.time() - t0
        dur = len(x) / float(sr or 1)
        rms = float((x.astype("float64") ** 2).mean() ** 0.5) if len(x) else 0.0
        print("  sid %3d: %5.2fs 音频, 合成 %5.2fs, RTF %.2f, RMS %.3f, peak %.3f"
              % (sid, dur, dt, dt / max(dur, 1e-6), rms, float(abs(x).max()) if len(x) else 0.0))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="paperviewer-audiobook --batch",
                                 description="PaperViewer 有声书命令行工具")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--cache", default=None)
    ap.add_argument("--engine", choices=("zipvoice", "kokoro", "auto"), default=DEFAULT_ENGINE,
                    help="TTS 引擎（默认 zipvoice，真人音色克隆）")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("info", help="查看模型与运行环境")
    p.add_argument("--no-load", action="store_true")
    p.set_defaults(fn=cmd_info)

    p = sub.add_parser("script", help="查看一本书的朗读脚本（句子 + 情绪标注）")
    p.add_argument("book")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", default=None)
    p.add_argument("--speed", default=None)
    p.add_argument("--strength", type=float, default=None)
    p.add_argument("--no-emotion", action="store_true")
    p.add_argument("--no-char-voices", action="store_true")
    p.add_argument("--narrator", type=int, default=None)
    p.add_argument("--dialogue", type=int, default=None)
    p.add_argument("--gentle", type=int, default=None)
    p.set_defaults(fn=cmd_script)

    p = sub.add_parser("speak", help="合成一段文本")
    p.add_argument("text", nargs="+")
    p.add_argument("--out", default=None)
    p.add_argument("--speed", default=None)
    p.add_argument("--strength", type=float, default=None)
    p.add_argument("--no-emotion", action="store_true")
    p.add_argument("--no-char-voices", action="store_true")
    p.add_argument("--narrator", type=int, default=None)
    p.add_argument("--dialogue", type=int, default=None)
    p.add_argument("--gentle", type=int, default=None)
    p.set_defaults(fn=cmd_speak)

    p = sub.add_parser("export", help="导出一本书的有声版")
    p.add_argument("book")
    p.add_argument("out_dir")
    p.add_argument("--whole", action="store_true", help="合并为单个音频文件")
    p.add_argument("--limit", type=int, default=0, help="只导出前 N 句（试听）")
    p.add_argument("--speed", default=None)
    p.add_argument("--strength", type=float, default=None)
    p.add_argument("--no-emotion", action="store_true")
    p.add_argument("--no-char-voices", action="store_true")
    p.add_argument("--narrator", type=int, default=None)
    p.add_argument("--dialogue", type=int, default=None)
    p.add_argument("--gentle", type=int, default=None)
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("bench", help="测量各音色的合成速度")
    p.add_argument("--sids", default="0")
    p.add_argument("--text", default=None)
    p.set_defaults(fn=cmd_bench)

    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    try:
        return args.fn(args)
    except TtsError as e:
        print("错误：", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
