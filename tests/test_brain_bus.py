# -*- coding: utf-8 -*-
"""Phase 0 · Qt 事件总线（``pet/brain/bus.py``）的跨线程信号回归。

用真实 Qt 事件循环，验证「后台线程 emit → queued 信号投递到 GUI 线程」这一条
项目纪律；门控用 ``feature_activation`` 冻结快照走真实判据。时序一律事件同步 +
宽预算（CI 慢 runner 是本地数倍慢），不做固定 sleep 猜测。
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from pet.brain import bus as bus_mod
from pet.brain.bus import BrainBus, wrap


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def brain_bus(tmp_path):
    bus_mod.reset_bus_for_tests()
    _app()
    b = BrainBus(state_dir=tmp_path)
    yield b
    b.close()
    bus_mod.reset_bus_for_tests()


def test_attach_gates_raw_delivery(brain_bus):
    got = []
    brain_bus.eventEmitted.connect(lambda ev: got.append(ev))
    # 未 attach：feed.active() False，不投递原文（但轨迹照写、id 照增——
    # 事件总线的核心语义是「旁路记录」，有无 viewer 只决定要不要组装原文）。
    ident_off = brain_bus.emit("search", {"key": "chat:u1", "data": {"text": "原文"}})
    QCoreApplication.processEvents()
    assert got == []
    assert ident_off is not None
    # attach 后：事件带 region 与原文投递。
    brain_bus.attach()
    ident = brain_bus.emit("search", {"key": "chat:u1", "data": {"text": "原文"}})
    QCoreApplication.processEvents()
    assert ident is not None and ident != ident_off
    assert got and got[-1]["region"] == "core"
    assert got[-1]["data"] == {"text": "原文"}


def test_region_counts_and_buffered(brain_bus):
    brain_bus.attach()
    brain_bus.emit("remember", {"key": "chat:u1", "nodes": ["ltm:1"]})
    brain_bus.emit("persona.appraisal", {"nodes": ["persona:core"]})
    counts = brain_bus.region_counts()
    assert counts["hippo"] >= 1 and counts["limbic"] >= 1
    assert len(brain_bus.buffered_events()) == 2


def test_drop_delivers_drop_frame(brain_bus):
    brain_bus.attach()
    got = []
    brain_bus.eventEmitted.connect(lambda ev: got.append(ev))
    brain_bus.emit("remember", {"nodes": ["ltm:gone"]})
    brain_bus.drop(nodes=["ltm:gone"])
    QCoreApplication.processEvents()
    assert any(ev.get("drop") and "ltm:gone" in ev["nodes"] for ev in got)


def test_disabled_module_emits_nothing(tmp_path):
    # memory_brain 要到 Phase 5 才进 FEATURES，feature_activation 对未注册 id
    # 恒 True（见 feature_activation.is_active L118）。故关闭契约走可注入的
    # is_active 接缝验证——注册后 Phase 5 会把默认门控换成真实快照判据。
    _app()
    b = BrainBus(state_dir=tmp_path, is_active=lambda: False)
    try:
        assert b.emit("search", {}) is None
    finally:
        b.close()


def test_cross_thread_queued_delivery(brain_bus):
    """后台线程 emit → 信号 queued 投递到本（GUI）线程的接收方。"""
    brain_bus.attach()
    received = []
    brain_bus.eventEmitted.connect(lambda ev: received.append(ev))

    worker = threading.Thread(
        target=lambda: brain_bus.emit("search", {"key": "chat:u1", "data": {"from": "worker"}}),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=5.0)

    deadline = time.monotonic() + 5.0
    while not received and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    assert received, "后台线程事件未 queued 投递到 GUI 线程"
    assert received[-1]["data"] == {"from": "worker"}


# ---------------------------------------------------------------- wrap 透明挂点
def test_wrap_is_transparent_to_return_and_exception():
    class Target:
        def __init__(self):
            self.calls = 0

        def add(self, a, b):
            self.calls += 1
            if a == 99:
                raise ValueError("boom")
            return a + b

    obj = Target()
    seen = []
    assert wrap(obj, "add", after=lambda args, kwargs, result, pre: seen.append(result))
    assert obj.add(2, 3) == 5
    assert obj.calls == 1
    assert seen == [5]
    # 异常原样往外抛（挂点不吞），且不会被重复包上。
    with pytest.raises(ValueError):
        obj.add(99, 0)
    assert wrap(obj, "add", after=lambda *a: None) is False


def test_wrap_swallows_hook_error_but_keeps_return():
    class Target:
        def get(self):
            return "value"

    obj = Target()

    def bad_after(args, kwargs, result, pre):
        raise RuntimeError("hook crashed")

    wrap(obj, "get", after=bad_after)
    assert obj.get() == "value"  # 挂点出错绝不影响被包方法的返回值
