# -*- coding: utf-8 -*-
"""Phase 3 · 脑图面板与窗口（``map_panels`` / ``map_window``）的 offscreen 装配回归。

断言窗口能离线构造（空库回退示例）、画布拿到 3D 模型、图例铺满 13 区、选择/检索/
推演联动不抛、存储区角标取真实 snapshot。时序用 ``processEvents``，不做固定 sleep。
"""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from pet.brain import recall_model, time_model  # noqa: E402
from pet.brain.constants import REGION_IDS  # noqa: E402
from pet.brain.map_panels import DetailPanel, RecallPanel, RegionLegend, TimePanel  # noqa: E402
from pet.brain.map_window import BrainMapDialog  # noqa: E402


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _pump():
    for _ in range(20):
        QCoreApplication.processEvents()


def test_region_legend_builds_all_rows():
    _app()
    legend = RegionLegend()
    assert set(legend._buttons) == set(REGION_IDS)
    legend.set_counts({"core": 5, "ltm": 42})
    assert "42" in legend._buttons["ltm"].text()
    picked: list[str] = []
    legend.regionClicked.connect(picked.append)
    legend._on_click("graph")
    assert picked == ["graph"]
    assert legend.active_region() == "graph"


def test_panels_render_without_crashing():
    _app()
    from pet.brain import map_examples, map_snapshot

    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)

    detail = DetailPanel()
    detail.show_overview(snap)
    detail.show_region("decay")
    detail.show_memory(snap["memories"][0])
    detail.show_entity(snap["entities"][0])

    result = recall_model.score_query(snap, "小满 火锅 辣")
    recall = RecallPanel()
    recall.set_result(result)

    time_panel = TimePanel()
    time_panel.set_series(time_model.series(snap))
    time_panel.set_projector(lambda day: time_model.project(snap, day))
    days: list[int] = []
    time_panel.dayChanged.connect(days.append)
    time_panel.slider.setValue(80)
    assert days and days[-1] == 80


def test_dialog_offscreen_wiring(tmp_path):
    _app()
    dlg = BrainMapDialog(config_dir=tmp_path, character="xiaoman", is_active=lambda fid: True)
    try:
        dlg.show()
        _pump()
        assert dlg._snapshot.get("source") == "example"
        assert dlg.canvas._model is not None
        assert set(dlg.legend._buttons) == set(REGION_IDS)
        # 存储区角标取真实 snapshot。
        counts = dlg._counts_provider()
        dlg.canvas.refresh_counts()
        assert dlg.canvas.node_count_for("ltm") == counts["ltm"]
        # 检索演示端到端。
        dlg._on_recall("小满 火锅 辣", "private")
        _pump()
        # 时间推演联动画布。
        dlg.time_panel.slider.setValue(120)
        assert dlg.canvas._day == 120
        dlg.close()
        _pump()
    finally:
        dlg.canvas.unbind_bus()


def test_dialog_close_button_closes_window(tmp_path):
    """工具栏「关闭」按钮：可见且有文案，点击后收起窗口并触发 finished（收口单例的路径）。"""
    _app()
    dlg = BrainMapDialog(config_dir=tmp_path, character="xiaoman", is_active=lambda fid: True)
    dlg.show()
    _pump()
    assert dlg.isVisible()
    assert dlg.close_btn.text() == "关闭"
    assert dlg.close_btn.toolTip() == "关闭脑图窗口"
    finished: list[int] = []
    dlg.finished.connect(lambda result: finished.append(int(result)))
    dlg.close_btn.click()
    _pump()
    assert not dlg.isVisible()
    assert finished, "点击关闭应触发 QDialog.finished（与 X / Esc 同一条收口）"


def test_dialog_tab_switch_sets_emphasis(tmp_path):
    """切页签→画布按 TAB_EMPHASIS 突出对应脑区；初始为详情页。"""
    _app()
    from pet.brain.map_window import TAB_EMPHASIS

    dlg = BrainMapDialog(config_dir=tmp_path, character="xiaoman", is_active=lambda fid: True)
    try:
        dlg.show()
        _pump()
        assert dlg.canvas._emphasis == TAB_EMPHASIS[0]  # 初始=详情
        dlg.tabs.setCurrentIndex(1)
        _pump()
        assert dlg.canvas._emphasis == TAB_EMPHASIS[1]  # 检索演示
        dlg.tabs.setCurrentIndex(2)
        _pump()
        assert dlg.canvas._emphasis == TAB_EMPHASIS[2]  # 时间推演
    finally:
        dlg.canvas.unbind_bus()


def test_dialog_double_click_toggles_maximize(tmp_path, monkeypatch):
    """双击信号→_toggle_maximize 收口：未最大化→showMaximized，已最大化→showNormal。"""
    _app()
    dlg = BrainMapDialog(config_dir=tmp_path, character="xiaoman", is_active=lambda fid: True)
    try:
        calls: list[str] = []
        state = {"max": False}
        monkeypatch.setattr(dlg, "isMaximized", lambda: state["max"])

        def _show_max():
            state["max"] = True
            calls.append("max")

        def _show_normal():
            state["max"] = False
            calls.append("normal")

        monkeypatch.setattr(dlg, "showMaximized", _show_max)
        monkeypatch.setattr(dlg, "showNormal", _show_normal)
        dlg.canvas.maximizeRequested.emit()  # 未最大化 → 最大化
        assert calls == ["max"]
        dlg.canvas.maximizeRequested.emit()  # 已最大化 → 还原
        assert calls == ["max", "normal"]
    finally:
        dlg.canvas.unbind_bus()
