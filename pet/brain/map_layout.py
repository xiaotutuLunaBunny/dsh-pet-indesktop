# -*- coding: utf-8 -*-
"""脑图布局：把 snapshot 生成伪 3D 的节点 / 边模型（纯数据、可离线单测）。

逐式平移源 ``memory-brain-map.html`` 的节点与连线构造（hub / fn / neuron / ent /
mem / kind 六类节点，intra / lattice / me / rel / conflict / flow / flowhub 七类边），
但用**本地 13 脑区**的 3D 坐标（HTML 的 ``text/gov/emotion/expr/feedback`` 改名成
``input/decay/limbic/output/introspect``，其余八个 id 一致），并按本地账本五类
（``trait/fact/event/pending/note``）给长期记忆库分扇区。

固定种子 PRNG（:class:`pet.brain.map_examples.Rand`，种子 20261028）保证同一份
snapshot 两次布局的节点数与坐标逐点一致——测试据此断言确定性。**无 Qt。**
"""
from __future__ import annotations

import math
from typing import Any

from . import map_examples, region_docs
from .constants import FLOWS, REGION_IDS

TAU = math.pi * 2.0

#: 本地 13 脑区的 3D 中心 / 半径 / 神经元填充数（平移源 REGIONS 的 c/r/fill）。
REGION_3D: dict[str, dict[str, Any]] = {
    "input": {"c": (-230, -250, 90), "r": (80, 48, 60), "fill": 34},
    "vision": {"c": (-340, -120, -70), "r": (85, 72, 70), "fill": 48},
    "audio": {"c": (-445, 40, 60), "r": (55, 68, 55), "fill": 34},
    "working": {"c": (-300, 170, 130), "r": (70, 55, 55), "fill": 30},
    "hippo": {"c": (-95, -50, 70), "r": (72, 55, 60), "fill": 30},
    "graph": {"c": (-150, -130, -215), "r": (118, 100, 95), "fill": 0},
    "ltm": {"c": (40, 195, -10), "r": (255, 118, 175), "r2": (255, 118, 175), "fill": 0},
    "core": {"c": (30, -262, 0), "r": (92, 45, 70), "fill": 40},
    "decay": {"c": (330, 322, 120), "r": (72, 42, 55), "fill": 30},
    "limbic": {"c": (255, 95, 150), "r": (78, 55, 60), "fill": 44},
    "life": {"c": (390, 195, -110), "r": (72, 62, 60), "fill": 40},
    "output": {"c": (400, -70, 40), "r": (72, 70, 60), "fill": 40},
    "introspect": {"c": (270, -228, -120), "r": (66, 45, 55), "fill": 30},
}

#: 只读外壳椭球（平移源 SHELL）。
SHELL = {"rx": 560, "ry": 410, "rz": 390, "cy": 30}
#: 投影常量（平移源；画布侧真正使用见 map_view）。
PROJ_F = 1100.0
OFFX, OFFY = -20.0, 30.0

#: 账本五类 → 显示名 / 配色（长期记忆库分扇区）。
CAT_STYLE: dict[str, dict[str, str]] = {
    "trait": {"name": "性格", "en": "trait", "color": "#c49bff"},
    "fact": {"name": "事实", "en": "fact", "color": "#ffe066"},
    "event": {"name": "事件", "en": "event", "color": "#ff9a3c"},
    "pending": {"name": "约定", "en": "pending", "color": "#5cc8ff"},
    "note": {"name": "备注", "en": "note", "color": "#63e6a0"},
}
CAT_ORDER = ("event", "fact", "trait", "pending", "note")

#: 实体类型 → 配色（平移源 ETC）。
ENT_COLOR = {"person": "#c4fbff", "topic": "#5af2ff", "place": "#45b8ff", "thing": "#2fd2d8", "skill": "#63e6a0"}


def _fib(n: int, i: int) -> tuple[float, float, float]:
    """Fibonacci 球面均匀分布的第 ``i`` 个单位向量（平移源 ``fib``）。"""
    if n <= 0:
        return (0.0, 0.0, 0.0)
    y = 1 - 2 * (i + 0.5) / n
    r = math.sqrt(max(0.0, 1 - y * y))
    th = i * 2.399963229728653
    return (math.cos(th) * r, y, math.sin(th) * r)


