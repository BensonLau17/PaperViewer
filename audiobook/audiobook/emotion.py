# -*- coding: utf-8 -*-
"""情感导演：从文字里读出情绪，再翻译成朗读参数。

纯离线、规则驱动，不依赖任何在线服务或大模型：
  * 情绪词典 + 程度副词 + 否定词 + 标点 + 引语/对白 + 章节基调
  * 8 种情绪：joy 喜悦 / gentle 温柔 / sad 悲伤 / angry 愤怒 /
              tense 紧张 / surprise 惊讶 / excited 激昂 / solemn 庄重
  * calm 平静（旁白默认）
每种情绪对应一组韵律参数：语速倍率、音高（半音）、增益（dB）、
句末停顿倍率、软限幅激励，再乘以“情感强度”滑杆。
"""

import re

EMO_CALM = "calm"
EMO_NAMES = {
    "calm": "平静", "joy": "喜悦", "gentle": "温柔", "sad": "悲伤",
    "angry": "愤怒", "tense": "紧张", "surprise": "惊讶",
    "excited": "激昂", "solemn": "庄重",
}

# --------------------------------------------------------------------------- #
# 词典
# --------------------------------------------------------------------------- #
_LEX = {
    "joy": """开心 高兴 快乐 欢喜 喜悦 欣喜 兴奋 欢欣 雀跃 愉快 幸福 甜蜜 微笑 大笑 笑
        哈哈 呵呵 嘿嘿 嘻嘻 狂喜 笑哈哈 笑嘻嘻 笑眯眯 眉飞色舞 欢天喜地 兴高采烈 太好了
        好极了 真棒 美妙 美好 乐趣 有趣 好玩 欢快 喜悦 喜出望外 欣喜若狂 笑容 笑颜 欢笑
        喜气洋洋 乐呵呵 美滋滋 心花怒放 手舞足蹈 笑容满面 笑意 偷笑 咧嘴 开心极了""",
    "gentle": """温柔 轻轻 轻柔 柔声 轻声 悄悄 低声 缓缓 柔和 温存 依偎 抚摸 呢喃 细语
        微微 亲爱的 想念 思念 心疼 珍重 保重 晚安 乖 软软 暖暖 温暖 温馨 恬静 静谧 安详
        静静地 静静地 默默 默默地 含情脉脉 温情 柔情 细声 轻抚 呵护 怜爱 绵绵 悄然 悄悄话
        柔柔 暖暖的 轻飘飘 沉醉 陶醉 悠悠 缓缓地 慢慢地 悄悄地说 轻言细语""",
    "sad": """悲伤 难过 伤心 痛苦 哭 泪 眼泪 呜咽 抽泣 哽咽 心碎 绝望 凄凉 哀伤 悲哀
        忧伤 忧愁 忧郁 泪流满面 痛心 遗憾 可惜 孤独 寂寞 失落 沮丧 悲痛 痛哭 呜呜 唉
        叹息 叹气 舍不得 离别 失去 心酸 委屈 无助 苍凉 凄惨 惨白 沉重 哀愁 伤感
        泪如雨下 泣不成声 潸然泪下 悲痛欲绝 心如刀割 黯然 落泪 哭了 哭着 泪眼 凄然
        苦涩 惨淡 孤零零 悲凉 哀叹 长叹 叹息着 悲恸""",
    "angry": """愤怒 生气 恼火 怒 气愤 暴怒 大吼 咆哮 怒吼 混蛋 该死 可恶 恨 讨厌 滚
        闭嘴 胡说 岂有此理 混账 气得 咬牙 恼怒 愤恨 发火 暴跳如雷 怒不可遏 拍案 大骂
        怒斥 怒喝 斥责 痛骂 火冒三丈 咬牙切齿 愤慨 憎恨 憎恶 厌恶 鄙夷 不屑 凶狠 恶狠狠
        恶毒 混蛋 畜生 废物 住口 放肆 胆敢 竟敢 找死 吼叫 喝道 怒吼着 气急败坏 恼羞成怒""",
    "tense": """害怕 恐惧 惊恐 惊慌 慌张 颤抖 发抖 哆嗦 吓 心惊 胆战 毛骨悚然 紧张 不安
        忐忑 焦虑 焦急 提心吊胆 屏住呼吸 屏息 小心翼翼 冷汗 可怕 恐怖 危机 危险 慌乱
        惊恐万状 心惊肉跳 惊惶 惶恐 惧怕 畏惧 畏缩 战栗 颤栗 瑟瑟 绷紧 窒息 压迫 阴森
        森然 诡异 不祥 噩耗 惊慌失措 心跳 窒息般 令人发指 毛骨悚然 惊悚 发慌 心慌 发怵
        七上八下 心惊胆战 提心吊胆 胆怯 骇然 惊惧""",
    "surprise": """惊讶 吃惊 惊奇 诧异 震惊 竟然 居然 没想到 意外 咦 诶 哎呀 天哪 我的天 哇
        怎么会 真的吗 意想不到 目瞪口呆 大吃一惊 愕然 惊愕 惊呆 愣住 一怔 一愣 难以置信
        不可思议 出乎意料 瞠目结舌 惊诧 大惊失色 惊奇地 惊讶地 猛地 突然 忽然 骤然 陡然
        刹那间 骤然间 猝不及防 出乎意外 岂料 不料 谁知 怔住 呆住 发怔 一惊""",
    "excited": """呐喊 欢呼 高呼 高喊 呼喊 激情 热血 沸腾 振奋 鼓舞 斗志 激昂 慷慨 壮烈
        誓言 发誓 必胜 冲啊 前进 决不 绝不 怒吼 号召 大声 放声 高唱 歌唱 欢呼雀跃
        热血沸腾 慷慨激昂 豪迈 豪情 壮志 冲锋 奋战 拼搏 无畏 英勇 气势磅礴 震天 雷鸣般
        掌声 喝彩 叫好 声嘶力竭 慷慨陈词 意气风发 斗志昂扬 跃跃欲试 摩拳擦掌""",
    "solemn": """庄重 郑重 严肃 庄严 肃穆 沉声 沉声说 郑重其事 庄严地 誓言 承诺 默哀 崇敬
        敬礼 铭记 伟大的 肃然 凝神 凝视 沉静 沉着 冷静 镇定 从容 威严 凛然 肃立 致敬
        虔诚 神圣 庄严宣告 郑重宣布 沉痛 肃静 肃然起敬 掷地有声 一字一句 沉甸甸 凝重
        凝重地 沉重地 缓声 沉声道 威严地 不容置疑 斩钉截铁""",
}

