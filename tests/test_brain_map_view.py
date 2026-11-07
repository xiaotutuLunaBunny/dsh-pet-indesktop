# -*- coding: utf-8 -*-
"""Phase 5 · Qt 原生脑图 widget（``pet/brain/map_view.py``）的落位与门控回归。

用真实 ``QGraphicsView`` 场景，offscreen 下断言：静态图铺满 13 脑区、事件光点落进
正确的脑区矩形、删除跟随按编号清光点、快照 provider 刷新存储脑区角标，以及
``bind_bus`` 在 ``memory_brain`` 未激活时**不连接信号、不计 viewer**（对齐"门控
挡在构造之前"的纪律）。时序用 ``processEvents`` 事件同步，不做固定 sleep。
"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from pet.brain import bus as bus_mod  # noqa: E402
from pet.brain.bus import BrainBus  # noqa: E402
from pet.brain.constants import REGION_IDS  # noqa: E402
from pet.brain.map_view import REGION_LAYOUT, BrainMapWidget  # noqa: E402


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def widget(tmp_path):
    _app()
    w = BrainMapWidget(point_ttl_ms=0)  # 关掉淡出，光点常驻，便于断言
    yield w
    w.unbind_bus()


def test_layout_covers_every_region(widget):
    # 每个脑区都画得出胶囊，且布局表与 REGIONS 一一对应（缺一即布局漂移）。
    assert set(REGION_LAYOUT) == set(REGION_IDS)
    assert set(widget.region_ids()) == set(REGION_IDS)
    for region in REGION_IDS:
        assert not widget.region_scene_rect(region).isNull()


def test_event_lands_a_point_inside_its_region(widget):
    widget.handle_event({"id": 7, "type": "recall", "region": "core", "nodes": ["ltm:1"]})
    assert widget.active_point_count("core") >= 1
    assert widget.point_inside_region("core")
    # 命中脉冲与散落：另一个脑区不受影响。
    assert widget.flash_for("core") > 0.0
    assert widget.active_point_count("limbic") == 0


def test_unknown_region_event_is_ignored(widget):
    widget.handle_event({"id": 1, "type": "recall", "region": "nope"})
    assert widget.active_point_count() == 0


def test_drop_removes_points_carrying_the_node(widget):
    widget.handle_event({"id": 2, "type": "remember", "region": "hippo", "nodes": ["ltm:gone"]})
    widget.handle_event({"id": 3, "type": "remember", "region": "hippo", "nodes": ["ltm:keep"]})
    assert widget.active_point_count("hippo") == 2
    widget.handle_event({"drop": True, "nodes": ["ltm:gone"], "key": None, "reload": False})
    # 只清带这个编号的那个光点，另一个留着。
    assert widget.active_point_count("hippo") == 1


def test_snapshot_provider_refreshes_storage_region_counts(widget):
    widget._snapshot_provider = lambda: {"ltm": 42, "graph": 7}
    widget.refresh_counts()
    assert widget.node_count_for("ltm") == 42
    assert widget.node_count_for("graph") == 7
    # 非存储脑区不接节点角标。
    assert widget.node_count_for("input") is None


def test_snapshot_provider_error_is_swallowed(widget):
    def boom():
        raise RuntimeError("store down")

    widget._snapshot_provider = boom
    widget.refresh_counts()  # 绝不抛回调用方
    assert widget.node_count_for("ltm") is None


def test_set_activity_counts(widget):
    widget.set_activity_counts({"input": 5, "core": 3})
    assert widget.activity_for("input") == 5
    assert widget.activity_for("core") == 3
    assert widget.activity_for("life") == 0


def _pump():
    for _ in range(30):
        QCoreApplication.processEvents()


def test_set_snapshot_builds_3d_model(widget):
    from pet.brain import map_examples, map_snapshot

    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    widget.set_snapshot(snap)
    assert widget._model is not None
    assert widget._model["stats"]["nodes"] > 0
    # 13 区 hub 都在模型里，core 作为默认选中。
    hubs = widget._model["regions"]["hub"]
    assert set(hubs) == set(REGION_IDS)
    assert widget._selected_index == hubs["core"]
    _pump()


def test_camera_and_time_api(widget):
    from pet.brain import map_examples

    widget.set_snapshot(map_examples.build_example_snapshot())
    widget.focus_region("graph")
    assert widget.selected_region() == "graph"
    widget.set_day(300)
    assert widget._day == 300
    widget.reset_view()
    assert widget._zoom == 1.0
    widget.set_auto_rotate(False)
    assert widget._auto_rotate is False


def test_set_emphasis_dims_unrelated_regions(widget):
    """突出开启后：集合内节点 alpha 不变、集合外乘 0.22（用同一节点 before/after 对比，不依赖逐帧漂移）。"""
    from pet.brain import map_examples

    widget.set_snapshot(map_examples.build_example_snapshot())
    nodes = widget._model["nodes"]
    in_core = next(n for n in nodes if n["region"] == "core")
    out_side = next(n for n in nodes if n["region"] == "input")

    widget.set_emphasis(None)
    assert widget._emphasis is None
    base_in = widget._effective_alpha(in_core)
    base_out = widget._effective_alpha(out_side)

    widget.set_emphasis({"core"})
    assert widget._emphasis == {"core"}
    # 集合内（core）不受影响；集合外（input）乘以淡出系数 0.22。
    assert widget._effective_alpha(in_core) == pytest.approx(base_in, rel=1e-3)
    assert widget._effective_alpha(out_side) == pytest.approx(base_out * 0.22, rel=1e-3)
    # 恢复全亮后与基线一致。
    widget.set_emphasis(None)
    assert widget._effective_alpha(out_side) == pytest.approx(base_out, rel=1e-3)


def test_double_click_emits_maximize(widget):
    """左键双击展示区→发 maximizeRequested；非左键不触发（最大化由上层窗口收口）。"""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    seen: list[int] = []
    widget.maximizeRequested.connect(lambda: seen.append(1))
    ev = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(50, 50), QPointF(50, 50),
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    widget.mouseDoubleClickEvent(ev)
    assert seen == [1]
    seen.clear()
    ev2 = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(50, 50), QPointF(50, 50),
                      Qt.RightButton, Qt.RightButton, Qt.NoModifier)
    widget.mouseDoubleClickEvent(ev2)
    assert seen == []


def test_select_node_and_play_recall(widget):
    from pet.brain import map_examples, map_snapshot, recall_model

    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    widget.set_snapshot(snap)
    some_ref = next(iter(widget._model["node_by_ref"]))
    widget.select_node(some_ref)
    assert widget._selected_index == widget._model["node_by_ref"][some_ref]
    result = recall_model.score_query(snap, "小满 火锅 辣")
    widget.play_recall(result)
    assert widget._recall_refs
    _pump()


def test_play_recall_builds_particle_choreography(widget):
    """检索演示：不再是静态高亮，而是排出一条沿链路飞行的粒子编排队列（对齐参考页效果）。"""
    from pet.brain import map_examples, map_snapshot, recall_model

    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    widget.set_snapshot(snap)
    result = recall_model.score_query(snap, "小满 火锅 辣")
    widget.play_recall(result)

    # 编排队列非空，且每项是 (绝对起点, a, b, color, dur, size, pulse_idx) 七元组。
    assert widget._recall_queue
    for item in widget._recall_queue:
        assert len(item) == 7
        assert widget._recall_start <= item[0]  # 起点不早于检索起点
    # 链路含 core→命中 的金光（#ffe57a）与命中→output 的橙光（#ffa65c）。
    colors = {item[3] for item in widget._recall_queue}
    assert "#ffe57a" in colors


def test_recall_queue_drains_into_particles_and_pulses_hits(widget):
    """到点的编排粒子被排入活跃飞行，同时命中节点辉光脉冲（hl=1.0），无需依赖逐帧时间。"""
    from pet.brain import map_examples, map_snapshot, recall_model

    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    widget.set_snapshot(snap)
    result = recall_model.score_query(snap, "小满 火锅 辣")
    widget.play_recall(result)
    assert not widget._particles  # 排队中，尚未起飞

    # 把时间拨到编排全部到点（仍远早于寿命结束），手动排水。
    widget._drain_recall_queue(widget._recall_start + 4.0)
    assert widget._particles
    assert not widget._recall_queue  # 已全部转活跃
    # 命中记忆节点在彗星起飞时被点亮（hl=1.0）。
    hit_refs = {h["ref"] for h in result["hits"] if h.get("ref")}
    hit_idx = [widget._model["node_by_ref"][r] for r in hit_refs if r in widget._model["node_by_ref"]]
    assert any(widget._model["nodes"][i]["hl"] >= 1.0 for i in hit_idx)


def test_advance_particles_rejects_expired(widget):
    """飞完（u>1）的粒子被回收，途中的保留——纯时间算术，不启事件循环。"""
    from pet.brain import map_examples

    widget.set_snapshot(map_examples.build_example_snapshot())
    nodes = widget._model["nodes"]
    a, b = nodes[0]["i"], nodes[1]["i"]
    now = 1000.0
    widget._particles = []
    widget._spark(a, b, "#ffe57a", dur=0.8, start=now - 1.0)   # 已过期
    widget._spark(a, b, "#5cc8ff", dur=0.8, start=now - 0.2)   # 途中
    widget._advance_particles(now)
    assert len(widget._particles) == 1
    assert widget._particles[0]["color"] == "#5cc8ff"


def test_paint_particles_does_not_crash(widget):
    """向一个真 QImage 画家直接跑粒子尾迹绘制：有活跃粒子时不抛（越界/零宽都被安全吞掉）。"""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    from pet.brain import map_examples

    widget.set_snapshot(map_examples.build_example_snapshot())
    nodes = widget._model["nodes"]
    widget._spark(nodes[0]["i"], nodes[5]["i"], "#ffe57a", dur=0.8)
    assert widget._particles
    img = QImage(240, 200, QImage.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    try:
        widget._paint_particles(painter)
    finally:
        painter.end()
    assert not img.isNull()


def test_bind_bus_gated_off_connects_nothing(tmp_path):
    bus_mod.reset_bus_for_tests()
    _app()
    bus = BrainBus(state_dir=tmp_path, is_active=lambda: True)
    w = BrainMapWidget(is_active=lambda fid: False, point_ttl_ms=0)
    try:
        w.bind_bus(bus)  # memory_brain 未激活：不接信号、不 attach viewer
        bus.attach()      # 手动造一个 viewer 让 feed 真的投递原文
        bus.emit("search", {"key": "chat:u1", "region": "core"})
        _pump()
        assert w.active_point_count() == 0  # 没连上，收不到
    finally:
        w.unbind_bus()
        bus.close()
        bus_mod.reset_bus_for_tests()


def test_bind_bus_active_delivers_via_queued_signal(tmp_path):
    bus_mod.reset_bus_for_tests()
    _app()
    bus = BrainBus(state_dir=tmp_path, is_active=lambda: True)
    w = BrainMapWidget(is_active=lambda fid: True, point_ttl_ms=0)
    try:
        w.bind_bus(bus)  # 激活：连接 + attach（feed 开始组装原文）
        # search → core 脑区
        bus.emit("search", {"key": "chat:u1", "data": {"text": "x"}})
        _pump()
        assert w.active_point_count("core") >= 1
    finally:
        w.unbind_bus()
        bus.close()
        bus_mod.reset_bus_for_tests()