def build_layout(snapshot: dict[str, Any], *, seed: int = 20261028) -> dict[str, Any]:
    """由 snapshot 生成 3D 节点 / 边模型。

    返回 ``{nodes, edges, regions, node_by_ref, adj, flows, shell, stats}``。节点
    带 ``(x, y, z)`` 目标位与 ``alpha``；画布侧据相机逐帧投影、弹性趋位。
    """
    rand = map_examples.Rand(seed)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    edge_keys: set[str] = set()
    region_nodes: dict[str, list[int]] = {rid: [] for rid in REGION_IDS}
    region_hub: dict[str, int] = {}
    node_by_ref: dict[str, int] = {}

    def add_node(node: dict[str, Any]) -> int:
        node["i"] = len(nodes)
        for axis in "xyz":
            node["t" + axis] = node[axis]
            node["d" + axis] = node[axis]
        node.setdefault("alpha", 1.0)
        node.setdefault("target_alpha", 1.0)
        node.setdefault("hl", 0.0)
        node.setdefault("hc", "#ffffff")
        nodes.append(node)
        region_nodes[node["region"]].append(node["i"])
        return node["i"]

    def link(a: int, b: int, kind: str, color: str | None = None) -> None:
        if a == b:
            return
        key = f"{min(a, b)}-{max(a, b)}"
        if key in edge_keys:
            return
        edge_keys.add(key)
        edges.append({"a": a, "b": b, "kind": kind, "color": color or nodes[a].get("color") or "#888888"})

    def nearest_links(indices: list[int], k: int, kind: str, color: str | None = None) -> None:
        for a in indices:
            na = nodes[a]
            dists = []
            for b in indices:
                if a == b:
                    continue
                nb = nodes[b]
                dx, dy, dz = na["x"] - nb["x"], na["y"] - nb["y"], na["z"] - nb["z"]
                dists.append((dx * dx + dy * dy + dz * dz, b))
            dists.sort(key=lambda item: item[0])
            for j in range(min(k, len(dists))):
                link(a, dists[j][1], kind, color)

    # ---- 常规脑区：hub + 功能卡 + 神经元填充 ----
    for rid in REGION_IDS:
        if rid in ("ltm", "graph"):
            continue
        geom = REGION_3D[rid]
        cx, cy, cz = geom["c"]
        rx, ry, rz = geom["r"]
        doc = region_docs.region_doc(rid)
        hub = add_node({"type": "hub", "region": rid, "name": doc["name"], "color": doc["color"],
                       "x": cx, "y": cy - ry * 0.12, "z": cz + rz * 0.2, "size": 6.5})
        region_hub[rid] = hub
        fns = doc["fns"]
        for i, fn in enumerate(fns):
            p = _fib(len(fns), i)
            idx = add_node({"type": "fn", "region": rid, "name": fn["name"], "fn": fn,
                            "color": doc["color"], "x": cx + p[0] * rx * 0.72,
                            "y": cy + p[1] * ry * 0.72, "z": cz + p[2] * rz * 0.72, "size": 4})
            link(hub, idx, "intra")
        fill = int(geom["fill"])
        neuron_indices: list[int] = []
        for i in range(fill):
            p = _fib(fill, i)
            k = 0.5 + 0.5 * (rand.next() ** (1 / 3))
            jitter = lambda: rand.rr(-0.14, 0.14)  # noqa: E731 - 局部小抖动
            idx = add_node({"type": "neuron", "region": rid, "color": doc["color"],
                            "x": cx + (p[0] + jitter()) * rx * k, "y": cy + (p[1] + jitter()) * ry * k,
                            "z": cz + (p[2] + jitter()) * rz * k, "size": rand.rr(1, 2.1),
                            "phase": rand.next() * TAU})
            neuron_indices.append(idx)
        non_hub = region_nodes[rid][1:]
        nearest_links(non_hub, 2, "intra")

    # ---- 神经图谱：实体球 ----
    geom = REGION_3D["graph"]
    cx, cy, cz = geom["c"]
    rx, ry, rz = geom["r"]
    doc = region_docs.region_doc("graph")
    graph_hub = add_node({"type": "hub", "region": "graph", "name": doc["name"], "color": doc["color"],
                          "x": cx, "y": cy - ry * 0.15, "z": cz + rz * 0.3, "size": 6.5})
    region_hub["graph"] = graph_hub
    graph_fns = doc["fns"]
    for i, fn in enumerate(graph_fns):
        ang = i / max(1, len(graph_fns)) * TAU
        idx = add_node({"type": "fn", "region": "graph", "name": fn["name"], "fn": fn, "color": doc["color"],
                        "x": cx + math.cos(ang) * rx * 0.32, "y": cy + ry * 0.05,
                        "z": cz + math.sin(ang) * rz * 0.32, "size": 4})
        link(graph_hub, idx, "intra")
    entities = sorted(snapshot.get("entities", []), key=lambda e: (-len(e.get("mem_refs", [])), str(e.get("name", ""))))
    ent_indices: list[int] = []
    ent_ref_index: dict[str, int] = {}
    for i, ent in enumerate(entities):
        p = _fib(len(entities), i)
        k = 0.78 + 0.22 * rand.next()
        count = len(ent.get("mem_refs", []))
        color = ENT_COLOR.get(str(ent.get("type", "thing")), doc["color"])
        idx = add_node({"type": "ent", "region": "graph", "name": str(ent.get("name", "")), "ent": ent,
                        "ref": ent.get("ref"), "color": color, "x": cx + p[0] * rx * k,
                        "y": cy + p[1] * ry * k, "z": cz + p[2] * rz * k,
                        "size": 1.8 + min(4.6, math.sqrt(count) * 0.8)})
        ent_indices.append(idx)
        ent_ref_index[str(ent.get("name", ""))] = idx
        node_by_ref[str(ent.get("ref", ent.get("name", "")))] = idx
    if ent_indices:
        nearest_links(ent_indices, 2, "intra", doc["color"])
    for rel in snapshot.get("relations", []):
        a = ent_ref_index.get(str(rel.get("sub", "")))
        b = ent_ref_index.get(str(rel.get("obj", "")))
        if a is not None and b is not None:
            link(a, b, "rel", "#8ff7ff")

    # ---- 长期记忆库：按类分扇区的规则格点 ----
    geom = REGION_3D["ltm"]
    cx, cy, cz = geom["c"]
    rx, ry, rz = geom["r"]
    doc = region_docs.region_doc("ltm")
    ltm_hub = add_node({"type": "hub", "region": "ltm", "name": doc["name"], "color": doc["color"],
                        "x": cx, "y": cy - ry * 0.55, "z": cz + rz * 0.15, "size": 6.5})
    region_hub["ltm"] = ltm_hub
    memories = snapshot.get("memories", [])
    M = len(memories)
    pts: list[dict[str, Any]] = []
    if M > 0:
        s = (4 / 3 * math.pi * rx * ry * rz / (M * 1.1)) ** (1 / 3)
        for _tries in range(30):
            pts = []
            nx, ny, nz = math.ceil(rx / s), math.ceil(ry / s), math.ceil(rz / s)
            for gi in range(-nx, nx + 1):
                for gj in range(-ny, ny + 1):
                    for gk in range(-nz, nz + 1):
                        x, y, z = gi * s, gj * s, gk * s
                        q = (x / rx) ** 2 + (y / ry) ** 2 + (z / rz) ** 2
                        if q <= 1:
                            pts.append({"i": gi, "j": gj, "k": gk, "x": x, "y": y, "z": z, "q": q})
            if len(pts) >= M:
                break
            s *= 0.96
        pts.sort(key=lambda p: p["q"])
        pts = pts[:M]
        for p in pts:
            p["ang"] = math.atan2(p["z"], p["x"])
        pts.sort(key=lambda p: p["ang"])
    grid: dict[str, int] = {}
    mem_ref_index: dict[str, int] = {}
    off = 0
    for cat in CAT_ORDER:
        style = CAT_STYLE[cat]
        group = sorted([m for m in memories if str(m.get("cat")) == cat], key=lambda m: (m.get("age_days", 0), str(m.get("ref", ""))))
        sector = sorted(pts[off:off + len(group)], key=lambda p: p["q"])
        off += len(group)
        mx = my = mz = 0.0
        for idx_in_group, m in enumerate(group):
            p = sector[idx_in_group] if idx_in_group < len(sector) else {"x": 0, "y": 0, "z": 0, "i": 0, "j": 0, "k": 0}
            frozen = bool(m.get("frozen"))
            node_idx = add_node({"type": "mem", "region": "ltm", "name": str(m.get("text", "")), "mem": m,
                                 "ref": m.get("ref"), "color": style["color"], "x": cx + p["x"], "y": cy + p["y"],
                                 "z": cz + p["z"], "size": 3.0, "frozen": frozen,
                                 "alpha": 0.42 if frozen else 1.0, "target_alpha": 0.42 if frozen else 1.0})
            grid[f"{p['i']},{p['j']},{p['k']}"] = node_idx
            mem_ref_index[str(m.get("ref", ""))] = node_idx
            node_by_ref[str(m.get("ref", ""))] = node_idx
            mx += p["x"]; my += p["y"]; mz += p["z"]
        if not group:
            continue
        L = max(1, len(group))
        d = math.hypot(mx / L, mz / L) or 1
        kind_idx = add_node({"type": "kind", "region": "ltm", "name": f"{style['name']} {style['en']}",
                             "kind": cat, "color": style["color"],
                             "x": cx + mx / L + (mx / L) / d * rx * 0.35, "y": cy - ry * 0.95,
                             "z": cz + mz / L + (mz / L) / d * rz * 0.35, "size": 3.4})
        link(ltm_hub, kind_idx, "intra", style["color"])
    # 格点邻接（lattice）：按网格键重扫六邻中的三正向邻
    for (key, node_idx) in list(grid.items()):
        gi, gj, gk = (int(v) for v in key.split(","))
        for nk in (f"{gi + 1},{gj},{gk}", f"{gi},{gj + 1},{gk}", f"{gi},{gj},{gk + 1}"):
            other = grid.get(nk)
            if other is not None:
                link(node_idx, other, "lattice", nodes[node_idx].get("color"))
    # 记忆 → 实体（me 边）
    for m in memories:
        m_idx = mem_ref_index.get(str(m.get("ref", "")))
        if m_idx is None:
            continue
        for name in m.get("entities", []) or []:
            e_idx = ent_ref_index.get(str(name))
            if e_idx is not None:
                link(m_idx, e_idx, "me", "#8fa2ff")
    # 冲突边（conflict）
    for conflict in snapshot.get("conflicts", []) or []:
        a = mem_ref_index.get(str(conflict[0]))
        b = mem_ref_index.get(str(conflict[1]))
        if a is not None and b is not None:
            link(a, b, "conflict", "#ff4f6d")

    # ---- 脑区数据流扇出 ----
    flows = []
    for src, dst, label in FLOWS:
        a = region_hub.get(src)
        b = region_hub.get(dst)
        if a is None or b is None:
            continue
        link(a, b, "flowhub", nodes[a].get("color"))
        pool = [idx for idx in region_nodes[dst] if nodes[idx]["type"] not in ("hub", "kind")]
        count = 6 if pool else 0
        flows.append((src, dst, count, label))
        for _ in range(count):
            link(a, rand.pick(pool), "flow", nodes[a].get("color"))

    adj: list[list[int]] = [[] for _ in nodes]
    for e in edges:
        adj[e["a"]].append(e["b"])
        adj[e["b"]].append(e["a"])

    stats = {
        "nodes": len(nodes),
        "edges": len(edges),
        "memories": M,
        "entities": len(entities),
        "frozen": sum(1 for m in memories if m.get("frozen")),
    }
    return {
        "nodes": nodes,
        "edges": edges,
        "regions": {"hub": region_hub, "nodes": region_nodes},
        "node_by_ref": node_by_ref,
        "mem_ref_index": mem_ref_index,
        "ent_ref_index": ent_ref_index,
        "adj": adj,
        "flows": flows,
        "shell": SHELL,
        "region_3d": REGION_3D,
        "stats": stats,
    }


__all__ = ["SHELL", "REGION_3D", "PROJ_F", "OFFX", "OFFY", "CAT_STYLE", "CAT_ORDER", "build_layout"]
