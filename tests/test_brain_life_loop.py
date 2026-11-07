# -*- coding: utf-8 -*-
"""Phase 4 · 生活回路（``pet/brain/life_loop.py``）回归。

注入 clock / rng / 数据源，钉住：忽然想起的**每活动日上限**与**同条冷却**、概率收工
闸门；到期约定提醒的**时点门**、**安静时段不投递**、**每人每天 ≤1**、**全局每天上限**；
遗忘曲线接入时**已淡忘的不进池** + 抽中记一次"顺利想起"；以及账本 → 到期约定的筛选
（只挑 pending、未了结、今天到期）。本模块不起 QTimer（那是 Phase 5 门控的事）。
"""
from __future__ import annotations

from datetime import datetime

import pytest

from pet.brain import life_loop as L


def ms_at(year, month, day, hour, minute=0):
    """本地某时刻 → 毫秒（naive 按本地解释，fromtimestamp 回读同小时，与时区无关）。"""
    return datetime(year, month, day, hour, minute).timestamp() * 1000.0


class _Clock:
    def __init__(self, start_ms: float) -> None:
        self.t = start_ms

    def __call__(self) -> float:
        return self.t

    def advance(self, ms: float) -> None:
        self.t += ms


class _Rng:
    """按序列吐数，耗尽后重复最后一个。"""

    def __init__(self, *vals: float) -> None:
        self.vals = list(vals) or [0.0]
        self.i = 0

    def __call__(self) -> float:
        v = self.vals[min(self.i, len(self.vals) - 1)]
        self.i += 1
        return v


def _pool(*cands):
    return lambda t: [dict(c) for c in cands]


# ---------------------------------------------------------------- 忽然想起：上限 / 冷却 / 概率
def test_recall_per_activity_day_cap(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t - 100 * L.DAY_MS, "text": "旧事一"})
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 1, "cooldown_days": 0}, recall_pool=pool)
    assert "忽然想起" in loop.compose_own_life(remaining_slots=1)
    # 本日额度已用完 → 第二次空
    assert loop.compose_own_life(remaining_slots=1) == ""
    assert loop.snapshot()["recallToday"] == 1


def test_recall_cooldown_blocks_repeat(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t - 100 * L.DAY_MS, "text": "旧事"})
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 5, "cooldown_days": 7}, recall_pool=pool)
    assert "忽然想起" in loop.compose_own_life(remaining_slots=1)
    # 同条 7 天内冷却 → 再抽过滤掉 → 空
    assert loop.compose_own_life(remaining_slots=1) == ""
    # 跨过冷却窗口（+8 天，且换到新一活动日）→ 又可冒出
    clock.advance(8 * L.DAY_MS)
    assert "忽然想起" in loop.compose_own_life(remaining_slots=1)


def test_recall_probability_gate_skips(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t, "text": "旧事"})
    # rng=0.9 ≥ quota/slots（2/20=0.1）→ 这次不抽（越接近收工越容易抽）
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.9),
                      options={"recall_per_day": 2, "cooldown_days": 7}, recall_pool=pool)
    assert loop.compose_own_life(remaining_slots=20) == ""


def test_recall_weight_prefers_higher_salience(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool(
        {"cand_id": "ltm:1", "source": "ltm", "salience": 0.1, "created_at": clock.t - 50 * L.DAY_MS, "text": "淡"},
        {"cand_id": "ltm:2", "source": "ltm", "salience": 0.9, "created_at": clock.t - 50 * L.DAY_MS, "text": "浓"},
    )
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0, 0.999),
                      options={"recall_per_day": 5, "cooldown_days": 7}, recall_pool=pool)
    line = loop.compose_own_life(remaining_slots=1)
    assert "浓" in line                                  # 权重高者被累减挑中


# ---------------------------------------------------------------- 到期约定：时点 / 安静 / 限频
def _promise_group(user="阿青", items=None):
    return lambda t: [{"user_id": user, "name": user,
                       "items": items or [{"id": "e1", "text": "周六见面", "by": "me"}]}]


def test_promise_before_at_hour_no_delivery(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 9))              # 09:00 < 10:00
    delivered = []
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      promise_source=_promise_group(), deliver=lambda k, x: delivered.append((k, x)))
    assert loop.tick() == []
    assert delivered == []


def test_promise_quiet_hours_skip(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 5))              # 安静时段 (3,8) 内
    delivered = []
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"promise_at": "00:00", "quiet": (3, 8)},
                      promise_source=_promise_group(), deliver=lambda k, x: delivered.append((k, x)))
    assert loop.tick() == []
    assert delivered == []


def test_promise_delivered_after_at_outside_quiet(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 10))
    delivered = []
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"promise_at": "10:00", "quiet": (3, 8)},
                      promise_source=_promise_group(), deliver=lambda k, x: delivered.append((k, x)))
    assert loop.tick() == ["阿青"]
    assert delivered and "周六见面" in delivered[0][1]