_SPEECH_VERB = {
    # 说话方式 → 情绪提示
    "吼": "angry", "怒吼": "angry", "咆哮": "angry", "怒喝": "angry", "喝道": "angry",
    "骂道": "angry", "大骂": "angry", "斥道": "angry", "喝道": "angry",
    "轻声": "gentle", "低声": "gentle", "柔声": "gentle", "喃喃": "gentle",
    "嘟囔": "gentle", "细语": "gentle", "呢喃": "gentle", "小声": "gentle",
    "笑着说": "joy", "笑道": "joy", "笑眯眯": "joy", "笑着": "joy", "大笑": "joy",
    "哭着": "sad", "哽咽": "sad", "抽泣": "sad", "呜咽": "sad", "泣道": "sad",
    "颤抖着": "tense", "哆嗦": "tense", "颤声": "tense", "惊慌": "tense",
    "惊叫": "surprise", "惊呼": "surprise", "叫道": "excited", "喊道": "excited",
    "高喊": "excited", "高呼": "excited", "大喊": "excited", "大呼": "excited",
    "沉声": "solemn", "沉声道": "solemn", "缓缓道": "solemn", "郑重": "solemn",
    "冷冷地": "solemn", "淡淡道": "solemn", "平静地": "calm",
}

_INTERJ = [
    (r"哈哈+|呵呵+|嘿嘿+|嘻嘻+|哈哈哈", "joy", 0.85),
    (r"呜呜+|嘤嘤+|哇哇", "sad", 0.8),
    (r"唉+|哎+|嗐", "sad", 0.5),
    (r"哼+", "angry", 0.6),
    (r"咦|诶|呃|嗯\?", "surprise", 0.6),
    (r"天哪|天啊|我的天|老天", "surprise", 0.8),
    (r"哎呀|哎哟|哇塞|哇", "surprise", 0.75),
    (r"啊+", None, 0.55),      # 由标点决定
]

