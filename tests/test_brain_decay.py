# -*- coding: utf-8 -*-
"""Phase 3 · FSRS-5 代谢治理（``pet/brain/decay.py``）回归。

固定 clock 断言 S/R 演进（不靠墙钟）。钉住：可提取度公式（t=S→R=0.9）、稳定度增长
（R=1 不长、费劲增益更小）、难度更新、起点参数按类别 / 亲密度、豁免（核心 / 未了结约定）、
冻结边界与"查到一次即解冻"、冷却去重、以及状态文件**只有数字不落原文**。
"""
from __future__ import annotations

import json
import math

import pytest

from pet.brain import decay as D

DAY = D.DAY_MS


# ---------------------------------------------------------------- 纯计算：可提取度
def test_retrievability_formula():
    assert D.retrievability(0.0, 7.0) == pytest.approx(1.0)      # 刚记：R=1
    assert D.retrievability(7.0, 7.0) == pytest.approx(0.9, abs=1e-6)  # t==S → 0.9
    assert D.retrievability(70.0, 7.0) < D.retrievability(30.0, 7.0)    # 时间越久越低
    assert D.retrievability(-5.0, 7.0) == pytest.approx(1.0)     # 负天数按 0


def test_retrievability_min_stability_guard():
    # S 低于下限按 S_MIN，绝不因 S=0 除零
    r = D.retrievability(10.0, 0.0)
    assert 0.0 < r <= 1.0


# ---------------------------------------------------------------- 纯计算：稳定度 / 难度
def test_next_stability_no_growth_at_r1():
    s = D.next_stability(7.0, 5.0, 1.0, "good")
    assert s == pytest.approx(7.0)  # R=1 → gain=0 → 不增长


def test_next_stability_grows_and_hard_less_than_good():
    good = D.next_stability(7.0, 5.0, 0.5, "good")
    hard = D.next_stability(7.0, 5.0, 0.5, "hard")
    assert good > 7.0        # 有留存缺口时被想起 → S 拉长
    assert good > hard       # 费劲（W15<1）增益比顺利小
    assert D.S_MIN <= good <= D.S_MAX


def test_next_difficulty_hard_raises_good_steady():
    good = D.next_difficulty(5.0, "good")
    hard = D.next_difficulty(5.0, "hard")
    assert hard > good       # 费劲 → D 变大，以后淡得更快
    assert 1.0 <= good <= 10.0


# ---------------------------------------------------------------- 起点参数
def test_initial_stability_by_category_and_owner():
    assert D.initial_stability({"kind": "ltm", "cat": "pending"}) == 14.0
    assert D.initial_stability({"kind": "ltm", "cat": "fact"}) == 7.0
    assert D.initial_stability({"kind": "ltm", "cat": "note"}) == 3.0
    assert D.initial_stability({"kind": "ltm", "cat": "fact", "owner": True}) == 10.5  # ×1.5
    assert D.initial_stability({"kind": "diary"}) == 7.0


def test_initial_stability_msg_salience_monotonic():
    low = D.initial_stability({"kind": "msg", "salience": 0.1, "intensity": 0.0})
    high = D.initial_stability({"kind": "msg", "salience": 0.9, "intensity": 0.5})
    assert low < high
    assert 3.0 <= high <= 30.0


def test_initial_difficulty_intimacy_monotonic():
    near = D.initial_difficulty({"kind": "ltm", "intimacy": 90})
    far = D.initial_difficulty({"kind": "ltm", "intimacy": 10})
    assert near < far  # 越亲近 → D0 越小（越难淡）
    assert D.initial_difficulty({"kind": "ltm"}) == 5.5
    assert D.initial_difficulty({"kind": "diary"}) == 5.0


# ---------------------------------------------------------------- meta 构造（豁免）
def test_ltm_meta_exempt_core_and_pending():
    core = D.ltm_meta({"cat": "fact", "core": True, "created_at": "2026-01-01T00:00:00+08:00"})
    assert core["exempt"] is True and core["kind"] == "ltm" and core["cat"] == "fact"
    pending = D.ltm_meta({"cat": "pending", "status": "open"})
    assert pending["exempt"] is True
    closed = D.ltm_meta({"cat": "pending", "status": "done"})
    assert closed["exempt"] is False
    plain = D.ltm_meta({"layer": "fact"})
    assert plain["exempt"] is False
    # meta 绝不复制原文
    leaky = D.ltm_meta({"cat": "fact", "text": "机密正文"})
    assert "text" not in leaky and "机密正文" not in json.dumps(leaky, ensure_ascii=False)


# ---------------------------------------------------------------- 状态机（固定 clock）
class _Clock:
    def __init__(self, start_ms: float) -> None:
        self.t = start_ms

    def __call__(self) -> float:
        return self.t

    def advance(self, ms: float) -> None:
        self.t += ms


def _decay(tmp_path, start=1_700_000_000_000.0):
    clock = _Clock(start)
    obj = D.MemoryDecay(tmp_path / "memory-decay.json", now=clock)
    return obj, clock


