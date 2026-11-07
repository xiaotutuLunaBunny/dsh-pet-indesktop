# -*- coding: utf-8 -*-
"""神经图谱（实体 / 关系）——对齐源 ``sidecars/memory-rag`` 的 ``l2`` + ``recall.associate``。

节点是 :mod:`pet.brain.distill` 从话题摘要里抽出的**实体**（人 / 地点 / 事物），
边是实体之间的三元组关系。图谱提供检索的两路：

- :meth:`EntityGraph.recall`（"按摘要找"）：给定查询里出现的实体，返回**共享这些
  实体**的记忆编号（条目 id / 话题块 key），按 Σ ln(1 + N / df) 打分——越稀有的
  共现实体贡献越大（与源 ``recall.score_linked`` 同一套打分，只数本库）；
- :meth:`EntityGraph.associate`（"顺实体走一步"）：从种子实体沿关系边**只走一跳**，
  找挂在"邻居实体"上的其它记忆，用于"忽然想起"的联想链。

存储用一张本地 SQLite（``brain/graph.db``）：``carries(node, entity)`` 多对多 +
``edges(a, rel, b)``。"随摘要删除"即 :meth:`EntityGraph.remove_node` 删掉那个编号
承载的全部共现（实体本身留着，别的摘要还可能用）。

无 Qt、无网络；纯计算 + 本地 SQLite。
"""
from __future__ import annotations

import hashlib
import logging
import math
import sqlite3
from pathlib import Path
from typing import Iterable, Sequence

log = logging.getLogger(__name__)

#: 每一路 / 每次联想默认返回条数上限（对齐源 ``ROUTE_TOP`` 量级）。
DEFAULT_TOP_K = 20


# ---------------------------------------------------------------- 编号约定（单一真相）
def entity_node(name: object) -> str:
    """实体节点编号：``ent:`` + 名称 sha1 前 12 位。

    中文实体名不匹配脑图编号校验的 ASCII 规则，所以统一用哈希做稳定 id（同一名称
    跨模块得到同一编号）。:mod:`pet.brain.distill` 与本模块共用它，避免两处口径漂移。
    """
    text = str(name or "").strip()
    return "ent:" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def chunk_node(key: object) -> str:
    """话题块节点编号。"""
    return f"chunk:{key}"


def summary_node(key: object) -> str:
    """摘要节点编号。"""
    return f"sum:{key}"


