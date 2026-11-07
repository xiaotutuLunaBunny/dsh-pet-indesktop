# -*- coding: utf-8 -*-
"""检索演示的打分模型：把 HTML ``computeRecall`` 的五路加权**本地化**。

各路映射到本项目真实实现（不做假相似度）：

- **kw 关键词**：本地已有的 BM25 词法路 :func:`pet.chat.memory_recall.rank_entries`，
  再按名次归一（第 1 名 1 分、末名 0 分），沿用 HTML 权重 ×0.46；
- **sem 语义**：仅当传入 ``vector_scorer``（embedding 已配置且有向量）时算余弦，
  否则该路恒 0 并在结果里标注「未配置向量」——诚实降级，不编造假相似度；
- **graph 图谱**：命中记忆与种子实体（关键词前 5 的实体）的共享数 / 3，封顶 1；
- **imp 重要性** / **rec 新鲜度**：取自 snapshot 的 ``importance`` 与
  :func:`pet.brain.decay.retrievability`（``R``），权重 ×0.14 / ×0.11；
- **intent 意图**：问规则/喜好 → 事实 +0.05，问往事 → 事件 +0.05（沿用 HTML）。

门槛沿用 HTML：私聊 3 条 ≥0.30、群聊 1 条 ≥0.45；bigram 去重 ≥0.82；**冻结的记忆
不冒出**（本地代谢语义）。产出每条命中的六路分量与 6 阶段动画计划。**无 Qt。**
"""
from __future__ import annotations

from typing import Any, Callable

from . import map_examples
from .region_docs import RECALL_CHANNELS

#: 检索演示的阶段计划（画布逐阶段 spark/高亮，面板逐步点亮）。
RECALL_PHASES: tuple[dict[str, str], ...] = (
    {"key": "query", "name": "拼查询", "desc": "把这一轮的话切好关键词，准备好进中枢。"},
    {"key": "kw", "name": "关键词", "desc": "BM25 词法路打分：命中词的稀有度加权求和。"},
    {"key": "sem", "name": "语义", "desc": "向量余弦那一路；本地多数未配置向量，此路为 0。"},
    {"key": "graph", "name": "图谱", "desc": "顺种子实体找共享实体的邻居记忆（1 跳）。"},
    {"key": "score", "name": "打分", "desc": "五路加权 + 意图重排 + 去重 + 过门槛。"},
    {"key": "inject", "name": "注入", "desc": "过门槛的记忆交给表达层注入本轮。"},
)

#: 意图触发词（问事实/规则 vs 问往事）。
_FACT_INTENT = ("规则", "喜欢", "讨厌", "是不是", "会不会", "吃不吃", "习惯", "偏好")
_EVENT_INTENT = ("那天", "上次", "记得", "说好", "答应", "昨天", "之前", "上回")


def _rank_normalized_kw(query: str, memories: list[dict[str, Any]]) -> dict[str, float]:
    """用本地 BM25 路打分再按名次归一（第 1 名 1、末名 0）。

    snapshot 里的条目不带 ``created_at``/``updated_at``，而 ``rank_entries`` 内部会乘
    艾宾浩斯衰减：缺时间戳会被当成"距今 ~50 年"衰减到 0，整路清空、名次全丢。这里
    给每条补一个"当下"的时间戳把衰减归一为 1——kw 路只度量**纯词法相关度**，新鲜度
    另由 ``rec``（``R``）那一路负责，避免同一维度重复计分。
    """
    from datetime import datetime

    from pet.chat import memory_recall

    now_iso = datetime.now().astimezone().isoformat()
    entries = [{"id": m["ref"], "text": m.get("text", ""), "keywords": m.get("keywords"),
                "created_at": now_iso, "updated_at": now_iso}
               for m in memories]
    ranked = memory_recall.rank_entries(entries, query)
    if not ranked:
        return {}
    size = max(1, len(ranked) - 1)
    out: dict[str, float] = {}
    for rank, (_score, entry) in enumerate(ranked):
        out[str(entry["id"])] = max(0.0, 1.0 - rank / size)
    return out


def _detect_intent(query: str) -> str:
    fact = sum(1 for token in _FACT_INTENT if token in query)
    event = sum(1 for token in _EVENT_INTENT if token in query)
    if fact > event:
        return "fact"
    if event > fact:
        return "event"
    return "fact" if fact else ""