def test_state_fresh_unit_uses_initial_and_elapsed(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = D.ltm_meta({"cat": "fact", "created_at": "x"})
    # createdAt 解析失败 → 回退当前时刻（start）→ 刚记 R=1
    state = obj.state("ltm:e1", {**meta, "createdAt": clock.t})
    assert state["R"] == pytest.approx(1.0)
    assert state["frozen"] is False


def test_freeze_and_exempt(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = {"kind": "ltm", "cat": "fact", "createdAt": clock.t, "exempt": False}
    # 100 天后 fact 条（S=7）可提取度跌破 0.5 → 冻结
    clock.advance(100 * DAY)
    frozen = obj.state("ltm:e1", meta)
    assert frozen["R"] < 0.5 and frozen["frozen"] is True
    # 豁免项（核心 / 未了结约定）R 再低也不冻结
    exempt_meta = {**meta, "exempt": True}
    still = obj.state("ltm:e1", exempt_meta)
    assert still["frozen"] is False


def test_review_unfreezes_and_persists(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = {"kind": "ltm", "cat": "fact", "createdAt": clock.t, "exempt": False}
    clock.advance(100 * DAY)
    assert obj.state("ltm:e1", meta)["frozen"] is True
    # 查到一次即复习 → 解冻（R=1），reps=1，落盘
    after = obj.review("ltm:e1", meta, "hard")
    assert after is not False and after["frozen"] is False
    assert after["R"] == pytest.approx(1.0) and after["reps"] == 1


def test_review_cooldown_dedups(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = {"kind": "ltm", "cat": "fact", "createdAt": clock.t}
    assert obj.review("ltm:e1", meta, "good") is not False  # 第一次生效
    # 冷却内（默认 1 小时）重复想起只算一次 → False
    clock.advance(D.HOUR_MS // 2)
    assert obj.review("ltm:e1", meta, "good") is False
    # 超过冷却 → 再次生效
    clock.advance(D.HOUR_MS)
    result = obj.review("ltm:e1", meta, "good")
    assert result is not False and result["reps"] == 2


def test_review_bad_rating_or_id_rejected(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = {"kind": "ltm", "createdAt": clock.t}
    assert obj.review("ltm:e1", meta, "easy") is False  # 非 good/hard
    assert obj.review("badprefix:e1", meta, "good") is False  # 前缀非法
    assert obj.state("weird:e1", meta) is None


def test_state_file_only_numbers_no_text(tmp_path):
    obj, clock = _decay(tmp_path)
    meta = {"kind": "msg", "createdAt": clock.t}
    obj.review("msg:m1", meta, "good")
    raw = json.loads((tmp_path / "memory-decay.json").read_text(encoding="utf-8"))
    assert raw["version"] == 1
    rec = raw["units"]["msg:m1"]
    assert set(rec) == {"S", "D", "last", "reps", "hard"}  # 只有数字字段
    assert all(isinstance(v, (int, float)) and math.isfinite(v) for v in rec.values())


def test_no_review_writes_no_file(tmp_path):
    # 没有任何复习记录时，纯读状态不创建文件（规格 §3）
    obj, clock = _decay(tmp_path)
    obj.state("ltm:e1", {"kind": "ltm", "createdAt": clock.t})
    assert not (tmp_path / "memory-decay.json").exists()


def test_reload_roundtrip(tmp_path):
    path = tmp_path / "memory-decay.json"
    clock = _Clock(1_700_000_000_000.0)
    obj = D.MemoryDecay(path, now=clock)
    obj.review("ltm:e1", {"kind": "ltm", "cat": "fact", "createdAt": clock.t}, "hard")
    stored = dict(obj._units["ltm:e1"])
    # 新实例从盘读回同一状态
    obj2 = D.MemoryDecay(path, now=clock)
    assert obj2._units["ltm:e1"]["S"] == pytest.approx(stored["S"])
    assert obj2._units["ltm:e1"]["hard"] == 1


def test_drop_removes_and_forget_event(tmp_path):
    events = []
    clock = _Clock(1_700_000_000_000.0)
    obj = D.MemoryDecay(tmp_path / "memory-decay.json", now=clock,
                        emit=lambda t, p: events.append((t, p)))
    obj.review("ltm:e1", {"kind": "ltm", "createdAt": clock.t}, "good")
    assert obj.drop("ltm:e1") is True
    assert "ltm:e1" not in obj._units
    assert obj.drop("ltm:e1") is False  # 不存在
    types = [t for t, _ in events]
    assert "decay.review" in types and "forget" in types


def test_snapshot_counts_by_kind(tmp_path):
    clock = _Clock(1_700_000_000_000.0)
    obj = D.MemoryDecay(tmp_path / "memory-decay.json", now=clock)
    obj.review("ltm:a", {"kind": "ltm", "createdAt": clock.t}, "good")
    obj.review("msg:b", {"kind": "msg", "createdAt": clock.t}, "good")
    snap = obj.snapshot()
    assert snap["units"] == 2 and snap["byKind"]["ltm"] == 1 and snap["byKind"]["msg"] == 1
