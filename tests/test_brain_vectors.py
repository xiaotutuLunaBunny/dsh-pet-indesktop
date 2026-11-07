# -*- coding: utf-8 -*-
"""Phase 2 · 轻量向量检索（``pet/brain/vectors.py``）回归。

零网络：embedding 用注入的假 embedder。钉住：numpy 余弦正确性、SQLite 存取往返、
换维度/口径不符的旧向量被隔离、以及"未配置 / embedding 抛错即降级"（search 返回空、
index 返回 False、绝不影响主逻辑）。
"""
from __future__ import annotations

import numpy as np
import pytest

from pet.brain import vectors as V


class _FakeEmbedder:
    """把文本前两个字符映射到一个确定向量的假 embedder（零网络、可复现）。"""

    def __init__(self, dim=3) -> None:
        self.dim = dim
        self.calls = 0

    def _vec(self, text: str) -> list[float]:
        seed = sum(ord(ch) for ch in str(text)) or 1
        # 首个分量恒 >0 → 范数非零，余弦不会因零向量而退化（确定性、非退化）。
        return [float(seed), float((seed * 3) % 97), float((seed * 7) % 89)]

    def embed_docs(self, texts):
        self.calls += 1
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        self.calls += 1
        return self._vec(text)


class _BoomEmbedder:
    dim = 3

    def embed_docs(self, texts):
        raise V.EmbeddingUnavailable("网络断了")

    def embed_query(self, text):
        raise V.EmbeddingUnavailable("网络断了")


# ---------------------------------------------------------------- 纯计算
def test_l2_normalize_unit_rows_and_zero_guard():
    out = V.l2_normalize([[3.0, 4.0], [0.0, 0.0]])
    assert out.shape == (2, 2)
    assert float(np.linalg.norm(out[0])) == pytest.approx(1.0)
    assert list(out[1]) == pytest.approx([0.0, 0.0])  # 零向量不产生 nan


def test_cosine_sims_matches_manual():
    sims = V.cosine_sims([1.0, 0.0], [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])
    assert sims[0] == pytest.approx(1.0)
    assert sims[1] == pytest.approx(0.0, abs=1e-6)
    assert sims[2] == pytest.approx(1.0 / np.sqrt(2.0))


def test_cosine_sims_dim_mismatch_returns_empty():
    assert list(V.cosine_sims([1.0, 2.0], [[1.0, 2.0, 3.0]])) == []


# ---------------------------------------------------------------- 端点规范化
def test_normalize_embeddings_endpoint_variants():
    assert V.normalize_embeddings_endpoint("https://api.x.com") == "https://api.x.com/v1/embeddings"
    assert V.normalize_embeddings_endpoint("https://api.x.com/v1") == "https://api.x.com/v1/embeddings"
    assert V.normalize_embeddings_endpoint("https://api.x.com/v1/embeddings") == "https://api.x.com/v1/embeddings"


# ---------------------------------------------------------------- VectorStore
def test_store_roundtrip_and_query_order(tmp_path):
    store = V.VectorStore(tmp_path / "v.db")
    store.upsert("a", [1.0, 0.0, 0.0])
    store.upsert("b", [0.0, 1.0, 0.0])
    store.upsert("c", [0.9, 0.1, 0.0])
    assert store.count() == 3
    hits = store.query([1.0, 0.0, 0.0], top_k=3)
    ids = [node for node, _ in hits]
    # 与查询方向越近越靠前；与查询正交（余弦 0）的 b 被排除（只返回正相关）
    assert ids == ["a", "c"]
    assert hits[0][1] == pytest.approx(1.0)
    store.close()


def test_store_upsert_is_idempotent(tmp_path):
    store = V.VectorStore(tmp_path / "v.db")
    store.upsert("a", [1.0, 0.0])
    store.upsert("a", [0.0, 1.0])  # 覆盖同一编号，不新增行
    assert store.count() == 1
    hits = store.query([0.0, 1.0])
    assert hits and hits[0][0] == "a"
    store.close()


def test_store_ignores_dim_mismatch(tmp_path):
    store = V.VectorStore(tmp_path / "v.db")
    store.upsert("old", [1.0, 0.0, 0.0, 0.0])  # 旧模型 4 维
    store.upsert("new", [1.0, 0.0, 0.0])       # 现口径 3 维
    hits = store.query([1.0, 0.0, 0.0], top_k=5)  # 查询 3 维 → 4 维旧向量被隔离
    assert [node for node, _ in hits] == ["new"]
    store.close()


def test_store_remove_and_clear(tmp_path):
    store = V.VectorStore(tmp_path / "v.db")
    store.upsert("a", [1.0, 0.0])
    store.upsert("b", [0.0, 1.0])
    store.remove("a")
    assert store.count() == 1
    store.clear()
    assert store.count() == 0
    store.close()


# ---------------------------------------------------------------- VectorIndex 降级
def test_index_none_embedder_is_unavailable(tmp_path):
    index = V.VectorIndex(V.VectorStore(tmp_path / "v.db"), embedder=None)
    assert index.available is False
    assert index.index("a", "内容") is False
    assert index.search("查询") == []


def test_index_null_embedder_is_unavailable(tmp_path):
    index = V.VectorIndex(V.VectorStore(tmp_path / "v.db"), embedder=V.NullEmbedder())
    assert index.available is False
    assert index.search("查询") == []


def test_index_and_search_roundtrip(tmp_path):
    embedder = _FakeEmbedder()
    index = V.VectorIndex(V.VectorStore(tmp_path / "v.db"), embedder=embedder)
    assert index.available is True
    assert index.index("a", "我喜欢吃辣的东西") is True
    assert index.index("b", "周末去爬山看红叶") is True
    hits = index.search("辣的火锅好吃吗", top_k=2)
    assert hits and hits[0][0] in {"a", "b"}
    assert 0.0 < hits[0][1] <= 1.0


def test_search_empty_query_returns_empty(tmp_path):
    index = V.VectorIndex(V.VectorStore(tmp_path / "v.db"), embedder=_FakeEmbedder())
    assert index.search("   ") == []


def test_embedder_error_degrades_without_raising(tmp_path):
    warnings: list[str] = []
    index = V.VectorIndex(
        V.VectorStore(tmp_path / "v.db"), embedder=_BoomEmbedder(),
        log_fn=warnings.append)
    # 索引失败：返回 False，不抛
    assert index.index("a", "内容") is False
    # 检索失败：返回空列表（调用方据此退回关键词路），不抛
    assert index.search("查询") == []
    # 只告警一次（_warn_once 语义）
    assert len(warnings) == 1
