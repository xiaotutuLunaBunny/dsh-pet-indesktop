# -*- coding: utf-8 -*-
"""Phase 4 · 边缘系统情绪（``pet/brain/emotion.py``）回归。

固定 clock、零网络（或注入假 ``complete``）钉住：半衰期公式、双层情绪（scene 全额 /
core 只吃 core_share 且受每小时预算）、判读 → 冲量（不是冲她说的只吃四成）、每人关系
（亲密度按类别单调、信任每日封顶）、**影子模式只记录判读不改回复**、以及状态文件
**只有数字 / 枚举、不落聊天原文**。
"""
from __future__ import annotations

import copy

import pytest

from pet.brain import emotion as E

MIN = E.MINUTE_MS
HOUR = E.HOUR_MS


class _Clock:
    def __init__(self, start_ms: float) -> None:
        self.t = start_ms

    def __call__(self) -> float:
        return self.t

    def advance(self, ms: float) -> None:
        self.t += ms


# ---------------------------------------------------------------- 纯函数
def test_half_life_factor_formula():
    assert E.half_life_factor(0, 45) == 1.0
    assert E.half_life_factor(-5, 45) == 1.0          # 非正不衰减
    assert E.half_life_factor(45 * MIN, 45) == pytest.approx(0.5)
    assert E.half_life_factor(90 * MIN, 45) == pytest.approx(0.25)


def test_clamp_and_sign():
    assert E.clamp("x", 0, 1) == 0
    assert E.clamp(5, 0, 1) == 1
    assert E._sign(-3) == -1 and E._sign(0) == 0 and E._sign(2) == 1


def test_stage_of_monotonic():
    assert E.stage_of({"familiarity": 5, "intimacy": 90}) == "陌生"
    assert E.stage_of({"familiarity": 20, "intimacy": 10}) == "认识"
    assert E.stage_of({"familiarity": 20, "intimacy": 30}) == "熟人"
    assert E.stage_of({"familiarity": 20, "intimacy": 50}) == "朋友"
    assert E.stage_of({"familiarity": 20, "intimacy": 80}) == "亲近"
    assert E.stage_of(None) == "陌生"


# ---------------------------------------------------------------- 判读规范化 / 规则兜底
def test_normalize_appraisal_bad_kind_voided():
    assert E.normalize_appraisal({"kind": "nonsense"}) is None
    assert E.normalize_appraisal(None) is None
    ok = E.normalize_appraisal({"kind": "praise", "target": "me", "intensity": 2,
                                "pad": {"p": 5}, "emotion": {"label": "得意"}})
    assert ok["intensity"] == 1.0                      # 夹到 [0,1]
    assert ok["pad"]["p"] == 1                          # 只留方向
    assert ok["emotion"]["label"] == "得意"


def test_rule_appraise_priority_and_tease():
    assert E.rule_appraise("对不起我错了", directed=True)["kind"] == "apology"
    assert E.rule_appraise("你真棒 谢谢", directed=True)["kind"] == "praise"
    assert E.rule_appraise("你是个傻逼", directed=True)["kind"] == "insult"
    # 骂人词带玩笑语气 → 玩笑损
    assert E.rule_appraise("傻逼哈哈开玩笑的", directed=True)["kind"] == "tease"
    assert E.rule_appraise("今天天气不错", directed=False)["kind"] == "normal"
    assert E.rule_appraise("早点睡吧", directed=True)["kind"] == "care"


def test_parse_json_loose_variants():
    assert E.parse_json_loose('{"kind":"praise"}')["kind"] == "praise"
    assert E.parse_json_loose('```json\n{"kind":"care"}\n```')["kind"] == "care"
    assert E.parse_json_loose('前缀 {"kind":"vent"} 后缀')['kind'] == "vent"
    assert E.parse_json_loose("不是 JSON") is None
    assert E.parse_json_loose("[1,2]") is None          # 数组不算对象


# ---------------------------------------------------------------- 双层情绪
def test_apply_impulse_scene_full_core_shared():
    now = 1_700_000_000_000.0
    em = E.new_emotion(now)
    impulse = {"delta": {"p": 0.12, "a": 0.0, "d": 0.0}, "label": None}
    E.apply_impulse(em, impulse, "k1", now, E.DEFAULT_EMOTION_SETTINGS)
    # scene 全额吃 step，core 只吃 core_share(0.4)
    assert em["scenes"]["k1"]["p"] == pytest.approx(0.12)
    assert em["core"]["p"] == pytest.approx(0.12 * 0.4)


def test_decay_emotion_over_time():
    now = 1_700_000_000_000.0
    s = dict(E.DEFAULT_EMOTION_SETTINGS)
    s["core_half_life_min"] = 60.0
    em = E.new_emotion(now)
    E.apply_impulse(em, {"delta": {"p": 0.1, "a": 0, "d": 0}, "label": None}, "k", now, s)
    before = em["core"]["p"]
    E.decay_emotion(em, now + 60 * MIN, s)              # 一个半衰期
    assert em["core"]["p"] == pytest.approx(before * 0.5)


def test_core_hourly_budget_caps_drift():
    now = 1_700_000_000_000.0
    s = dict(E.DEFAULT_EMOTION_SETTINGS)
    em = E.new_emotion(now)
    for _ in range(40):                                 # 每小时预算 0.5 → core 不会一路涨到顶
        E.apply_impulse(em, {"delta": {"p": 0.12, "a": 0.12, "d": 0.12}, "label": None}, "k", now, s)
    assert em["budget"]["used"] <= s["core_hourly_budget"] + 1e-6


