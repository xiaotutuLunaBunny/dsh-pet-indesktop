# -*- coding: utf-8 -*-
"""Phase 1 · 布局内核 ``pet/brain/map_layout.py`` 的确定性与结构回归。

无 Qt、离线：断言固定种子两次布局逐点一致、13 区都建 hub、graph 有实体球、
ltm 按类分扇区成格点、示例回退分支可布局。**纯函数、可复现。**
"""
from __future__ import annotations

from pet.brain import map_examples, map_layout
from pet.brain.constants import REGION_IDS


def _example_snapshot():
    snap = map_examples.build_example_snapshot()
    from pet.brain import map_snapshot
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    return snap


def test_layout_deterministic_same_snapshot():
    snap = _example_snapshot()
    a = map_layout.build_layout(snap)
    b = map_layout.build_layout(snap)
    assert a["stats"]["nodes"] == b["stats"]["nodes"]
    assert len(a["edges"]) == len(b["edges"])
    for na, nb in zip(a["nodes"], b["nodes"]):
        assert na["i"] == nb["i"]
        assert round(na["x"], 6) == round(nb["x"], 6)
        assert round(na["y"], 6) == round(nb["y"], 6)
        assert round(na["z"], 6) == round(nb["z"], 6)
        assert na["type"] == nb["type"]


def test_layout_builds_hub_for_every_region():
    snap = _example_snapshot()
    layout = map_layout.build_layout(snap)
    hubs = layout["regions"]["hub"]
    assert set(hubs) == set(REGION_IDS)
    for rid, hub_idx in hubs.items():
        node = layout["nodes"][hub_idx]
        assert node["type"] == "hub"
        assert node["region"] == rid


def test_layout_has_graph_entity_balls():
    snap = _example_snapshot()
    layout = map_layout.build_layout(snap)
    ent_nodes = [n for n in layout["nodes"] if n["type"] == "ent"]
    assert ent_nodes, "示例应有实体球节点"
    assert all(n["region"] == "graph" for n in ent_nodes)
    # 实体大小随关联记忆数单调（越大越活跃）。
    sizes = sorted({n["size"] for n in ent_nodes})
    assert len(sizes) >= 2


def test_layout_ltm_grouped_by_category_lattice():
    snap = _example_snapshot()
    layout = map_layout.build_layout(snap)
    mem_nodes = [n for n in layout["nodes"] if n["type"] == "mem"]
    kind_nodes = [n for n in layout["nodes"] if n["type"] == "kind"]
    assert mem_nodes
    cats = {n["mem"]["cat"] for n in mem_nodes}
    assert cats <= set(map_layout.CAT_ORDER)
    # 每个出现过的类别都建了扇区标签节点。
    assert {k["kind"] for k in kind_nodes} == cats
    # 冻结的记忆 alpha 低（淡出），活跃的高。
    frozen = [n for n in mem_nodes if n["mem"].get("frozen")]
    for n in frozen:
        assert n["alpha"] < 0.6
    for n in mem_nodes:
        if not n["mem"].get("frozen"):
            assert n["alpha"] > 0.9


def test_layout_edges_are_indexed_pairs():
    snap = _example_snapshot()
    layout = map_layout.build_layout(snap)
    n = len(layout["nodes"])
    for e in layout["edges"]:
        assert 0 <= e["a"] < n and 0 <= e["b"] < n and e["a"] != e["b"]
    kinds = {e["kind"] for e in layout["edges"]}
    assert "intra" in kinds and "flow" in kinds


def test_empty_graph_only_snapshot_still_layouts():
    # 只有记忆、无实体的 snapshot 也能布局（graph 区仅 hub+功能卡）。
    snap = {"source": "real", "memories": [], "entities": [], "relations": [], "conflicts": []}
    layout = map_layout.build_layout(snap)
    assert set(layout["regions"]["hub"]) == set(REGION_IDS)
    assert [n for n in layout["nodes"] if n["type"] == "ent"] == []