_DEGREE_UP = ["非常", "十分", "极其", "格外", "特别", "相当", "多么", "无比", "分外",
              "太", "真", "很", "好", "更", "最", "极", "狂", "万分", "异常"]
_DEGREE_DOWN = ["有点", "有些", "稍微", "稍稍", "略", "稍", "一点", "一丝", "些许", "微微"]
_NEG = ["不", "没", "别", "莫", "未", "无", "非"]

# --------------------------------------------------------------------------- #
# 韵律风格表
# --------------------------------------------------------------------------- #
STYLE = {
    #          语速    音高(st)  增益(dB)  停顿倍率  句末加成  软限幅
    "calm":    (1.00,  0.0,     0.0,     1.00,   0.00,   1.00),
    "joy":     (1.07,  1.3,     1.3,     0.82,  -0.02,   1.10),
    "gentle":  (0.93,  0.4,    -1.4,     1.22,   0.10,   1.00),
    "sad":     (0.87, -1.5,    -2.0,     1.38,   0.16,   1.00),
    "angry":   (1.11,  1.1,     2.6,     0.74,  -0.04,   1.45),
    "tense":   (1.10,  1.6,     0.7,     0.86,   0.00,   1.20),
    "surprise":(1.04,  2.1,     1.8,     1.10,   0.14,   1.15),
    "excited": (1.12,  1.9,     2.4,     0.80,  -0.03,   1.40),
    "solemn":  (0.89, -0.9,     0.3,     1.24,   0.18,   1.00),
}

_LEX_MAP = {}
for _emo, _words in _LEX.items():
    for _w in _words.split():
        _w = _w.strip()
        if _w:
            _LEX_MAP.setdefault(_w, set()).add(_emo)
_LEX_SORTED = sorted(_LEX_MAP.keys(), key=len, reverse=True)


class ScriptContext(object):
    """在给整本书做朗读计划时共享的上下文。"""

    def __init__(self, chapters=None):
        self.chapters = chapters or []
        self.chapter_mood = {}
        self.turn = 0                 # 对白轮次（用于切换角色音色）
        self.prev_dlg = False
        self._stats = {}

    # 第一遍：统计每章的情绪倾向
    def feed(self, u):
        emo, score, _flags = _analyze_text(u.get("text", ""), u.get("dlg", False))
        st = self._stats.setdefault(u.get("ch"), {})
        if emo != EMO_CALM:
            st[emo] = st.get(emo, 0.0) + score
        if u.get("dlg"):
            self.turn_count = getattr(self, "turn_count", 0) + 1

    def mood_of(self, ch):
        st = self._stats.get(ch) or {}
        if not st:
            return None, 0.0
        best = max(st.items(), key=lambda kv: kv[1])
        total = sum(st.values())
        return best[0], min(1.0, best[1] / max(3.0, total * 0.6))


# --------------------------------------------------------------------------- #
# 文本情绪分析
# --------------------------------------------------------------------------- #
def _negated(text, pos):
    """情绪词前 1~2 字内出现否定词 → 视为被否定。"""
    seg = text[max(0, pos - 2):pos]
    return any(seg.endswith(n) for n in _NEG)


