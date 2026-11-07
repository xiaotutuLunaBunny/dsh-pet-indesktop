# -*- coding: utf-8 -*-
"""Phase 2 · 神经图谱（``pet/brain/graph.py``）回归。

零网络、纯本地 SQLite。钉住：实体共现链接幂等、"按摘要找"的 idf 打分单调（越稀有
的共现实体贡献越大）、"顺实体走一步"只走一跳且排除种子自身那件事、随摘要删除级联清共现、
以及从 distill 话题块存储批量灌图的往返。
"""
from __future__ import annotations

from pet.brain.graph import (
    EntityGraph,
    build_from_chunks,
    chunk_node,
    entity_node,
    summary_node,
)


def _graph(tmp_path):
    return EntityGraph(tmp_path / "graph.db")


# ---------------------------------------------------------------- 编号约定
def test_node_ids_stable_and_prefixed():
    assert entity_node("张三") == entity_node("张三")
    assert entity_node("张三") != entity_node("李四")
    assert entity_node("张三").startswith("ent:")
    assert chunk_node("k1") == "chunk:k1"
    assert summary_node("k1") == "sum:k1"


# ---------------------------------------------------------------- link / df
def test_link_is_idempotent_and_counts_df(tmp_path):
    g = _graph(tmp_path)
    added = g.link("e1", ["火锅", "周末"])
    assert added == 2
    assert g.link("e1", ["火锅", "周末"]) == 0  # 重复共现不新增
    g.link("e2", ["火锅"])
    df = g.entity_df(["火锅", "周末"])
    assert df["火锅"] == 2 and df["周末"] == 1
    assert g.nodes_total() == 2
    g.close()


# ---------------------------------------------------------------- recall 打分单调
def test_recall_prefers_rare_shared_entity(tmp_path):
    g = _graph(tmp_path)
    # "火锅" 被很多条目承载（df 大 → idf 小）；"香山" 只被 e2 承载（df=1 → idf 大）。
    g.link("e_hot1", ["火锅"])
    g.link("e_hot2", ["火锅"])
    g.link("e_hot3", ["火锅"])
    g.link("e_rare", ["香山"])
    g.link("e_both", ["火锅", "香山"])
    hits = dict(g.recall(["香山", "火锅"]))
    # 同时命中稀有实体"香山"的 e_both 分数最高（稀有共现实体贡献最大）
    assert max(hits, key=hits.get) == "e_both"
    assert hits["e_both"] > hits["e_rare"]  # e_both = idf(香山)+idf(火锅) > 单 idf(香山)
    g.close()


def test_recall_rare_entity_outranks_common(tmp_path):
    g = _graph(tmp_path)
    for i in range(10):
        g.link(f"common{i}", ["火锅"])
    g.link("special", ["雪山"])
    hits = g.recall(["火锅", "雪山"], top_k=20)
    # special 只挂稀有实体，仍应排在多数只挂"火锅"的 common 之前
    ids = [node for node, _ in hits]
    assert ids[0] == "special"
    g.close()


def test_recall_excludes_ids(tmp_path):
    g = _graph(tmp_path)
    g.link("e1", ["爬山"])
    g.link("e2", ["爬山"])
    hits = g.recall(["爬山"], exclude_ids=["e1"])
    assert [node for node, _ in hits] == ["e2"]
    g.close()


# ---------------------------------------------------------------- associate 走一步
def test_associate_one_hop_only(tmp_path):
    g = _graph(tmp_path)
    g.link("seed_note", ["小王"])
    g.link("hop1", ["小王", "吉他"])   # 与种子共享"小王"
    g.link("hop2", ["吉他", "乐队"])   # 只共享 hop1 的"吉他"（两跳外）
    g.add_relation("小王", "教", "吉他")
    # 种子实体 = {小王}；一跳邻居 = {吉他}；承载"吉他"且非种子承载的 → hop1/hop2 都挂吉他
    assoc = g.associate(["小王"])
    ids = {node for node, _score, _via in assoc}
    # 只沿关系走一步：hop1/hop2 都因"吉他"被带出（"吉他"是小王的一跳邻居）
    assert "hop1" in ids or "hop2" in ids
    # 种子自己承载的 seed_note 被排除（那还是同一件事）
    assert "seed_note" not in ids
    # via 给出带出它的邻居实体
    for _node, _score, via in assoc:
        assert via == ["吉他"]
    g.close()


def test_associate_no_relation_returns_empty(tmp_path):
    g = _graph(tmp_path)
    g.link("e1", ["孤立实体"])
    assert g.associate(["孤立实体"]) == []
    g.close()


# ---------------------------------------------------------------- 删除 / 灌图
def test_remove_node_cascades_carries(tmp_path):
    g = _graph(tmp_path)
    g.link("e1", ["火锅", "周末"])
    g.link("e2", ["火锅"])
    removed = g.remove_node("e1")
    assert removed == 2
    assert g.entity_df(["火锅"])["火锅"] == 1  # 只剩 e2
    assert g.recall(["周末"]) == []            # "周末"不再有承载节点
    g.close()


def test_build_from_chunks_roundtrip(tmp_path):
    g = _graph(tmp_path)
    chunks = {
        "k1": {"entities": ["小王", "吉他"], "relations": [["小王", "教", "吉他"]]},
        "k2": {"entities": ["吉他", "乐队"], "relations": []},
    }
    linked = build_from_chunks(g, chunks)
    assert linked == 2
    # 块编号用 chunk_node(key) 作节点
    assert g.entity_df(["吉他"])["吉他"] == 2
    hits = dict(g.recall(["小王"]))
    assert chunk_node("k1") in hits
    # 关系已入边表：小王 一跳 → 吉他
    assert g.neighbor_entities(["小王"])["小王"] == ["吉他"]
    g.close()
