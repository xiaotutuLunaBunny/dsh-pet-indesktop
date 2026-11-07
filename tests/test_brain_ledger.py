# -*- coding: utf-8 -*-
"""Phase 1 · 人物账本数据模型（``pet/brain/ledger.py``）纯函数回归。"""
from __future__ import annotations

from datetime import datetime, timedelta

from pet.brain import ledger as L


def test_normalize_cat_defaults_to_fact():
    assert L.normalize_cat("pending") == "pending"
    assert L.normalize_cat("  TRAIT ") == "trait"
    assert L.normalize_cat("nonsense") == "fact"
    assert L.normalize_cat(None) == "fact"


def test_layer_to_cat_mapping():
    assert L.layer_to_cat("user") == "trait"
    assert L.layer_to_cat("topic") == "pending"
    assert L.layer_to_cat("lesson") == "event"
    assert L.layer_to_cat("fact") == "fact"
    assert L.layer_to_cat("unknown") == "fact"


def test_cat_of_prefers_explicit_then_layer():
    assert L.cat_of({"cat": "note", "layer": "fact"}) == "note"
    assert L.cat_of({"layer": "user"}) == "trait"
    assert L.cat_of({}) == "fact"


def test_person_and_core_and_archived_flags():
    entry = {"person": " 小明 ", "core": True, "archived": False}
    assert L.person_of(entry) == "小明"
    assert L.is_core(entry) is True
    assert L.is_archived(entry) is False
    assert L.person_of({}) == ""


def test_due_state_future_due_none():
    now = datetime(2026, 3, 15, 12, 0, 0)
    assert L.due_state({"due": "2026-03-20T00:00:00"}, now) == "future"
    assert L.due_state({"due": "2026-03-10T00:00:00"}, now) == "due"
    assert L.due_state({"due": "2026-03-15T00:00:00"}, now) == "due"  # 到期即算 due
    assert L.due_state({}, now) == "none"
    assert L.due_state({"due": "not-a-date"}, now) == "none"


def test_ledger_view_groups_by_person_and_cat():
    entries = [
        {"id": "1", "person": "小明", "cat": "fact", "layer": "fact"},
        {"id": "2", "person": "小明", "cat": "pending", "layer": "topic"},
        {"id": "3", "layer": "user"},  # 未归人 + cat 由层推导 → trait
    ]
    view = L.ledger_view(entries)
    assert [e["id"] for e in view["小明"]["fact"]] == ["1"]
    assert [e["id"] for e in view["小明"]["pending"]] == ["2"]
    assert "" in view and [e["id"] for e in view[""]["trait"]] == ["3"]
    # 每个人桶里五类恒存在（空的也是空列表）
    assert set(view["小明"]) == set(L.KINDS)


def test_due_state_tz_naive_input_comparable():
    # naive due 与 aware now 比较不抛（内部对齐时区）
    now = datetime.now().astimezone()
    past = (now - timedelta(days=1)).isoformat()
    assert L.due_state({"due": past}, now) == "due"