def score_query(
    snapshot: dict[str, Any],
    query: str,
    *,
    session_type: str = "private",
    vector_scorer: Callable[[str, dict[str, Any]], float | None] | None = None,
) -> dict[str, Any]:
    """对一份 snapshot 跑一次五路检索演示，返回命中与分量、阶段计划。"""
    query = str(query or "").strip()
    is_group = session_type == "group"
    k = 1 if is_group else 3
    min_score = 0.45 if is_group else 0.30
    allow = {"public", "group"} if is_group else {"public", "private"}

    # 候选：非冻结、过 visibility（群聊只看 group/public，私聊看 private/public）。
    pool = [m for m in snapshot.get("memories", []) if not m.get("frozen") and m.get("vis", "private") in allow]
    if not query or not pool:
        return {
            "query": query, "session_type": session_type, "k": k, "min_score": min_score,
            "hits": [], "candidates": 0, "seed_entities": [], "intent_kind": _detect_intent(query),
            "sem_configured": vector_scorer is not None, "phases": RECALL_PHASES,
            "channels": RECALL_CHANNELS, "by_source": {},
        }

    kw_map = _rank_normalized_kw(query, pool)
    sem_map: dict[str, float] = {}
    if vector_scorer is not None:
        for m in pool:
            try:
                value = vector_scorer(query, m)
            except Exception:  # noqa: BLE001 - 语义路失败只丢那一路
                value = None
            if value is not None:
                sem_map[str(m["ref"])] = max(0.0, min(0.95, float(value)))

    # 种子实体：关键词命中的前 5 条记忆的实体。
    kw_top = sorted(pool, key=lambda m: -kw_map.get(str(m["ref"]), 0.0))[:5]
    seed_entities: set[str] = set()
    for m in kw_top:
        for name in m.get("entities", []) or []:
            seed_entities.add(str(name))

    rows: list[dict[str, Any]] = []
    for m in pool:
        ref = str(m["ref"])
        s_kw = kw_map.get(ref, 0.0)
        s_sem = sem_map.get(ref, 0.0)
        s_imp = max(0.0, min(1.0, float(m.get("i0", 0.5) or 0.5)))
        s_rec = max(0.0, min(1.0, float(m.get("R", 1.0) if m.get("R") is not None else 1.0)))
        shared = sum(1 for name in (m.get("entities", []) or []) if str(name) in seed_entities)
        s_graph = min(1.0, shared / 3)
        comp = {
            "kw": round(RECALL_CHANNELS["kw"]["weight"] * s_kw, 4),
            "sem": round(RECALL_CHANNELS["sem"]["weight"] * s_sem, 4),
            "imp": round(RECALL_CHANNELS["imp"]["weight"] * s_imp, 4),
            "rec": round(RECALL_CHANNELS["rec"]["weight"] * s_rec, 4),
            "graph": round(RECALL_CHANNELS["graph"]["weight"] * s_graph, 4),
            "intent": 0.0,
        }
        score = comp["kw"] + comp["sem"] + comp["imp"] + comp["rec"] + comp["graph"]
        intent_kind = _detect_intent(query)
        if intent_kind and m.get("cat") == intent_kind:
            comp["intent"] = 0.05
            score += 0.05
        rows.append({"memory": m, "ref": ref, "text": m.get("text", ""),
                     "score": round(score, 4), "components": comp,
                     "raw": {"kw": s_kw, "sem": s_sem, "imp": s_imp, "rec": s_rec, "graph": s_graph}})

    rows.sort(key=lambda r: (-r["score"], r["ref"]))
    picked: list[dict[str, Any]] = []
    for r in rows:
        if any(map_examples.overlap_sim(r["text"], p["text"]) >= 0.82 for p in picked):
            continue
        picked.append(r)
        if len(picked) >= k:
            break
    for r in picked:
        r["below"] = r["score"] < min_score

    by_source: dict[str, int] = {}
    for m in pool:
        key = str(m.get("session") or m.get("source") or "其他")
        by_source[key] = by_source.get(key, 0) + 1

    return {
        "query": query, "session_type": session_type, "k": k, "min_score": min_score,
        "hits": picked, "candidates": len(rows),
        "seed_entities": sorted(seed_entities), "intent_kind": _detect_intent(query),
        "sem_configured": vector_scorer is not None, "phases": RECALL_PHASES,
        "channels": RECALL_CHANNELS, "by_source": by_source,
    }


__all__ = ["RECALL_CHANNELS", "RECALL_PHASES", "score_query"]
