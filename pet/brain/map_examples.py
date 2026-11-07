# -*- coding: utf-8 -*-
"""脑图示例快照（本地区域语义下的离线可复现数据）。

对齐源 ``memory-brain-map.html`` 的示例数据生成逻辑（MEMS/PEOPLE/SESS/TOPICS/
FACTS/LEX/RELS/CONFLICTS），但**改写到本项目的 13 脑区与本地账本五类**
（``trait/fact/event/pending/note``，见 :mod:`pet.brain.ledger`）口径下：

- HTML 的 ``text/gov/emotion/expr/feedback`` 五个区在本地不存在，对应
  ``input/decay/limbic/output/introspect``（见 :mod:`pet.brain.constants`）；
- HTML 的五类 ``episode/fact/reflection/skill/lesson`` 映射到本地类别
  （``event/fact/note/note/trait``，并把两条"说好/答应"的约定归到 ``pending``）；
- HTML 的 ``visibility`` 三档（public/private/group）本地只有私聊/群聊两档，
  示例只产 ``private``/``group``。

产出的是一个**统一 snapshot 结构**（见 :func:`build_example_snapshot` 的 docstring
和 :mod:`pet.brain.map_snapshot`），供 :mod:`pet.brain.map_layout` /
:mod:`pet.brain.recall_model` / :mod:`pet.brain.time_model` 在"真实库为空回退示例"
时与真实数据无关地复用。

随机数用固定种子的 mulberry32（逐式平移源 ``mulberry32(20261028)``），保证布局
逐帧、跨进程可复现。**无 Qt、无磁盘、无网络。**
"""
from __future__ import annotations

import hashlib
from typing import Any

#: 32 位无符号掩码（mulberry32 逐式平移需要）。
_M32 = 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    """``Math.imul``：按 32 位有符号整数相乘，取低 32 位（结果按无符号返回）。"""
    return ((a & _M32) * (b & _M32)) & _M32