def _normalized_names(names: Iterable[object]) -> list[str]:
    """实体名去空、去重、保序（图谱内部的实体标识用原文，不做大小写折叠）。"""
    out: list[str] = []
    seen: set[str] = set()
    for raw in names or ():
        name = str(raw or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


# ---------------------------------------------------------------- 图谱存储
class EntityGraph:
    """实体关系图谱：本地 SQLite 存共现与边，提供 recall / associate 两路。"""

    def __init__(self, db_path) -> None:
        self._path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path))
        conn.execute("CREATE TABLE IF NOT EXISTS carries ("
                     "node TEXT NOT NULL, entity TEXT NOT NULL, "
                     "PRIMARY KEY (node, entity))")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_carries_entity ON carries(entity)")
        conn.execute("CREATE TABLE IF NOT EXISTS edges ("
                     "a TEXT NOT NULL, rel TEXT NOT NULL, b TEXT NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_a ON edges(a)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_b ON edges(b)")
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ------------------------------------------------------------ 写
    def link(self, node_id: object, entities: Sequence[object]) -> int:
        """记录"某记忆编号承载了这些实体"；返回新增共现条数。重复共现不重复计。"""
        node = str(node_id or "").strip()
        names = _normalized_names(entities)
        if not node or not names:
            return 0
        conn = self._connect()
        added = 0
        for name in names:
            cur = conn.execute("INSERT OR IGNORE INTO carries(node, entity) VALUES(?,?)", (node, name))
            added += cur.rowcount
        conn.commit()
        return added

    def add_relation(self, a: object, rel: object, b: object) -> None:
        """记一条实体间关系（``a -rel-> b``）；只存不重复的三元组。"""
        a_name, b_name = str(a or "").strip(), str(b or "").strip()
        relation = str(rel or "").strip()
        if not a_name or not b_name or not relation:
            return
        conn = self._connect()
        exists = conn.execute(
            "SELECT 1 FROM edges WHERE a=? AND rel=? AND b=? LIMIT 1",
            (a_name, relation, b_name)).fetchone()
        if exists is None:
            conn.execute("INSERT INTO edges(a, rel, b) VALUES(?,?,?)", (a_name, relation, b_name))
            conn.commit()

    def remove_node(self, node_id: object) -> int:
        """删掉某记忆编号承载的全部共现（"随摘要删除"）；返回删除条数。边保留。"""
        node = str(node_id or "").strip()
        if not node:
            return 0
        conn = self._connect()
        cur = conn.execute("DELETE FROM carries WHERE node=?", (node,))
        conn.commit()
        return cur.rowcount

    def clear(self) -> None:
        conn = self._connect()
        conn.execute("DELETE FROM carries")
        conn.execute("DELETE FROM edges")
        conn.commit()

    # ------------------------------------------------------------ 读 / 统计
    def nodes_total(self) -> int:
        """库中记忆编号（节点）总数 N——打分分母，只数本库。"""
        conn = self._connect()
        row = conn.execute("SELECT COUNT(DISTINCT node) FROM carries").fetchone()
        return int(row[0]) if row else 0

    def entity_df(self, names: Sequence[object]) -> dict[str, int]:
        """每个实体被多少记忆编号承载（df，document frequency）。"""
        wanted = _normalized_names(names)
        if not wanted:
            return {}
        conn = self._connect()
        out: dict[str, int] = {}
        for name in wanted:
            row = conn.execute(
                "SELECT COUNT(DISTINCT node) FROM carries WHERE entity=?", (name,)).fetchone()
            out[name] = int(row[0]) if row else 0
        return out

    def nodes_for_entities(self, names: Sequence[object]) -> dict[str, list[str]]:
        """``实体 → 承载它的节点列表``。"""
        conn = self._connect()
        out: dict[str, list[str]] = {}
        for name in _normalized_names(names):
            rows = conn.execute(
                "SELECT node FROM carries WHERE entity=? ORDER BY node", (name,)).fetchall()
            out[name] = [str(r[0]) for r in rows]
        return out

    def neighbor_entities(self, seeds: Sequence[object]) -> dict[str, list[str]]:
        """``种子实体 → 沿一条边一跳可达的邻居实体``（双向）。"""
        conn = self._connect()
        out: dict[str, list[str]] = {}
        for seed in _normalized_names(seeds):
            rows = conn.execute(
                "SELECT b FROM edges WHERE a=? UNION SELECT a FROM edges WHERE b=?",
                (seed, seed)).fetchall()
            out[seed] = [str(r[0]) for r in rows]
        return out

    # ------------------------------------------------------------ 打分
    def _score_linked(self, linked: dict[str, list[str]], n_total: int,
                      df: dict[str, int]) -> dict[str, float]:
        """Σ 共享实体的 idf，``idf = ln(1 + N / df)``（N、df 都只数本库）。"""
        if not linked or n_total <= 0:
            return {}
        scores: dict[str, float] = {}
        for node, entities in linked.items():
            s = 0.0
            for name in entities:
                count = int(df.get(name, 0))
                if count > 0:
                    s += math.log(1.0 + n_total / count)
            if s > 0:
                scores[node] = s
        return scores

    def recall(
        self,
        seed_entities: Sequence[object],
        *,
        exclude_ids: Sequence[object] = (),
        top_k: int = DEFAULT_TOP_K,
    ) -> list[tuple[str, float]]:
        """按摘要找：返回与种子实体共享实体的节点，按 idf 求和降序 ``[(node, score)]``。"""
        seeds = set(_normalized_names(seed_entities))
        if not seeds:
            return []
        exclude = {str(x) for x in exclude_ids or ()}
        by_entity = self.nodes_for_entities(sorted(seeds))
        linked: dict[str, list[str]] = {}
        for name, nodes in by_entity.items():
            for node in nodes:
                if node in exclude:
                    continue
                linked.setdefault(node, []).append(name)
        n_total = self.nodes_total()
        df = self.entity_df(sorted(seeds))
        scores = self._score_linked(linked, n_total, df)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return ranked[: max(0, int(top_k))]

    def associate(
        self,
        seed_entities: Sequence[object],
        *,
        exclude_ids: Sequence[object] = (),
        top_k: int = DEFAULT_TOP_K,
    ) -> list[tuple[str, float, list[str]]]:
        """顺实体走一步：一跳外的邻居实体所承载的节点 ``[(node, score, via)]``。

        只走一跳；``via`` 是把它带出来的邻居实体名（用于脑图 / "忽然想起" 展示路径）。
        种子实体自身承载的节点被排除（那还是"同一件事"，不算联想）。
        """
        seeds = set(_normalized_names(seed_entities))
        if not seeds:
            return []
        exclude = {str(x) for x in exclude_ids or ()} | set(
            node for nodes in self.nodes_for_entities(sorted(seeds)).values() for node in nodes)
        neighbors = {name for lst in self.neighbor_entities(sorted(seeds)).values() for name in lst}
        neighbors -= seeds
        if not neighbors:
            return []
        by_entity = self.nodes_for_entities(sorted(neighbors))
        linked: dict[str, list[str]] = {}
        for name, nodes in by_entity.items():
            for node in nodes:
                if node in exclude:
                    continue
                linked.setdefault(node, []).append(name)
        n_total = self.nodes_total()
        df = self.entity_df(sorted(neighbors))
        scores = self._score_linked(linked, n_total, df)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        out = [(node, score, sorted(linked[node])[:3]) for node, score in ranked[: max(0, int(top_k))]]
        return out


def build_from_chunks(graph: EntityGraph, chunks: dict[str, dict]) -> int:
    """把 :mod:`pet.brain.distill` 的话题块存储（``{key: {entities, relations}}``）灌进图谱。

    ``graph.link`` 用 ``chunk_node(key)`` 作编号，摘要被删除时按同一编号
    ``remove_node`` 即可级联清掉它的共现。返回链接的块数。纯本地，不发请求。
    """
    linked = 0
    for key, row in (chunks or {}).items():
        if not isinstance(row, dict):
            continue
        entities = row.get("entities") or []
        if entities and graph.link(chunk_node(key), entities):
            linked += 1
        for relation in row.get("relations") or []:
            if isinstance(relation, (list, tuple)) and len(relation) == 3:
                graph.add_relation(relation[0], relation[1], relation[2])
    return linked


__all__ = [
    "EntityGraph",
    "associate",
    "build_from_chunks",
    "chunk_node",
    "entity_node",
    "summary_node",
]


# 便捷模块级别名（消费方常按 ``graph.recall`` / ``graph.associate`` 引用实例方法）。
def recall(graph: EntityGraph, seed_entities: Sequence[object], **kwargs) -> list[tuple[str, float]]:
    """模块级包装：等价于 :meth:`EntityGraph.recall`。"""
    return graph.recall(seed_entities, **kwargs)


def associate(graph: EntityGraph, seed_entities: Sequence[object], **kwargs) -> list:
    """模块级包装：等价于 :meth:`EntityGraph.associate`。"""
    return graph.associate(seed_entities, **kwargs)