def _analyze_text(text, dialogue=False):
    """返回 (emotion, score, flags)。"""
    score = {}
    hits = 0
    flags = set()
    n = len(text)

    # 1) 词典命中（最长优先，避免“笑”重复计入“大笑”）
    taken = [False] * n
    for w in _LEX_SORTED:
        start = 0
        while True:
            p = text.find(w, start)
            if p < 0:
                break
            start = p + len(w)
            if any(taken[p:p + len(w)]):
                continue
            for k in range(p, p + len(w)):
                taken[k] = True
            if _negated(text, p):
                continue
            wgt = 1.0 + 0.35 * (len(w) - 1)
            for emo in _LEX_MAP[w]:
                score[emo] = score.get(emo, 0.0) + wgt
            hits += 1

    # 2) 对话动词
    for v, emo in _SPEECH_VERB.items():
        if v in text:
            if emo != EMO_CALM:
                score[emo] = score.get(emo, 0.0) + 1.6
            if emo == "angry":
                flags.add("shout")
            elif emo == "excited":
                flags.add("call")
            elif emo == "gentle":
                flags.add("soft")

    # 3) 感叹/拟声
    for pat, emo, base in _INTERJ:
        if re.search(pat, text):
            if emo is None:
                if "！" in text or "!" in text:
                    emo = "excited"
                elif "？" in text or "?" in text:
                    emo = "surprise"
                else:
                    emo = "gentle"
            score[emo] = score.get(emo, 0.0) + base * 2.0
            if emo == "joy":
                flags.add("laugh")
            hits += 1

    # 4) 程度副词加权
    boost = 0.0
    for d in _DEGREE_UP:
        if d in text:
            boost += 0.25
            break
    low = 0.0
    for d in _DEGREE_DOWN:
        if d in text:
            low = 0.3
            break

    # 5) 标点
    excl = text.count("！") + text.count("!")
    ques = text.count("？") + text.count("?")
    dots = text.count("…")
    if excl:
        flags.add("excl")
    if ques:
        flags.add("ques")
    if dots:
        flags.add("dots")
    if excl and not score:
        # 光有感叹号：看内容语气，默认偏激昂，有问号则偏惊讶
        score["excited" if not ques else "surprise"] = score.get("excited" if not ques else "surprise", 0.0) + 0.9 * min(excl, 3)
    if ques and not score:
        score["surprise"] = score.get("surprise", 0.0) + 0.5 * min(ques, 2)
    if dots and score:
        # 省略号让情绪沉下来/软下来
        for emo in list(score.keys()):
            if emo in ("angry", "excited", "joy", "surprise"):
                score[emo] *= 0.75
        score["sad"] = score.get("sad", 0.0) + 0.35
        score["gentle"] = score.get("gentle", 0.0) + 0.25

    if not score:
        return EMO_CALM, 0.0, flags

    # 6) 选择最强情绪
    best_emo = max(score.items(), key=lambda kv: kv[1])[0]
    best = score[best_emo]
    # 点号给主情绪加权
    if best_emo in ("angry", "excited", "joy") and excl:
        best += 0.35 * min(excl, 3)
    if best_emo in ("surprise", "tense") and ques:
        best += 0.3 * min(ques, 2)
    intensity = 0.30 + 0.13 * hits + 0.22 * min(1.0, best / 3.0) + boost - low
    if excl >= 2:
        intensity += 0.12
    if dialogue:
        intensity += 0.08
    # 悲伤/温柔/庄重不需要太“过”
    if best_emo in ("sad", "gentle", "solemn"):
        intensity = min(intensity, 0.75)
    intensity = max(0.15, min(1.0, intensity))
    return best_emo, intensity, flags


