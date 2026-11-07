# -*- coding: utf-8 -*-
"""脑图快照：把真实记忆数据读成 :mod:`pet.brain.map_examples` 同构的 snapshot。

**线程纪律**：脑图窗口开在 GUI 线程，绝不复用后台 worker 的 SQLite 连接。本模块
只在调用方（窗口）里现开**只读**句柄：

- ``graph.db``：``sqlite3`` 只读 URI 枚举 ``carries``（实体↔记忆编号）与 ``edges``；
- ``memory-decay.json``：直接 ``json.loads`` 读 ``units``（ID→``{S,D,last,reps}``），
  不经 :class:`pet.brain.decay.MemoryDecay`（那会 import Qt 且带写路径）；
- ``ChatMemory.load()``：走既有三层锁的纯读；
- ``bus.region_counts()``：今日各脑区事件计数。

每条记忆用 FSRS‑5 纯函数（:func:`pet.brain.decay.initial_stability` /
:func:`pet.brain.decay.retrievability`）现算 ``S / R / frozen / exempt``——**只冻结
不删除**（``frozen = R < 0.5 且非豁免``），与本地代谢语义一致。

**真实数据为空 → 回退** :func:`pet.brain.map_examples.build_example_snapshot`
（再补一遍 decay 字段），保证窗口永远有可视内容。**无 Qt。**
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import map_examples
from .decay import initial_stability, retrievability
from .ledger import cat_of, is_core, person_of
from .constants import REGION_IDS

log = logging.getLogger(__name__)

DAY_MS = 86_400_000
FREEZE_BELOW = 0.5
_CLOSED_STATUS = frozenset({"done", "closed", "resolved", "finished"})


# ---------------------------------------------------------------- 时间/代谢小工具
def _to_ms(value: object) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return moment.timestamp() * 1000.0


def _pending_open(entry: dict[str, Any], cat: str) -> bool:
    status = str(entry.get("status", "open") or "open").strip().lower()
    return cat == "pending" and status not in _CLOSED_STATUS


def decay_state(
    *,
    i0: float,
    cat: str,
    age_days: float,
    last_ms: float,
    now_ms: float,
    owner: bool = False,
    exempt: bool = False,
    unit: dict[str, Any] | None = None,
    intimacy: object = None,
) -> dict[str, float | bool]:
    """一条记忆当前的代谢态 ``{S, R, frozen, exempt, age_days}``（纯函数、无 IO）。

    ``unit`` 是 ``memory-decay.json`` 里这条的复习记录（有则用其 ``S``/``last``，
    无则按 :func:`initial_stability` 起点。冻结只由 ``R`` 决定，**无删除态**。
    """
    if unit and isinstance(unit.get("S"), (int, float)):
        s = float(unit["S"])
        if isinstance(unit.get("last"), (int, float)) and math.isfinite(unit["last"]):
            last_ms = float(unit["last"])
    else:
        meta = {"kind": "ltm", "cat": cat, "owner": owner, "intimacy": intimacy}
        s = initial_stability(meta)
    effective_age = max(0.0, (now_ms - last_ms) / DAY_MS) if last_ms else max(0.0, age_days)
    r = retrievability(effective_age, s)
    frozen = (not exempt) and r < FREEZE_BELOW
    return {
        "S": round(s, 4), "R": round(r, 4), "frozen": bool(frozen),
        "exempt": bool(exempt), "age_days": round(max(0.0, age_days), 2),
    }


# ---------------------------------------------------------------- 真实数据只读枚举
def _read_decay_units(decay_path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(Path(decay_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    units = raw.get("units") if isinstance(raw, dict) else None
    return units if isinstance(units, dict) else {}


def _read_graph(graph_path: Path) -> tuple[dict[str, list[str]], list[dict[str, str]]]:
    """只读枚举 ``graph.db``：返回 ``{entity: [node, ...]}`` 共现与 ``edges`` 关系。

    连接用 URI ``mode=ro``；文件不存在/坏库只回空，绝不写、绝不抛。
    """
    carries: dict[str, list[str]] = {}
    edges: list[dict[str, str]] = []
    if not Path(graph_path).is_file():
        return carries, edges
    uri = f"file:{Path(graph_path).as_posix()}?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        for node, entity in conn.execute("SELECT node, entity FROM carries"):
            carries.setdefault(str(entity), []).append(str(node))
        for a, rel, b in conn.execute("SELECT a, rel, b FROM edges"):
            edges.append({"sub": str(a), "pred": str(rel), "obj": str(b)})
    except sqlite3.Error:
        log.debug("[brain-map] graph.db 只读枚举失败", exc_info=True)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return carries, edges


def _memory_from_entry(
    entry: dict[str, Any],
    *,
    now_ms: float,
    units: dict[str, dict[str, Any]],
    entity_names: list[str],
) -> dict[str, Any]:
    """ChatMemory 条目 → snapshot memory（含代谢字段）。"""
    cat = cat_of(entry)
    created_ms = _to_ms(entry.get("created_at") or entry.get("updated_at")) or now_ms
    last_ms = _to_ms(entry.get("last_hit_at")) or created_ms
    age_days = max(0.0, (now_ms - created_ms) / DAY_MS)
    source = str(entry.get("source", "") or "").strip().lower()
    i0 = 0.7 if source == "manual" else 0.5
    if str(entry.get("layer", "")).strip().lower() == "lesson":
        i0 = min(0.9, i0 + 0.1)
    exempt = bool(is_core(entry)) or _pending_open(entry, cat)
    unit_id = f"ltm:{entry.get('id', '')}"
    state = decay_state(
        i0=i0, cat=cat, age_days=age_days, last_ms=last_ms, now_ms=now_ms,
        owner=(person_of(entry) == ""), exempt=exempt, unit=units.get(unit_id))
    persons = [name for name in entity_names if name and name in str(entry.get("text", ""))]
    return {
        "ref": unit_id, "id": str(entry.get("id", "")), "text": str(entry.get("text", "") or ""),
        "cat": cat, "layer": str(entry.get("layer", "") or "fact"),
        "person": person_of(entry), "i0": i0, "valence": 0.0,
        "frequent": int(entry.get("hits", 0) or 0) >= 3, "session": None,
        "vis": "private", "topic": None, "source": str(entry.get("source", "") or ""),
        "rel": None, "entities": persons, **state,
    }


# ---------------------------------------------------------------- 统一装配
def enrich_with_decay(snapshot: dict[str, Any], *, now_ms: float, units: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """给一份 snapshot（示例或真实）的每条 memory 补齐 ``S/R/frozen/age_days``。

    示例条目只有 ``i0/age_days/cat``，这里按同一 FSRS 纯函数派生未来可复现的代谢
    态，供 :mod:`pet.brain.time_model` 与详情/推演面板统一消费。
    """
    units = units or {}
    for m in snapshot.get("memories", []):
        unit_id = str(m.get("ref", ""))
        created_last = now_ms - float(m.get("age_days", 0) or 0) * DAY_MS
        exempt = bool(m.get("cat") == "pending") or bool(m.get("core"))
        state = decay_state(
            i0=float(m.get("i0", 0.5) or 0.5), cat=str(m.get("cat", "fact")),
            age_days=float(m.get("age_days", 0) or 0), last_ms=created_last, now_ms=now_ms,
            exempt=exempt, unit=units.get(unit_id))
        m.update(state)
    return snapshot


def build_snapshot(
    *,
    config_dir: Path | str,
    instance_id: str = "",
    character: str = "",
    bus: Any | None = None,
    is_active: Callable[[], bool] | None = None,
    memory_loader: Callable[[str], list[dict[str, Any]]] | None = None,
    now_ms: float | None = None,
) -> dict[str, Any]:
    """读真实记忆数据装配 snapshot；为空回退示例。

    参数都为可注入，便于离线单测（``memory_loader`` 直接给条目、``bus`` 给计数）。
    """
    import time as _time
    now = float(now_ms) if now_ms is not None else _time.time() * 1000.0
    config_dir = Path(config_dir)
    brain_dir = config_dir / "brain"

    # 记忆条目：注入的 loader 优先，否则 ChatMemory.load()（只读、按角色）。
    entries: list[dict[str, Any]] = []
    if memory_loader is not None:
        try:
            entries = list(memory_loader(character) or [])
        except Exception:  # noqa: BLE001 - 读失败当空，走回退
            log.debug("[brain-map] memory_loader 失败", exc_info=True)
            entries = []
    else:
        try:
            from ..chat.memory import ChatMemory, memory_path
            path = memory_path(config_dir, instance_id, character)
            entries = list(ChatMemory(path).load() or [])
        except Exception:  # noqa: BLE001 - 读失败当空，走回退
            log.debug("[brain-map] ChatMemory.load 失败", exc_info=True)
            entries = []

    units = _read_decay_units(brain_dir / "memory-decay.json")
    carries, edges = _read_graph(brain_dir / "graph.db")

    entity_names = sorted(carries)
    memories = [
        _memory_from_entry(entry, now_ms=now, units=units, entity_names=entity_names)
        for entry in entries
    ]

    region_counts: dict[str, int] = {rid: 0 for rid in REGION_IDS}
    if bus is not None:
        try:
            counts = bus.region_counts()
            if isinstance(counts, dict):
                for rid in REGION_IDS:
                    region_counts[rid] = int(counts.get(rid, 0) or 0)
        except Exception:  # noqa: BLE001
            log.debug("[brain-map] bus.region_counts 失败", exc_info=True)

    entities = [
        {"ref": map_examples.entity_node(name), "name": name, "type": "thing",
         "mem_refs": [node for node in nodes]}
        for name, nodes in carries.items()
    ]
    relations = [{"sub": e["sub"], "pred": e["pred"], "obj": e["obj"]} for e in edges]

    # 空库回退：既无记忆条目、又无实体 → 用示例（补 decay 后返回）。
    if not memories and not entities:
        snapshot = map_examples.build_example_snapshot(generated_at_ms=now)
        enrich_with_decay(snapshot, now_ms=now, units=units)
        snapshot["character"] = character
        return snapshot

    sessions: list[dict[str, Any]] = []
    if bus is not None:
        try:
            for event in bus.buffered_events():
                key = event.get("key")
                if isinstance(key, str) and key:
                    kind = "group" if key.startswith("group:") else "private"
                    sessions.append({"key": key, "name": key, "type": kind})
        except Exception:  # noqa: BLE001
            sessions = []
    deduped: dict[str, dict[str, Any]] = {}
    for s in sessions:
        deduped.setdefault(s["key"], s)

    memories.sort(key=lambda m: (-m["age_days"], m["ref"]))
    return {
        "source": "real",
        "character": character,
        "generated_at_ms": now,
        "region_counts": region_counts,
        "memories": memories,
        "entities": entities,
        "sessions": list(deduped.values()),
        "conflicts": [],
        "relations": relations,
    }


__all__ = [
    "build_snapshot",
    "decay_state",
    "enrich_with_decay",
]
