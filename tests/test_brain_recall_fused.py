# -*- coding: utf-8 -*-
"""Phase 2 · 多路 RRF 融合（``pet/chat/memory_recall.py`` 的 ``rrf`` / ``recall_fused``）。

纯内存、零网络：额外路用预置 id 列表或注入的可调用。钉住：RRF 名次单调性与来源追踪、
``routes`` 为空即等价单路 BM25、额外路把 BM25 漏掉的条目带进来、任一路抛异常只丢那一路、
首轮恒空、user 层/归档 topic 不参与、已见第 3 条起跳过。既有 ``recall`` 的行为不受影响。
"""
from __future__ import annotations

from datetime import datetime, timezone

from pet.chat.memory_recall import rrf, recall_fused

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def _entry(eid, text, *, layer="fact", keywords=None, **extra):
    row = {
        "id": eid, "text": text, "layer": layer, "source": "auto",
        "created_at": NOW.isoformat(), "updated_at": NOW.isoformat(),
    }
    if keywords is not None:
        row["keywords"] = keywords
    row.update(extra)
    return row


# ---------------------------------------------------------------- 纯函数 rrf
def test_rrf_prefers_better_and_more_ranks():
    # e1 在两条路都排第一 → 融合分最高；e2 只在一路且名次靠后。
    lists = {
        "bm25": ["e1", "e2", "e3"],
        "graph": ["e1", "e3"],
    }
    fused = rrf(lists)
    order = [cid for cid, _score, _src in fused]
    assert order[0] == "e1"
    # 命中路数记录：e1 两路都命中
    src = {cid: sources for cid, _score, sources in fused}
    assert set(src["e1"]) == {"bm25", "graph"}
    assert set(src["e2"]) == {"bm25"}


def test_rrf_monotonic_in_rank():
    single = rrf({"only": ["a", "b", "c"]})
    scores = {cid: s for cid, s, _ in single}
    assert scores["a"] > scores["b"] > scores["c"]  # 名次越靠前分越高（单调）


# ---------------------------------------------------------------- recall_fused 融合
def _corpus():
    return [
        _entry("e1", "用户爱吃辣", keywords=["吃辣", "用户"]),
        _entry("e2", "周末去香山爬山", keywords=["爬山", "香山"]),
    ]


def test_fused_empty_routes_equals_bm25():
    result = recall_fused(_corpus(), "吃辣的菜今天能做吗", now=NOW, turn_index=2)
    ids = {entry["id"] for entry in result.entries}
    assert "e1" in ids and "e2" not in ids  # 只有 BM25 命中的 e1


def test_fused_extra_route_surfaces_missed_entry():
    result = recall_fused(
        _corpus(), "吃辣的菜今天能做吗",
        routes={"graph": ["e2"]}, now=NOW, turn_index=2)
    ids = {entry["id"] for entry in result.entries}
    assert "e1" in ids and "e2" in ids  # 图谱路把 BM25 漏掉的 e2 带进来


def test_fused_route_exception_is_dropped_not_fatal():
    def boom(query, entries):
        raise RuntimeError("向量服务炸了")

    result = recall_fused(
        _corpus(), "吃辣的菜今天能做吗",
        routes={"vector": boom, "graph": ["e2"]}, now=NOW, turn_index=2)
    ids = {entry["id"] for entry in result.entries}
    # vector 路炸了被丢弃，但 bm25 + graph 仍出结果，绝不整体失败
    assert "e1" in ids and "e2" in ids


def test_fused_first_turn_empty():
    result = recall_fused(_corpus(), "吃辣", now=NOW, turn_index=1)
    assert result.entries == () and result.text == ""


def test_fused_excludes_user_layer_and_archived_topic():
    entries = [
        _entry("u1", "吃辣是偏好", layer="user", keywords=["吃辣"]),
        _entry("t1", "吃辣的话题", layer="topic", keywords=["吃辣"], archived=True),
        _entry("f1", "吃辣的菜", layer="fact", keywords=["吃辣"]),
    ]
    result = recall_fused(entries, "吃辣的菜", now=NOW, turn_index=2)
    ids = {entry["id"] for entry in result.entries}
    assert ids == {"f1"}  # user 层恒定注入、归档 topic 不参与按需命中


def test_fused_seen_skips_third_onward():
    entries = [
        _entry("a", "吃辣甲", keywords=["吃辣"]),
        _entry("b", "吃辣乙", keywords=["吃辣"]),
        _entry("c", "吃辣丙", keywords=["吃辣"]),
    ]
    # seen 含 a：前两条无论是否已见都注入，c 顺延进来补足
    result = recall_fused(entries, "吃辣的菜", seen={"a"}, now=NOW, turn_index=2, top_k=3)
    ids = {entry["id"] for entry in result.entries}
    assert "a" in ids  # 第 1 条已见仍注入
    assert "c" in ids  # 第 3 条起跳过已见，未见者顺延


def test_fused_route_callable_receives_query():
    seen_query = {}

    def route(query, entries):
        seen_query["q"] = query
        return [entry["id"] for entry in entries if "香山" in entry["text"]]

    result = recall_fused(_corpus(), "吃辣的菜", routes={"graph": route}, now=NOW, turn_index=2)
    assert seen_query["q"] == "吃辣的菜"
    assert {e["id"] for e in result.entries} >= {"e2"}