# --------------------------------------------------------------------------- #
# 生成朗读计划
# --------------------------------------------------------------------------- #
def plan_utterance(u, ctx, settings):
    """就地补充 u：emo / inten / flags / voice / speed / pitch / gain / drive /
    pause_after / pause_before。"""
    settings = settings or {}
    strength = float(settings.get("emotion_strength", 1.0))
    emotion_on = bool(settings.get("emotion_enabled", True))
    base_speed = float(settings.get("speed", 1.0))
    base_speed = max(0.6, min(1.6, base_speed))
    voices = settings.get("voices") or {}
    v_narr = voices.get("narrator", 0)
    v_dlg = voices.get("dialogue", v_narr)
    v_gentle = voices.get("gentle", v_narr)
    character_voices = bool(settings.get("character_voices", True))

    if u.get("h"):
        # 章节标题：平静、稍慢、略低沉，之后停顿较长，不借用章节情绪
        u["emo"] = EMO_CALM
        u["inten"] = 0.0
        u["flags"] = ["head"]
        u["voice"] = int(v_narr)
        u["speed"] = round(base_speed * 0.95, 4)
        u["pitch"] = -0.3
        u["gain"] = 0.0
        u["drive"] = 1.0
        u["pause_after"] = 0.95
        ctx.prev_dlg = False
        return u

    emo, inten, flags = _analyze_text(u["text"], u.get("dlg", False))
    if not emotion_on:
        emo, inten = EMO_CALM, 0.0
    else:
        # 章节基调：句子本身没有明显情绪时，借用整章气场（弱）
        if emo == EMO_CALM:
            m_emo, m_s = ctx.mood_of(u.get("ch"))
            if m_emo in ("sad", "solemn", "joy", "tense") and m_s >= 0.45:
                emo, inten = m_emo, min(0.30, 0.16 * m_s + 0.08)
        else:
            m_emo, _m_s = ctx.mood_of(u.get("ch"))
            if m_emo and m_emo != emo and m_emo in score_consistent(emo):
                inten = min(1.0, inten + 0.05)

    # 对白轮换：切换角色音色
    if u.get("dlg") and not ctx.prev_dlg:
        ctx.turn = getattr(ctx, "turn", 0) + 1
    ctx.prev_dlg = bool(u.get("dlg"))

    if u.get("dlg") and character_voices:
        voice = v_dlg
    else:
        voice = v_narr
        if emo == "gentle" and v_gentle != v_narr:
            voice = v_gentle

    spd, pit, gain, pmul, pad_extra, drive = STYLE.get(emo, STYLE["calm"])
    k = strength * inten if emotion_on else 0.0
    speed = base_speed * (1.0 + (spd - 1.0) * k)
    pitch = pit * k
    gain_db = gain * k
    drive = 1.0 + (drive - 1.0) * k

    # 句末停顿
    t = u["text"]
    end = t.rstrip()[-1:] if t else ""
    pause = 0.24 + pad_extra * k
    if end in "！!":
        pause += 0.10 - 0.05 * k
    elif end in "？?":
        pause += 0.14
    elif "…" in t[-4:]:
        pause += 0.30 + 0.12 * k
    elif end in "：:":
        pause += 0.12
    pause *= pmul ** (0.6 * (k if k else 1.0)) if pmul != 1.0 else 1.0
    if u.get("pe"):
        pause += 0.22
    if u.get("dlg"):
        pause += 0.06
    pause = max(0.12, min(1.6, pause))

    u["emo"] = emo if emotion_on else EMO_CALM
    u["inten"] = round(inten if emotion_on else 0.0, 3)
    u["flags"] = sorted(flags)
    u["voice"] = int(voice)
    u["speed"] = round(speed, 4)
    u["pitch"] = round(pitch, 3)
    u["gain"] = round(gain_db, 3)
    u["drive"] = round(drive, 3)
    u["pause_after"] = round(pause, 3)
    return u


def score_consistent(emo):
    return {"joy": ("joy", "excited"), "excited": ("joy", "excited"),
            "sad": ("sad", "gentle"), "gentle": ("gentle", "sad", "calm"),
            "angry": ("angry", "excited"), "tense": ("tense", "surprise"),
            "surprise": ("surprise", "tense"), "solemn": ("solemn",),
            "calm": ("calm",)}.get(emo, ())


def emoji_of(emo):
    return {"calm": "○", "joy": "☺", "gentle": "♡", "sad": "☂", "angry": "✹",
            "tense": "!", "surprise": "?", "excited": "★", "solemn": "◆"}.get(emo, "○")