def test_promise_once_per_person_per_day(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    delivered = []
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"promise_at": "00:00", "quiet": (3, 8)},
                      promise_source=_promise_group(), deliver=lambda k, x: delivered.append(k))
    assert loop.tick() == ["阿青"]
    assert loop.tick() == []                            # 同人当天不再投
    assert len(delivered) == 1


def test_promise_global_max_per_day(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    two_users = lambda t: [  # noqa: E731
        {"user_id": "a", "name": "A", "items": [{"id": "1", "text": "x", "by": ""}]},
        {"user_id": "b", "name": "B", "items": [{"id": "2", "text": "y", "by": ""}]},
    ]
    delivered = []
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"promise_at": "00:00", "quiet": (3, 8), "promise_max_per_day": 1},
                      promise_source=two_users, deliver=lambda k, x: delivered.append(k))
    got = loop.tick()
    assert len(got) == 1                                # 全局上限 1
    assert len(delivered) == 1


# ---------------------------------------------------------------- 遗忘曲线接入
class _FakeDecay:
    def __init__(self, frozen=(), r=0.3):
        self._frozen = set(frozen)
        self._r = r
        self._freeze_below = 0.5
        self.reviewed = []

    def state(self, cand_id, meta):
        return {"R": self._r, "frozen": cand_id in self._frozen}

    def review(self, cand_id, meta, rating):
        self.reviewed.append((cand_id, rating))
        return {"R": 1.0, "frozen": False}


def test_frozen_candidate_excluded(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t,
                  "text": "淡忘的", "meta": {"kind": "ltm"}})
    decay = _FakeDecay(frozen={"ltm:1"})
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 5, "cooldown_days": 7},
                      recall_pool=pool, decay=decay)
    assert loop.compose_own_life(remaining_slots=1) == ""     # 冻结的不进池 → 抽不到


def test_recall_reviews_good(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:2", "source": "ltm", "salience": 0.9, "created_at": clock.t,
                  "text": "想起", "meta": {"kind": "ltm"}})
    decay = _FakeDecay(frozen=(), r=0.4)
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 5, "cooldown_days": 7},
                      recall_pool=pool, decay=decay)
    assert "想起" in loop.compose_own_life(remaining_slots=1)
    assert ("ltm:2", "good") in decay.reviewed          # 顺利想起一次


# ---------------------------------------------------------------- 账本 → 到期约定
def test_due_promise_groups_filters(tmp_path):
    now_ms = ms_at(2026, 6, 10, 12)
    entries = [
        {"id": "e1", "cat": "pending", "status": "open", "due": "2026-06-01", "person": "阿青", "text": "见面"},
        {"id": "e2", "cat": "pending", "status": "open", "due": "2099-01-01", "person": "小明", "text": "未来"},
        {"id": "e3", "cat": "pending", "status": "done", "due": "2026-06-01", "person": "老王", "text": "已了结"},
        {"id": "e4", "cat": "fact", "person": "小李", "text": "非约定"},
    ]
    groups = L.due_promise_groups(entries, now_ms=now_ms)
    ids = {g["user_id"] for g in groups}
    assert ids == {"阿青"}                              # 只有到期、未了结的 pending
    assert groups[0]["items"][0]["id"] == "e1"


# ---------------------------------------------------------------- 快照 / 持久化
def test_snapshot_shape(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 3, "cooldown_days": 9, "quiet": (2, 7)})
    snap = loop.snapshot()
    assert snap["recallPerDay"] == 3 and snap["cooldownDays"] == 9
    assert snap["quiet"] == [2, 7] and snap["promiseMaxPerDay"] == 5


def test_state_roundtrip(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t, "text": "旧事"})
    path = tmp_path / "life.json"
    loop = L.LifeLoop(path, now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 5, "cooldown_days": 7}, recall_pool=pool)
    loop.compose_own_life(remaining_slots=1)
    loop2 = L.LifeLoop(path, now=clock, rng=_Rng(0.0),
                       options={"recall_per_day": 5, "cooldown_days": 7}, recall_pool=pool)
    assert "ltm:1" in loop2._state["recall"]            # 冷却记录读回


def test_no_sources_is_safe(tmp_path):
    clock = _Clock(ms_at(2026, 6, 1, 12))
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0))
    assert loop.compose_own_life(remaining_slots=1) == ""
    assert loop.tick() == []


def test_state_file_mode_600(tmp_path):
    import os
    clock = _Clock(ms_at(2026, 6, 1, 12))
    pool = _pool({"cand_id": "ltm:1", "source": "ltm", "salience": 0.9, "created_at": clock.t, "text": "旧事"})
    loop = L.LifeLoop(tmp_path / "life.json", now=clock, rng=_Rng(0.0),
                      options={"recall_per_day": 5, "cooldown_days": 7}, recall_pool=pool)
    loop.compose_own_life(remaining_slots=1)
    mode = os.stat(tmp_path / "life.json").st_mode & 0o777
    assert mode == 0o600