class Rand:
    """mulberry32 固定种子随机源（逐式平移源，保证与 JS 同序、跨运行可复现）。"""

    def __init__(self, seed: int = 20261028) -> None:
        self._a = seed & _M32

    def next(self) -> float:
        a = (self._a + 0x6D2B79F5) & _M32
        t = _imul(a ^ (a >> 15), a | 1)
        imul = _imul(t ^ (t >> 7), t | 61)
        t = ((t + imul) & _M32) ^ t
        self._a = a
        return (((t ^ (t >> 14)) & _M32)) / 4294967296.0

    def rr(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self.next()

    def pick(self, seq):
        return seq[int(self.next() * len(seq))]

    def shuffle(self, seq):
        out = list(seq)
        for i in range(len(out) - 1, 0, -1):
            j = int(self.next() * (i + 1))
            out[i], out[j] = out[j], out[i]
        return out

    def age_skew(self, p: float, cap: int) -> int:
        return int((self.next() ** p) * cap)


# ---------------------------------------------------------------- 词法小工具（recall/time 共用）
def bigrams(text: str) -> list[str]:
    """字符二元组（去标点/空白后按相邻两字切片；对齐源 ``bigrams``）。"""
    cleaned = "".join(ch for ch in str(text or "") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    if len(cleaned) <= 1:
        return [cleaned] if cleaned else []
    return [cleaned[i:i + 2] for i in range(len(cleaned) - 1)]


def overlap_sim(a: str, b: str) -> float:
    """两条文本的 bigram 重叠相似度（交集 / 较小集合；对齐源 ``overlapSim``）。"""
    ga, gb = set(bigrams(a)), set(bigrams(b))
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    return inter / min(len(ga), len(gb))


def hash_str(text: str) -> int:
    """FNV-1a 32 位哈希（对齐源 ``hashStr``，仅示例的 sem 兜底扰动用）。"""
    h = 2166136261
    for ch in str(text or ""):
        h ^= ord(ch)
        h = (h * 16777619) & _M32
    return h


def entity_node(name: object) -> str:
    """实体编号：``ent:`` + 名称 sha1 前 12 位（与 :mod:`pet.brain.graph` 同一口径）。"""
    text = str(name or "").strip()
    return "ent:" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- 示例原料（人物/会话/话题，均虚构）
PEOPLE = ("阿青", "小满", "老周", "糖糖", "阿杰", "林林")
SESSIONS = (
    {"key": "private:aqing", "name": "私聊·阿青", "type": "private", "members": ("阿青",)},
    {"key": "private:xiaoman", "name": "私聊·小满", "type": "private", "members": ("小满",)},
    {"key": "group:moyu", "name": "群·摸鱼小队", "type": "group", "members": ("老周", "糖糖", "阿杰", "阿青")},
    {"key": "group:book", "name": "群·读书会", "type": "group", "members": ("林林", "小满", "老周")},
)
SESSION_WEIGHTS = (0.3, 0.25, 0.28, 0.17)
_SESSION_BY = {s["key"]: s for s in SESSIONS}

#: 话题：w=话题词（命中实体用），ep=事件模板（``{p}`` 占位人名）。
TOPICS: dict[str, dict[str, Any]] = {
    "火锅": {"w": ["火锅", "重庆", "排队", "毛肚", "辣", "香菜"],
             "ep": ["{p}说周末想去吃那家重庆火锅，我说排队也陪着去", "{p}吃火锅辣到流眼泪，还说下次要特辣",
                    "和{p}说好发工资那天去吃毛肚火锅", "{p}抱怨那家火锅排队排了一个半小时"]},
    "加班": {"w": ["加班", "下班", "公司", "老板", "项目"],
             "ep": ["{p}加班到九点才下班，说饿得不想说话", "{p}说老板又改需求，项目要延期",
                    "{p}说六点下班，我让{p}到家说一声", "{p}在公司赶项目，午饭都没吃"]},
    "猫": {"w": ["猫", "团子", "猫粮"],
           "ep": ["{p}家的团子把猫粮打翻了，拍了照片给我看", "{p}说团子半夜在床上跑酷", "{p}在纠结给团子换哪种猫粮"]},
    "下雨": {"w": ["下雨", "下大雨", "伞", "打雷"],
             "ep": ["那天下大雨，{p}没带伞，淋着跑回家", "{p}说一打雷就睡不着", "下雨天{p}说想窝在家里看电影"]},
    "生日": {"w": ["生日", "蛋糕", "礼物"],
             "ep": ["{p}说下个月过生日，想要一个小蛋糕", "陪{p}挑生日礼物挑了一晚上", "{p}生日那天大家刷了一排蛋糕"]},
    "电影": {"w": ["电影", "影院"], "ep": ["{p}推荐了一部老电影，说结尾哭了", "{p}吐槽影院前排太近，脖子疼"]},
    "跑步": {"w": ["跑步", "江边", "配速", "膝盖"], "ep": ["{p}早上在江边跑了五公里，配速六分半", "{p}跑步伤了膝盖，说要歇一周"]},
    "考研": {"w": ["考研", "复习", "图书馆", "真题"], "ep": ["{p}在图书馆复习到闭馆，说真题越做越慌", "{p}说考研报名前一定要再确认专业代码"]},
    "剪视频": {"w": ["剪视频", "调色", "字幕", "剪辑"], "ep": ["{p}问我视频调色怎么调才不发灰", "{p}熬夜剪视频，字幕一直对不上轴"]},
    "采购表": {"w": ["采购表", "金额", "标红", "核对"], "ep": ["帮{p}核对采购表，有三行金额对不上", "{p}说采购表要按供应商分开标红"]},
    "搬家": {"w": ["搬家", "房东", "押金", "新家"], "ep": ["{p}要搬家，房东不肯退押金", "{p}说新家离公司近了二十分钟"]},
    "游戏": {"w": ["游戏", "开黑", "上分"], "ep": ["{p}拉我开黑，连输五把", "{p}说今晚要上分上到凌晨"]},
    "闲聊": {"w": [], "ep": ["{p}说早安", "{p}发了一串哈哈哈", "{p}问我在干嘛", "{p}说今天好困"]},
}
TOPIC_KEYS = tuple(TOPICS)
PRE = ("", "", "", "前天", "那天晚上", "上周", "早上", "中午")
SUF = ("", "", "", "，笑死", "，有点心疼", "，我记下了", "，有点委屈")

#: 事实模板：[正文, 话题, 谓语, 宾语实体]。
FACTS = (
    ("{p}不吃香菜", "火锅", "不吃", "香菜"), ("{p}喜欢吃辣", "火锅", "喜欢", "辣"),
    ("{p}养了一只叫团子的猫", "猫", "养", "团子"), ("{p}在准备考研", "考研", "在做", "考研"),
    ("{p}每天六点下班", "加班", "", ""), ("{p}的生日在十一月", "生日", "", ""),
    ("{p}喜欢看老电影", "电影", "喜欢", "电影"), ("{p}跑步膝盖不太好", "跑步", "", ""),
    ("{p}讨厌别人迟到", "", "讨厌", "迟到"), ("{p}对家人很在意，被冒犯会生气", "", "", ""),
    ("{p}周末一般在图书馆", "考研", "常去", "图书馆"), ("{p}最近在学剪视频", "剪视频", "在学", "剪视频"),
)

#: 反思（本地归 ``note``）与准则（本地归 ``trait``）。
REFLECTIONS = (
    "今天被{p}说菜，有点不服气", "今天和{p}聊火锅聊了很久，心情很好", "下雨的晚上群里都不太说话",
    "今天记错了{p}的一件事，被纠正了，下次先问清楚", "群里很热闹，我插不上话，有点失落",
    "{p}说谢谢的时候，我挺开心的", "今天看了一个讲猫的视频，想起团子",
    "今天陪{p}熬夜，困但不想先睡", "{p}今天一直没说话，我有点担心",
)
LESSONS = (
    "散步只定路线不定终点，别排满行程", "别人倾诉时先接住情绪，再给建议", "约好的事提前一天确认一下",
    "不懂的词先查清楚，别装懂", "复习先做真题，再回头看书", "别在别人难过的时候开玩笑",
    "答应别人的事做不到要早说", "排队的店要么早去，要么别去", "累的时候先睡觉，事情明天会更清楚",
    "夸人要夸具体的地方", "别替别人做决定，给选项就好", "下雨天出门前看一眼天气",
    "有人连着几天不说话，可以轻轻问一句", "记不清的事就说记不清，不要编", "做表格先定格式再填数据",
    "看完一本书写三句话就够", "别人说随便的时候，给两个选项", "吵完架先道歉的人不是输了",
    "新的兴趣先试一周再决定要不要坚持", "睡前不看工作消息",
)

#: 词汇 → 实体类型（本地无 ``place/skill`` 分类差异，仅用于实体配色与图标）。
LEX = {
    "重庆": "place", "毛肚": "thing", "香菜": "thing", "辣": "thing", "团子": "thing", "猫粮": "thing",
    "伞": "thing", "蛋糕": "thing", "礼物": "thing", "影院": "place", "江边": "place", "膝盖": "thing",
    "图书馆": "place", "真题": "thing", "字幕": "thing", "调色": "thing", "供应商": "thing", "房东": "person",
    "押金": "thing", "新家": "place", "公司": "place", "老板": "person", "项目": "thing", "游泳": "thing",
    "迟到": "thing", "白平衡": "thing", "小程序": "thing", "周报": "thing", "合同": "thing",
}

#: HTML episode 模板里含"说好/答应/约"的会归到本地 ``pending``（未了结约定）。
_PENDING_RE_TOKENS = ("说好", "答应", "约好")


def _classify_episode(text: str) -> str:
    """事件正文 → 本地类别：含约定词给 ``pending``，否则 ``event``。"""
    return "pending" if any(tok in text for tok in _PENDING_RE_TOKENS) else "event"


def _pick_session(rand: Rand) -> dict:
    x = rand.next()
    acc = 0.0
    for sess, weight in zip(SESSIONS, SESSION_WEIGHTS):
        acc += weight
        if x < acc:
            return sess
    return SESSIONS[0]


def build_example_snapshot(*, seed: int = 20261028, generated_at_ms: float | None = None) -> dict[str, Any]:
    """产出示例 snapshot（统一结构；真实库为空时的回退）。

    结构（:mod:`pet.brain.map_snapshot` 与之一致）::

        {
          "source": "example",
          "character": "",
          "generated_at_ms": float,
          "region_counts": {<13 区>: int},          # 示例给固定值，非真实计数
          "memories": [ <memory>, ... ],            # 长期记忆条目
          "entities": [ <entity>, ... ],            # 图谱实体球
          "sessions": [ {"key","name","type"}, ... ],
          "conflicts": [ [refA, refB, "喜欢 / 不喜欢"], ... ],
          "relations": [ {"sub","pred","obj"}, ... ],
        }

    每条 ``<memory>``::

        {"ref","id","text","cat","layer","person","i0","age_days","valence",
         "frequent","session","vis","topic","source","rel","entities"}

    ``<entity>``::

        {"ref","name","type","mem_refs":[...]}
    """
    rand = Rand(seed)
    memories: list[dict[str, Any]] = []
    seen_text: set[str] = set()

    def add_mem(item: dict[str, Any]) -> dict[str, Any] | None:
        if item["text"] in seen_text:
            return None
        seen_text.add(item["text"])
        item["id"] = f"m{len(memories)}"
        item["ref"] = f"ltm:{item['id']}"
        memories.append(item)
        return item

    # 1) 固定演示条目（含冲突对：喜欢/不喜欢、会/不会）。
    b1 = add_mem({"text": "小满喜欢吃辣", "cat": "fact", "layer": "fact", "person": "小满",
                  "i0": 0.62, "age_days": 40, "valence": 0.2, "frequent": True,
                  "session": None, "vis": "private", "topic": "火锅", "source": "每日抽取",
                  "rel": ["小满", "辣", "喜欢"]})
    b2 = add_mem({"text": "小满不喜欢吃辣", "cat": "fact", "layer": "fact", "person": "小满",
                  "i0": 0.6, "age_days": 6, "valence": -0.1, "frequent": False,
                  "session": None, "vis": "private", "topic": "火锅", "source": "每日抽取",
                  "rel": ["小满", "辣", "不喜欢"]})
    c1 = add_mem({"text": "阿青会游泳", "cat": "fact", "layer": "fact", "person": "阿青",
                  "i0": 0.58, "age_days": 25, "valence": 0.1, "frequent": False,
                  "session": None, "vis": "private", "topic": None, "source": "每日抽取",
                  "rel": ["阿青", "游泳", "会"]})
    c2 = add_mem({"text": "阿青不会游泳", "cat": "fact", "layer": "fact", "person": "阿青",
                  "i0": 0.56, "age_days": 3, "valence": 0.0, "frequent": False,
                  "session": None, "vis": "private", "topic": None, "source": "每日抽取",
                  "rel": ["阿青", "游泳", "不会"]})
    add_mem({"text": "小满不吃香菜", "cat": "fact", "layer": "fact", "person": "小满",
             "i0": 0.7, "age_days": 12, "valence": 0.0, "frequent": False,
             "session": None, "vis": "private", "topic": "火锅", "source": "每日抽取",
             "rel": ["小满", "香菜", "不吃"]})
    add_mem({"text": "和阿青说好发工资那天去吃毛肚火锅", "cat": "pending", "layer": "topic",
             "person": "阿青", "i0": 0.62, "age_days": 9, "valence": 0.4, "frequent": False,
             "session": "private:aqing", "vis": "private", "topic": "火锅", "source": "私聊·阿青",
             "rel": None})
    add_mem({"text": "那天下大雨，小满没带伞，淋着跑回家", "cat": "event", "layer": "lesson",
             "person": "小满", "i0": 0.5, "age_days": 18, "valence": -0.3, "frequent": False,
             "session": "private:xiaoman", "vis": "private", "topic": "下雨", "source": "私聊·小满",
             "rel": None})
    conflicts: list[list[Any]] = []
    if b1 and b2:
        conflicts.append([b1["ref"], b2["ref"], "喜欢 / 不喜欢"])
    if c1 and c2:
        conflicts.append([c1["ref"], c2["ref"], "会 / 不会"])

    # 2) 事件批量生成（本地类别 event/pending）。
    for _guard in range(6000):
        if len(memories) >= 300:
            break
        sess = _pick_session(rand)
        person = rand.pick(sess["members"])
        topic_key = rand.pick(TOPIC_KEYS)
        template = rand.pick(TOPICS[topic_key]["ep"])
        text = template.replace("{p}", person)
        if template.startswith("{p}"):
            pre = rand.pick(PRE)
            if pre:
                text = f"{pre}，{text}"
        text += rand.pick(SUF)
        i0 = rand.rr(0.18, 0.28) if topic_key == "闲聊" else rand.rr(0.34, 0.48)
        if any(tok in text for tok in ("说好", "约", "答应", "生日")):
            i0 += 0.2
        if any(tok in text for tok in ("哭", "委屈", "心疼", "伤", "慌")):
            i0 += 0.15
        i0 = min(0.85, i0)
        if any(tok in text for tok in ("哭", "委屈", "心疼", "伤", "慌", "抱怨", "吐槽", "不肯", "连输", "对不上", "没吃", "饿", "淋着")):
            valence = rand.rr(-0.6, -0.15)
        elif any(tok in text for tok in ("笑死", "推荐", "近了", "陪")):
            valence = rand.rr(0.15, 0.6)
        else:
            valence = rand.rr(-0.1, 0.2)
        add_mem({
            "text": text, "cat": _classify_episode(text), "layer": "topic" if _classify_episode(text) == "pending" else "lesson",
            "person": person, "i0": round(i0, 4), "age_days": rand.age_skew(2, 180),
            "valence": round(valence, 4), "frequent": i0 > 0.5 and rand.next() < 0.12,
            "session": sess["key"], "vis": sess["type"],
            "topic": None if topic_key == "闲聊" else topic_key, "source": sess["name"], "rel": None,
        })

    # 3) 事实（每人随机 7 条；本地 cat=fact）。
    for person in PEOPLE:
        for fact in rand.shuffle(FACTS)[:7]:
            text = fact[0].replace("{p}", person)
            vis = "private" if person in ("阿青", "小满") else ("group" if rand.next() < 0.5 else "private")
            rel = [person, fact[3], fact[2]] if fact[2] else None
            add_mem({
                "text": text, "cat": "fact", "layer": "fact", "person": person,
                "i0": round(rand.rr(0.55, 0.75), 4), "age_days": rand.age_skew(1.4, 180),
                "valence": -0.2 if ("讨厌" in text or "生气" in text) else 0.1,
                "frequent": rand.next() < 0.25, "session": None, "vis": vis,
                "topic": fact[1] or None, "source": "每日抽取", "rel": rel,
            })

    # 4) 反思 → note。
    for _guard in range(400):
        if sum(1 for m in memories if m["cat"] == "note") >= 34:
            break
        text = rand.pick(REFLECTIONS).replace("{p}", rand.pick(PEOPLE))
        if any(tok in text for tok in ("开心", "很好")):
            valence = 0.4
        elif any(tok in text for tok in ("不服气", "失落", "担心", "纠正")):
            valence = -0.3
        else:
            valence = 0.0
        add_mem({
            "text": text, "cat": "note", "layer": "user", "person": "",
            "i0": round(rand.rr(0.42, 0.6), 4), "age_days": rand.age_skew(1.3, 200),
            "valence": valence, "frequent": False, "session": None, "vis": "private",
            "topic": None, "source": "每日反思", "rel": None,
        })

    # 5) 准则 → trait。
    for text in LESSONS:
        add_mem({
            "text": text, "cat": "trait", "layer": "user", "person": "",
            "i0": round(rand.rr(0.5, 0.66), 4), "age_days": rand.age_skew(1.2, 190),
            "valence": 0.1, "frequent": rand.next() < 0.15, "session": None, "vis": "private",
            "topic": None, "source": "道理提炼", "rel": None,
        })

    # 6) 派生实体（人名 / 我 / 话题 / 词汇 / rel 宾语）。
    entities: dict[str, dict[str, Any]] = {}

    def touch_entity(name: str, etype: str) -> dict[str, Any]:
        ent = entities.get(name)
        if ent is None:
            ent = {"ref": entity_node(name), "name": name, "type": etype, "mem_refs": []}
            entities[name] = ent
        return ent

    relations: list[dict[str, str]] = []
    for m in memories:
        text = m["text"]
        if not m["topic"]:
            for tk, spec in TOPICS.items():
                if any(w and w in text for w in spec["w"]):
                    m["topic"] = tk
                    break
        persons = [p for p in PEOPLE if p in text]
        m["persons"] = persons
        names: list[str] = list(persons)
        if "我" in text and m["cat"] != "trait":
            names.append("我")
        if m["topic"]:
            names.append(m["topic"])
        for word in LEX:
            if word in text:
                names.append(word)
        if m["rel"]:
            names.append(m["rel"][1])
        # 保序去重
        uniq: list[str] = []
        for name in names:
            if name not in uniq:
                uniq.append(name)
        m["entities"] = uniq
        for name in uniq:
            if name in PEOPLE or name == "我":
                etype = "person"
            elif name in TOPICS:
                etype = "topic"
            else:
                etype = LEX.get(name, "thing")
            ent = touch_entity(name, etype)
            if m["ref"] not in ent["mem_refs"]:
                ent["mem_refs"].append(m["ref"])
        if m["rel"]:
            sub, obj, pred = m["rel"][0], m["rel"][1], m["rel"][2]
            relations.append({"sub": sub, "pred": pred, "obj": obj})

    # 固定人物关系（对齐源 RELS 尾部）。
    for sub, obj, pred in (("阿青", "老周", "同事"), ("小满", "林林", "室友"),
                           ("糖糖", "阿杰", "同学"), ("阿青", "团子", "养")):
        relations.append({"sub": sub, "pred": pred, "obj": obj})
        touch_entity(sub, "person")
        touch_entity(obj, "person" if obj in PEOPLE else LEX.get(obj, "thing"))

    # 补齐 rel 里的实体（"不吃香菜"里的香菜/小满即使没进其它 mem 也应有节点）。
    for rel in relations:
        for name in (rel["sub"], rel["obj"]):
            if name not in entities:
                etype = "person" if name in PEOPLE else ("topic" if name in TOPICS else LEX.get(name, "thing"))
                touch_entity(name, etype)

    import time as _time
    generated_at = float(generated_at_ms) if generated_at_ms is not None else _time.time() * 1000.0

    return {
        "source": "example",
        "character": "",
        "generated_at_ms": generated_at,
        # 示例固定活动计数：让图例角标"永远有可视内容"（非真实今日事件数）。
        "region_counts": {
            "input": 6, "vision": 1, "audio": 0, "working": 3, "hippo": 4,
            "graph": 2, "ltm": len(memories), "core": 5, "decay": 2, "limbic": 3,
            "life": 1, "output": 4, "introspect": 2,
        },
        "memories": memories,
        "entities": list(entities.values()),
        "sessions": [{"key": s["key"], "name": s["name"], "type": s["type"]} for s in SESSIONS],
        "conflicts": conflicts,
        "relations": relations,
    }


__all__ = [
    "Rand",
    "bigrams",
    "build_example_snapshot",
    "entity_node",
    "hash_str",
    "overlap_sim",
]
