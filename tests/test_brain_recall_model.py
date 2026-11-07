# -*- coding: utf-8 -*-
"""Phase 1 · 检索内核 ``pet/brain/recall_model.py`` 的加权/门槛/去重/降级回归。

无 Qt、离线：钉住「六路分量求和 = 总分」「未配向量 sem 恒 0 且标注」「冻结不冒出」
「意图 ±0.05」「bigram 去重 ≥0.82」「私聊/群聊门槛」。用受控 snapshot 做精确断言，
用示例 snapshot 跑一次真实集成，两端都不许回归。"""
from __future__ import annotations

import pytest

from pet.brain import map_examples, map_snapshot, recall_model


def _mem(ref, text, *, cat="fact", i0=0.5, R=0.8, frozen=False, vis="private", entities=()):
    return {"ref": ref, "id": ref.split(":", 1)[1], "text": text, "cat": cat, "layer": "fact",
            "i0": i0, "R": R, "S": 7.0, "age_days": 10.0, "frozen": frozen, "exempt": False,
            "vis": vis, "entities": list(entities), "session": None, "source": "auto"}


def _snap(*memories):
    return {"source": "real", "memories": list(memories), "entities": [], "conflicts": [], "relations": []}


def test_components_sum_equals_total_score():
    snap = _snap(
        _mem("ltm:a", "小满喜欢吃辣", entities=["小满", "辣"]),
        _mem("ltm:b", "小满不吃香菜", entities=["小满", "香菜"]),
        _mem("ltm:c", "那天下大雨小满没带伞", cat="event", entities=["小满", "下雨"]),
    )
    result = recall_model.score_query(snap, "小满 喜欢 辣 香菜 下雨")
    assert result["hits"]
    for hit in result["hits"]:
        assert round(sum(hit["components"].values()), 4) == hit["score"]


def test_sem_zero_and_flagged_when_vector_not_configured():
    snap = _snap(_mem("ltm:a", "小满喜欢吃辣", entities=["小满", "辣"]))
    result = recall_model.score_query(snap, "小满 喜欢 辣")
    assert result["sem_configured"] is False
    for hit in result["hits"]:
        assert hit["components"]["sem"] == 0.0


def test_sem_channel_active_with_vector_scorer():
    snap = _snap(_mem("ltm:a", "小满喜欢吃辣", entities=["小满", "辣"]))
    result = recall_model.score_query(snap, "小满 喜欢 辣", vector_scorer=lambda q, m: 0.9)
    assert result["sem_configured"] is True
    assert any(hit["components"]["sem"] > 0.0 for hit in result["hits"])


def test_frozen_memories_never_surface():
    hot = _mem("ltm:frozen", "小满特别喜欢吃辣吃辣吃辣", entities=["小满", "辣"], frozen=True)
    live = _mem("ltm:live", "小满喜欢辣", entities=["小满", "辣"])
    snap = _snap(hot, live)
    result = recall_model.score_query(snap, "小满 喜欢 辣")
    refs = {hit["ref"] for hit in result["hits"]}
    assert "ltm:frozen" not in refs
    assert "ltm:live" in refs
    # 冻结条目连候选池都不进（candidates 只数非冻结）。
    assert result["candidates"] == 1


def test_intent_bonus_applied_to_matching_category():
    snap = _snap(_mem("ltm:a", "小满喜欢吃什么", cat="fact", entities=["小满"]),
                 _mem("ltm:b", "那天和小满吃火锅", cat="event", entities=["小满", "火锅"]))
    result = recall_model.score_query(snap, "小满喜欢吃什么")
    assert result["intent_kind"] == "fact"
    fact_hits = [h for h in result["hits"] if h["memory"]["cat"] == "fact"]
    assert fact_hits
    for hit in fact_hits:
        assert hit["components"]["intent"] == pytest.approx(0.05)


def test_bigram_dedup_collapses_near_identical():
    a = _mem("ltm:a", "小满喜欢吃辣", i0=0.9, R=0.95, entities=["小满", "辣"])
    b = _mem("ltm:b", "小满喜欢吃辣的", i0=0.5, R=0.8, entities=["小满", "辣"])
    snap = _snap(a, b)
    result = recall_model.score_query(snap, "小满 喜欢 辣")
    refs = {hit["ref"] for hit in result["hits"]}
    assert "ltm:a" in refs
    assert "ltm:b" not in refs  # 与 a 的 bigram 重叠 ≥0.82，被去重


def test_private_and_group_thresholds():
    snap = _snap(_mem("ltm:a", "小满喜欢辣", vis="group", entities=["小满", "辣"]),
                 _mem("ltm:b", "小满爱香菜", vis="group", entities=["小满", "香菜"]))
    private = recall_model.score_query(snap, "小满 辣 香菜", session_type="private")
    assert private["k"] == 3 and private["min_score"] == pytest.approx(0.30)
    # 私聊池不含 group 可见条目。
    assert private["candidates"] == 0

    group = recall_model.score_query(snap, "小满 辣 香菜", session_type="group")
    assert group["k"] == 1 and group["min_score"] == pytest.approx(0.45)
    assert len(group["hits"]) <= 1


def test_phases_plan_has_six_stages():
    snap = _snap(_mem("ltm:a", "小满喜欢辣", entities=["小满", "辣"]))
    result = recall_model.score_query(snap, "小满 辣")
    keys = [phase["key"] for phase in result["phases"]]
    assert keys == ["query", "kw", "sem", "graph", "score", "inject"]


def test_empty_query_returns_no_hits():
    snap = _snap(_mem("ltm:a", "小满喜欢辣", entities=["小满"]))
    result = recall_model.score_query(snap, "   ")
    assert result["hits"] == []
    assert result["candidates"] == 0


def test_example_snapshot_recall_runs_end_to_end():
    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    result = recall_model.score_query(snap, "小满 火锅 辣 香菜")
    # 示例数据量大、非冻结、私聊可见：kw 路有名次归一分，命中卡分量求和一致。
    assert result["candidates"] > 0
    for hit in result["hits"]:
        assert round(sum(hit["components"].values()), 4) == hit["score"]
    assert len(result["hits"]) <= result["k"]
