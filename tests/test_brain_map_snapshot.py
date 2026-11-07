# -*- coding: utf-8 -*-
"""Phase 1 · 快照内核 ``pet/brain/map_snapshot.py`` 的只读枚举与回退回归。

无 Qt：注入 ``memory_loader`` 造真实条目、临时目录放 ``graph.db`` /
``memory-decay.json`` 验证只读枚举与代谢字段；空库回退示例；冻结态计数。
"""
from __future__ import annotations

import json
import sqlite3

from pet.brain import map_snapshot
from pet.brain.constants import REGION_IDS

NOW = 1_760_000_000_000.0  # 固定时刻，代谢可复现


def test_empty_db_falls_back_to_example(tmp_path):
    snap = map_snapshot.build_snapshot(config_dir=tmp_path, now_ms=NOW)
    assert snap["source"] == "example"
    assert snap["memories"]
    assert snap["entities"]
    # 回退后仍补齐了代谢字段。
    for m in snap["memories"]:
        assert "R" in m and "frozen" in m and "S" in m
    assert set(snap["region_counts"]) == set(REGION_IDS)


def test_real_entries_produce_real_snapshot(tmp_path):
    entries = [
        {"id": "e1", "text": "用户喜欢喝美式咖啡", "layer": "user", "source": "manual",
         "created_at": "2026-10-01T00:00:00", "updated_at": "2026-10-01T00:00:00", "hits": 5,
         "cat": "fact", "person": "", "keywords": ["咖啡"]},
        {"id": "e2", "text": "很久以前的旧事", "layer": "lesson", "source": "auto",
         "created_at": "2024-01-01T00:00:00", "updated_at": "2024-01-01T00:00:00", "hits": 0},
    ]
    snap = map_snapshot.build_snapshot(
        config_dir=tmp_path, now_ms=NOW,
        memory_loader=lambda character: entries)
    assert snap["source"] == "real"
    assert len(snap["memories"]) == 2
    by_id = {m["id"]: m for m in snap["memories"]}
    assert by_id["e1"]["i0"] == 0.7  # manual → 更高重要性
    assert by_id["e2"]["frozen"] is True  # 很旧且没人提 → 冻结
    assert set(snap["region_counts"]) == set(REGION_IDS)


def test_graph_db_read_only_enumeration(tmp_path):
    brain = tmp_path / "brain"
    brain.mkdir(parents=True)
    db = brain / "graph.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE carries (node TEXT NOT NULL, entity TEXT NOT NULL, PRIMARY KEY(node, entity))")
    conn.execute("CREATE TABLE edges (a TEXT NOT NULL, rel TEXT NOT NULL, b TEXT NOT NULL)")
    conn.executemany("INSERT INTO carries VALUES(?,?)", [("chunk:k1", "小满"), ("chunk:k1", "火锅"), ("chunk:k2", "小满")])
    conn.execute("INSERT INTO edges VALUES('小满','喜欢','火锅')")
    conn.commit()
    conn.close()

    carries, edges = map_snapshot._read_graph(db)
    assert carries["小满"] == ["chunk:k1", "chunk:k2"]
    assert edges == [{"sub": "小满", "pred": "喜欢", "obj": "火锅"}]
    assert db.is_file()  # 只读：不改写、不删除


def test_decay_units_used_for_stability(tmp_path):
    brain = tmp_path / "brain"
    brain.mkdir(parents=True)
    (brain / "memory-decay.json").write_text(json.dumps({
        "version": 1,
        "units": {"ltm:e1": {"S": 300.0, "D": 5.0, "last": NOW - 86_400_000, "reps": 3, "hard": 0}},
    }), encoding="utf-8")
    entries = [{"id": "e1", "text": "复习过很多次的事", "layer": "fact", "source": "auto",
                "created_at": "2025-01-01T00:00:00", "updated_at": "2025-01-01T00:00:00", "hits": 9}]
    snap = map_snapshot.build_snapshot(config_dir=tmp_path, now_ms=NOW,
                                       memory_loader=lambda character: entries)
    m = snap["memories"][0]
    assert m["S"] == 300.0  # 用了复习记录里的 S
    assert m["frozen"] is False  # S 很大、刚复习 → 不冻结


def test_snapshot_has_no_out_of_range_fields(tmp_path):
    snap = map_snapshot.build_snapshot(config_dir=tmp_path, now_ms=NOW)
    allowed_region = set(REGION_IDS)
    for rid in snap["region_counts"]:
        assert rid in allowed_region
    for m in snap["memories"]:
        assert m["ref"].startswith("ltm:")
