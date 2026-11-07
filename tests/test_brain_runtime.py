# -*- coding: utf-8 -*-
"""Phase 5 · 记忆脑运行时编排器（``pet/brain/runtime.py`` 的 BrainRuntime / _BrainBridge）。

offscreen 下用真实 Qt 桥与后台单飞 worker，钉住接线纪律而非业务细节：
① 构造即注册 ``memory_recall`` 的 routes builder 与 hit observer、``close`` 注销两者；
② ``_routes_builder`` 是 GUI 线程纯内存路——只挑出 pending/due 条目的 id，坏输入退回空路；
③ ``_note_hit_ids`` 只把 id 并入待复习集合，不落盘；
④ ``on_reply`` 给后台一个去抖到期时刻（未来 20s 量级），唤醒旁路而不同步执行；
⑤ ``_BrainBridge.post_line`` 经 queued 信号回到 GUI 调 deliver（同线程直连即可观测）。

零网络：不注入 embedding/complete，distill/emotion 默认关，worker 不会真的触网。
每个用例收尾 ``reset_runtime_for_tests`` + 注销接缝，避免跨用例残留线程与全局态。
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("PySide6")

from pet.brain import runtime as runtime_mod  # noqa: E402
from pet.brain.runtime import BrainRuntime  # noqa: E402
from pet.chat import memory_recall  # noqa: E402


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


class _FakeConfig:
    """只暴露 runtime 需要的 ``get``：返回一棵 memory_brain 子配置。"""

    def __init__(self, data=None):
        self._data = data or {}

    def get(self, key, default=None):
        if key == "memory_brain":
            return self._data
        return default


def _make(tmp_path, *, data=None, deliver=None):
    _app()
    rt = BrainRuntime(
        config=_FakeConfig(data),
        config_dir=tmp_path,
        instance_id="slot-0",
        current_character=lambda: "fish",
        deliver=deliver or (lambda line: None),
    )
    return rt


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runtime_mod.reset_runtime_for_tests()
    memory_recall.set_routes_builder(None)
    memory_recall.set_hit_observer(None)


def test_construct_registers_seams_close_unregisters(tmp_path):
    rt = _make(tmp_path)
    builder, observer = memory_recall._router_state()
    # 注册的是实例绑定方法：每次取属性是新对象，用 __self__ 断身份而非 is。
    assert getattr(builder, "__self__", None) is rt
    assert getattr(observer, "__self__", None) is rt
    rt.close()
    assert memory_recall._router_state() == (None, None)


def test_routes_builder_picks_only_pending(tmp_path):
    rt = _make(tmp_path)
    try:
        entries = [
            {"id": "p1", "cat": "pending"},
            {"id": "d1", "due": "2026-06-07"},
            {"id": "f1", "layer": "fact", "text": "普通事实"},
        ]
        routes = rt._routes_builder("随便什么查询", entries)
        assert set(routes["pending"]) == {"p1", "d1"}  # 只收未了结约定 / 有到期
    finally:
        rt.close()


def test_routes_builder_empty_when_no_pending(tmp_path):
    rt = _make(tmp_path)
    try:
        routes = rt._routes_builder("q", [{"id": "f1", "layer": "fact", "text": "事实"}])
        assert routes == {}
    finally:
        rt.close()


def test_routes_builder_bad_input_returns_empty(tmp_path):
    """非字典条目让 cat_of 抛 AttributeError → 内部兜底退回空路（绝不断对话）。"""
    rt = _make(tmp_path)
    try:
        assert rt._routes_builder("q", [None, 123]) == {}
    finally:
        rt.close()


def test_note_hit_ids_only_collects_in_memory(tmp_path):
    rt = _make(tmp_path)
    try:
        rt._note_hit_ids(["a", "", "b"])
        assert rt._decay_ids == {"a", "b"}  # 空串被丢弃，只入集合
        rt._note_hit_ids(["b", "c"])
        assert rt._decay_ids == {"a", "b", "c"}  # 并入而非覆盖
    finally:
        rt.close()


def test_on_reply_sets_future_debounce(tmp_path):
    rt = _make(tmp_path)
    try:
        before = time.monotonic()
        rt.on_reply("本轮回复文本")
        assert rt._reply_due is not None
        assert rt._reply_due > before  # 去抖到期时刻落在未来
    finally:
        rt.close()


def test_bridge_post_line_reaches_deliver(tmp_path):
    got: list[str] = []
    rt = _make(tmp_path, deliver=lambda line: got.append(line))
    try:
        # 同线程 emit → 直连立即回调；跨线程时 queued（由 _on_line 兜底吞异常）。
        rt._bridge.post_line("生活回路的一行")
        _app().processEvents()
        assert got == ["生活回路的一行"]
    finally:
        rt.close()


def test_close_is_idempotent_and_stops_worker(tmp_path):
    rt = _make(tmp_path)
    rt.close()
    rt.close()  # 二次 close 不得抛（stop 已置位、join 幂等）
    assert not rt._thread.is_alive()
