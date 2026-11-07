# -*- coding: utf-8 -*-
"""脑图内核基准实测：只测纯 Python 可离线复现的部分。

- snapshot 装配 + layout 生成（示例数据）耗时与节点/边规模；
- 逐帧投影数学（复刻 ``BrainMapWidget._project`` 的纯算式）在节点规模下的单帧成本；
- 只读连接纪律：``_read_graph`` 用 ``mode=ro`` URI，坏/缺库不抛、不写。

3D 合成帧率/显存在 offscreen 无法真实测量，脚本会在报告里如实标注这一边界。
"""
from __future__ import annotations

import math
import time
from pathlib import Path

from pet.brain import map_layout, map_snapshot
from pet.brain.map_examples import build_example_snapshot

PROJ_F = map_layout.PROJ_F
OFFX, OFFY = map_layout.OFFX, map_layout.OFFY


def bench_snapshot_layout() -> dict:
    snapshot = build_example_snapshot()
    t0 = time.perf_counter()
    snapshot = map_snapshot.enrich_with_decay(snapshot, now_ms=time.time() * 1000.0)
    t_enrich = time.perf_counter() - t0
    t0 = time.perf_counter()
    layout = map_layout.build_layout(snapshot)
    t_layout = time.perf_counter() - t0
    return {"snapshot": snapshot, "layout": layout,
            "enrich_ms": t_enrich * 1000.0, "layout_ms": t_layout * 1000.0}


def project_once(nodes, yaw, pitch, zoom, vw, vh):
    cyw, syw = math.cos(yaw), math.sin(yaw)
    cpt, spt = math.cos(pitch), math.sin(pitch)
    base = min(vw, vh) / 1200.0 * zoom
    cx0, cy0 = vw / 2.0, vh / 2.0
    out = []
    for n in nodes:
        x, y, z = n["x"], n["y"], n["z"]
        x1 = x * cyw + z * syw
        z1 = -x * syw + z * cyw
        y1 = y * cpt - z1 * spt
        z2 = y * spt + z1 * cpt
        denom = PROJ_F + z2
        s = PROJ_F / denom if abs(denom) > 1.0 else PROJ_F / (1.0 if denom >= 0 else -1.0)
        out.append((cx0 + (x1 + OFFX) * s * base, cy0 + (y1 + OFFY) * s * base, s * base))
    return out


def bench_projection(layout, frames=200):
    nodes = layout["nodes"]
    yaw = pitch = 0.0
    t0 = time.perf_counter()
    for _ in range(frames):
        yaw += 0.0025
        project_once(nodes, yaw, pitch, 1.0, 1100, 720)
    total = time.perf_counter() - t0
    return {"frames": frames, "nodes": len(nodes),
            "total_ms": total * 1000.0, "per_frame_ms": total * 1000.0 / frames}


def bench_read_graph_discipline(tmp: Path) -> dict:
    missing = tmp / "nope.db"
    t0 = time.perf_counter()
    carries, edges = map_snapshot._read_graph(missing)
    miss = {"carries": len(carries), "edges": len(edges), "ms": (time.perf_counter() - t0) * 1000.0}
    corrupt = tmp / "corrupt.db"
    corrupt.write_bytes(b"not a sqlite file at all")
    carries, edges = map_snapshot._read_graph(corrupt)
    bad = {"carries": len(carries), "edges": len(edges), "raised": False}
    return {"missing": miss, "corrupt": bad}


def main() -> int:
    import tempfile
    print("=== 脑图内核基准实测 (pure-python, offscreen) ===")
    r1 = bench_snapshot_layout()
    st = r1["layout"]["stats"]
    print(f"[enrich]      {r1['enrich_ms']:.3f} ms")
    print(f"[layout]      {r1['layout_ms']:.3f} ms  nodes={st['nodes']} edges={st['edges']} "
          f"memories={st['memories']} entities={st['entities']} frozen={st['frozen']}")
    r2 = bench_projection(r1["layout"])
    print(f"[project]     {r2['frames']} frames / {r2['total_ms']:.2f} ms "
          f"=> {r2['per_frame_ms']:.4f} ms/帧 @ nodes={r2['nodes']} (仅投影数学)")
    print(f"              30fps 预算 33.3ms/帧，投影占 {r2['per_frame_ms'] / 33.3 * 100:.2f}%")
    with tempfile.TemporaryDirectory() as td:
        r3 = bench_read_graph_discipline(Path(td))
    print(f"[read-graph]  missing db -> carries={r3['missing']['carries']} edges={r3['missing']['edges']} "
          f"({r3['missing']['ms']:.3f} ms, 不抛)")
    print(f"              corrupt db -> carries={r3['corrupt']['carries']} edges={r3['corrupt']['edges']} "
          f"raised={r3['corrupt']['raised']} (mode=ro 只读，坏库回空)")
    print("=== 说明: 3D 合成帧率/显存在 offscreen 无法真实测量, 见 PR 报告边界标注 ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