# ---------------------------------------------------------------- 判读 → 冲量
def _appraisal(kind, target, intensity=0.5, label=""):
    return E.normalize_appraisal({"kind": kind, "target": target, "intensity": intensity,
                                  "emotion": {"label": label}})


def test_impulse_target_not_me_only_40_percent():
    mod = E.modulation({})
    me = E.impulse_from_appraisal(_appraisal("praise", "me"), mod, E.DEFAULT_EMOTION_SETTINGS)
    other = E.impulse_from_appraisal(_appraisal("praise", "other"), mod, E.DEFAULT_EMOTION_SETTINGS)
    assert me["delta"]["p"] > other["delta"]["p"]
    assert other["delta"]["p"] == pytest.approx(me["delta"]["p"] * 0.4)


def test_impulse_negative_p_amplified_by_neuroticism():
    neutral = E.impulse_from_appraisal(_appraisal("insult", "me"), E.modulation({}), E.DEFAULT_EMOTION_SETTINGS)
    neurotic = E.impulse_from_appraisal(_appraisal("insult", "me"), E.modulation({"N": 100}), E.DEFAULT_EMOTION_SETTINGS)
    assert neurotic["delta"]["p"] < neutral["delta"]["p"]   # 都是负的，神经质高 → 更负


# ---------------------------------------------------------------- 每人关系
def test_relation_intimacy_monotonic_by_kind():
    now = 1_700_000_000_000.0
    up = E.apply_relation(E.new_person(now), _appraisal("care", "me", 0.8), now)
    down = E.apply_relation(E.new_person(now), _appraisal("insult", "me", 0.8), now)
    assert up["intimacy"] > 10 and down["intimacy"] < 10


def test_relation_trust_daily_cap():
    now = 1_700_000_000_000.0
    p = E.new_person(now)
    a = _appraisal("vent", "me", 0.6)
    for _ in range(10):                                 # 每条 +1 信任，但当天封顶 +4
        E.apply_relation(p, a, now)
    assert p["trust_day"]["gain"] <= 4 + 1e-6
    assert p["trust"] <= 30 + 4 + 1e-6


# ---------------------------------------------------------------- 影子 / 注入两态
def test_off_mode_no_appraise_no_network(tmp_path):
    calls = []
    clock = _Clock(1_700_000_000_000.0)

    def _complete(messages):
        calls.append(messages)
        return '{"kind":"praise","target":"me"}'

    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="off", complete=_complete, now=clock)
    before = copy.deepcopy(obj._emotion)
    assert obj.appraise("你真棒", key="char:a", directed=True) is None
    assert calls == []                                   # 完全不发网络
    assert obj._emotion == before                        # 状态不动
    assert obj.injection("char:a") == ""


def test_shadow_records_state_but_injection_empty(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="shadow", now=clock)
    a = obj.appraise("谢谢你陪我", key="char:a", directed=True)   # 规则兜底：praise
    assert a is not None and a["kind"] == "praise"
    # 影子期确实更新了内部状态……
    assert obj._emotion["scenes"]["char:a"]["p"] > 0
    assert obj._emotion["core"]["p"] > 0
    # ……但不给任何注入文字（回复内容不变）
    assert obj.injection("char:a") == ""


def test_inject_mode_gives_you_now_line(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="inject", now=clock)
    obj.appraise("你真棒", key="char:a", directed=True)
    line = obj.injection("char:a")
    assert line.startswith("【你此刻】")


def test_model_seam_parses_and_updates(tmp_path):
    clock = _Clock(1_700_000_000_000.0)

    def _complete(messages):
        return '{"kind":"praise","target":"me","intensity":0.9,"emotion":{"label":"得意","intensity":0.9}}'

    events = []
    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="inject", complete=_complete,
                           now=clock, emit=lambda t, p: events.append((t, p)))
    a = obj.appraise("你真厉害", key="char:a", directed=True)
    assert a["source"] == "model" and a["kind"] == "praise"
    assert obj._emotion["labels"] and obj._emotion["labels"][0]["name"] == "得意"
    assert ("persona.appraisal",) <= tuple(t for t, _ in events) or any(t == "persona.appraisal" for t, _ in events)


def test_model_failure_falls_back_to_rules(tmp_path):
    clock = _Clock(1_700_000_000_000.0)

    def _boom(messages):
        raise RuntimeError("网络炸了")

    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="shadow", complete=_boom, now=clock)
    a = obj.appraise("你真棒", key="char:a", directed=True)
    assert a is not None and a["source"] == "rules"      # 退回规则，状态照样会动


# ---------------------------------------------------------------- 持久化
def test_state_file_no_plaintext_leak(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="shadow", now=clock)
    secret = "机密原文ABCDEF"
    obj.appraise(secret + " 你真棒", key="char:a", person="p1", directed=True)
    raw = (tmp_path / "emotion.json").read_text(encoding="utf-8")
    assert secret not in raw


def test_reload_roundtrip(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    path = tmp_path / "emotion.json"
    obj = E.PersonaEmotion(path, mode="inject", now=clock)
    obj.appraise("帮帮我怎么办", key="char:a", person="p1", directed=True)
    core_p = obj._emotion["core"]["p"]
    intimacy = obj._persons["p1"]["intimacy"]
    obj2 = E.PersonaEmotion(path, mode="inject", now=clock)
    assert obj2._emotion["core"]["p"] == pytest.approx(core_p)
    assert obj2._persons["p1"]["intimacy"] == pytest.approx(intimacy)


def test_relation_of_view(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    obj = E.PersonaEmotion(tmp_path / "emotion.json", mode="shadow", now=clock)
    obj.appraise("你好", key="char:a", person="p1", directed=True)
    rel = obj.relation_of("p1")
    assert rel is not None and "stage" in rel
    assert obj.relation_of("unknown") is None
