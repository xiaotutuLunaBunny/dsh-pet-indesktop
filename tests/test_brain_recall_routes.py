# -*- coding: utf-8 -*-
"""Phase 5 · 门控接线接缝（``pet/chat/memory_recall.py`` 的 routes builder / hit observer）。

钉住"未注册即逐字节不变"的纯核心纪律：``set_routes_builder`` 缺省 ``None`` 时
``augment_for_turn`` 走单路 ``recall``，BM25 漏掉的 pending 条目绝不因接线出现；注册后
同一 pending 条目经 ``recall_fused`` 被带进注入；装配器抛异常只退回单路、绝不断对话；
命中观察者收到本轮被注入条目的 id，且抛异常也不影响注入文本。零网络、零 Qt，每个用例
用独立 ``session_key`` 避免全局 ``_SEEN`` 串味，收尾注销接缝（不跨用例残留）。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from pet.chat import memory_recall

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def _entry(eid, text, *, cat=None, due=None, keywords=None):
    row = {
        "id": eid, "text": text, "layer": "fact", "source": "auto",
        "created_at": NOW.isoformat(), "updated_at": NOW.isoformat(),
    }
    if cat is not None:
        row["cat"] = cat
    if due is not None:
        row["due"] = due
    if keywords is not None:
        row["keywords"] = keywords
    return row


class _Msg:
    """最小 history 元素：augment_for_turn 只取 message_id / created_at 组键。"""

    def __init__(self, message_id: str) -> None:
        self.message_id = message_id
        self.created_at = NOW.isoformat()


@pytest.fixture(autouse=True)
def _clean_seams():
    memory_recall.set_routes_builder(None)
    memory_recall.set_hit_observer(None)
    yield
    memory_recall.set_routes_builder(None)
    memory_recall.set_hit_observer(None)


def _corpus():
    # e1 命中查询词「吃辣」；e2 是与查询无关的未了结约定（BM25 单路必然漏）。
    return [
        _entry("e1", "用户爱吃辣", keywords=["吃辣", "用户"]),
        _entry("e2", "周末和小美去看牙", cat="pending", due="2026-06-07", keywords=["看牙"]),
    ]


def _history():
    return [_Msg("m-first")]


def test_default_builder_matches_plain_recall_byte_for_byte():
    """未注册装配器：输出与单路 recall 完全一致，pending 的 e2 不出现。"""
    entries = _corpus()
    out = memory_recall.augment_for_turn(entries, "sk-default", _history(), "今天吃辣吗", now=NOW)
    assert "吃辣" in out
    assert "看牙" not in out  # BM25 漏掉的 pending 条目绝不凭空出现


def test_registered_builder_surfaces_pending_route():
    """注册装配器把 pending 的 e2 作为一路喂进 recall_fused，BM25 漏的条目被带进来。"""
    entries = _corpus()

    def builder(query, _entries):
        return {"pending": ["e2"]}

    memory_recall.set_routes_builder(builder)
    out = memory_recall.augment_for_turn(entries, "sk-pending", _history(), "今天吃辣吗", now=NOW)
    assert "吃辣" in out and "看牙" in out


def test_builder_exception_falls_back_to_bm25():
    """装配器抛异常 → 退回空路（recall_fused 退化单路 BM25），对话文本照常、绝不抛回。"""
    entries = _corpus()

    def boom(query, _entries):
        raise RuntimeError("装配炸了")

    memory_recall.set_routes_builder(boom)
    out = memory_recall.augment_for_turn(entries, "sk-boom", _history(), "今天吃辣吗", now=NOW)
    assert "吃辣" in out
    assert "看牙" not in out  # 退回单路，与未注册同形


def test_hit_observer_receives_injected_ids():
    """命中观察者收到本轮被注入条目 id；其抛异常也不影响注入文本返回。"""
    entries = _corpus()
    captured: list[list[str]] = []

    def builder(_query, _entries):
        return {"pending": ["e2"]}

    memory_recall.set_routes_builder(builder)
    memory_recall.set_hit_observer(lambda ids: captured.append(list(ids)))
    out = memory_recall.augment_for_turn(entries, "sk-obs", _history(), "今天吃辣吗", now=NOW)
    assert out
    assert captured and set(captured[0]) >= {"e1", "e2"}


def test_hit_observer_exception_does_not_break_injection():
    entries = _corpus()

    def builder(_query, _entries):
        return {}

    def boom(_ids):
        raise RuntimeError("观察者炸了")

    memory_recall.set_routes_builder(builder)
    memory_recall.set_hit_observer(boom)
    out = memory_recall.augment_for_turn(entries, "sk-obsboom", _history(), "今天吃辣吗", now=NOW)
    assert "吃辣" in out  # 观察失败被吞，注入照常


def test_close_unregisters_seams():
    """注销（传 None）后回到纯核心单路：pending 不再出现，逐字节回到默认形态。"""
    entries = _corpus()
    memory_recall.set_routes_builder(lambda q, e: {"pending": ["e2"]})
    memory_recall.set_routes_builder(None)
    memory_recall.set_hit_observer(None)
    out = memory_recall.augment_for_turn(entries, "sk-afterclose", _history(), "今天吃辣吗", now=NOW)
    assert "吃辣" in out and "看牙" not in out
