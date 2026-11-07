# -*- coding: utf-8 -*-
"""记忆脑图窗口：把伪 3D 画布 + 图例 + 三页签（详情/检索/时间）组装成非模态小窗。

数据纪律（与内核一致）：
- 打开时在 **GUI 线程现开只读句柄** 装配 snapshot（:func:`pet.brain.map_snapshot.build_snapshot`：
  graph.db 只读 URI、memory‑decay.json 直读、ChatMemory.load() 三层锁、bus 计数），
  绝不复用后台 worker 的 SQLite 连接；空库自动回退示例，窗口永远有可视内容。
- 实时事件走 :class:`pet.brain.bus.BrainBus` 的 queued 信号（开着窗才组装原文）；
  关窗 ``unbind_bus`` + 停画布定时器。
- 全程受 ``memory_brain`` 门控：``is_active`` 假时画布连信号都不接（构造仍在
  AppShell 的门控之后，见 :meth:`pet.app.AppShell.open_brain_map`）。

视觉沿用项目深色 token（窗口 ``#202024`` / 卡片 ``#2a2a30`` / 边框 ``#3a3a42`` /
分隔 ``#33333a`` / focus ``#0a84ff`` / 圆角 12·7），脑图画布本身保留深色发光神经网络
观感（在 :mod:`pet.brain.map_view` 内绘制）。窄屏用 ``QSplitter`` 方向切换（宽→
图例|画布|面板，窄→纵向堆叠），保证不裁切。见 ``.agents/skills/desktop-pet-ui-style``。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import map_snapshot, recall_model, time_model
from .bus import BrainBus
from .map_panels import DetailPanel, RecallPanel, RegionLegend, TimePanel
from .map_view import BrainMapWidget

log = logging.getLogger(__name__)

NARROW_WIDTH = 1000

#: 页签切换时突出的相关脑区（索引对齐 ``self.tabs``：0 详情 / 1 检索演示 / 2 时间推演）。
#: 语义取自本项目 13 区职责：详情=记忆基质（存储/联想/代谢），检索=召回链路（输入→
#: 工作/海马/长期/图谱→打分→核心→输出），时间=遗忘曲线（长期/代谢/核心）。
TAB_EMPHASIS: dict[int, set[str]] = {
    0: {"core", "hippo", "ltm", "graph", "decay"},
    1: {"input", "working", "hippo", "ltm", "graph", "decay", "core", "output"},
    2: {"ltm", "decay", "core"},
}


def _stylesheet(widget: QWidget) -> str:
    """深色/浅色 token（与网络信息小窗同一套口径）；脑图画布自绘不受 QSS 影响。"""
    dark = widget.palette().color(QPalette.ColorRole.Window).lightness() < 128
    if dark:
        window, card, border, divider = "#202024", "#2a2a30", "#3a3a42", "#33333a"
        text, hint, hover = "#e0e0e6", "#9a9aa3", "#303036"
    else:
        window, card, border, divider = "#fcfcfd", "#ffffff", "#e2e4e8", "#eceef1"
        text, hint, hover = "#252525", "#777777", "#f4f5f6"
    accent = "#0a84ff"
    return f"""
    QDialog, QWidget {{ background: {window}; color: {text}; font-size: 13px; }}
    QLabel#panelTitle {{ font-size: 15px; font-weight: 600; color: {text}; }}
    QLabel[role="label"], QLabel[role="hint"], QLabel#panelHint {{ color: {hint}; }}
    QLabel[role="value"] {{ color: {text}; }}
    QLabel[role="stateActive"] {{ color: #8be36f; }}
    QLabel[role="stateFrozen"] {{ color: #8c90ff; }}
    QLabel[role="code"] {{ color: {hint}; }}
    QFrame#detailCard, QFrame#tileActive, QFrame#tileFrozen {{
        background: {card}; border: 1px solid {border}; border-radius: 12px;
    }}
    QPushButton {{
        background: {card}; color: {text}; border: 1px solid {border};
        border-radius: 7px; min-height: 26px; padding: 3px 12px;
    }}
    QPushButton:hover {{ background: {hover}; }}
    QPushButton:focus {{ border: 1px solid {accent}; }}
    QPushButton[accent="true"] {{ background: {accent}; color: #ffffff; border: 1px solid {accent}; }}
    QPushButton#closeButton {{ color: {hint}; }}
    QPushButton#closeButton:hover {{ color: {text}; background: {hover}; }}
    QPushButton#legendRow {{
        background: transparent; border: 1px solid transparent; border-radius: 7px;
        text-align: left; padding: 4px 8px;
    }}
    QPushButton#legendRow:hover {{ background: {hover}; }}
    QPushButton#legendRow:checked {{ border: 1px solid {accent}; background: {hover}; }}
    QPushButton#chip {{ border-radius: 12px; padding: 2px 10px; }}
    QTabWidget::pane {{ border: 1px solid {border}; border-radius: 12px; }}
    QTabBar::tab {{ background: {card}; color: {hint}; padding: 5px 14px;
        border: 1px solid {border}; border-bottom: none; border-top-left-radius: 7px;
        border-top-right-radius: 7px; }}
    QTabBar::tab:selected {{ color: {text}; }}
    QComboBox, QLineEdit, QSlider {{
        background: {card}; color: {text}; border: 1px solid {border}; border-radius: 7px;
        padding: 3px 8px;
    }}
    QSlider::groove:horizontal {{ background: {divider}; height: 4px; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {accent}; width: 12px; margin: -5px 0; border-radius: 6px; }}
    QScrollArea {{ border: none; }}
    """


class BrainMapDialog(QDialog):
    """记忆脑图非模态窗口：组装画布 + 图例 + 三页签，联动选择/检索/推演。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        config_dir: Path | str | None = None,
        instance_id: str = "",
        character: str = "",
        bus: BrainBus | None = None,
        is_active: Callable[[str], bool] | None = None,
        feature_id: str = "memory_brain",
        point_ttl_ms: int = 1600,
    ) -> None:
        super().__init__(parent)
        self._config_dir = Path(config_dir) if config_dir is not None else None
        self._instance_id = str(instance_id or "")
        self._character = str(character or "")
        self._bus = bus
        self._is_active = is_active
        self._feature_id = feature_id
        self._snapshot: dict[str, Any] = {}
        self._selected_mem_ref: str | None = None

        self.setWindowTitle("记忆脑图")
        self.setObjectName("brainMapDialog")
        self.setMinimumSize(920, 640)
        self.resize(1180, 760)

        self.canvas = BrainMapWidget(
            is_active=is_active,
            snapshot_provider=self._counts_provider,
            point_ttl_ms=point_ttl_ms,
            feature_id=feature_id,
        )
        self.canvas.setToolTip("拖拽旋转 · 滚轮缩放 · 双击最大化/还原")
        self.legend = RegionLegend(self)
        self.detail = DetailPanel(self)
        self.recall = RecallPanel(self)
        self.time_panel = TimePanel(self)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.detail, "详情")
        self.tabs.addTab(self.recall, "检索演示")
        self.tabs.addTab(self.time_panel, "时间推演")

        self._build_ui()
        self.setStyleSheet(_stylesheet(self))
        self._wire()
        self.reload()
        # 初始页签（详情）的突出态：currentChanged 只在变化时发，构造时手动补一次。
        self._on_tab_changed(self.tabs.currentIndex())

    # ------------------------------------------------------------ 布局
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        bar = QHBoxLayout()
        title = QLabel("记忆脑图")
        title.setObjectName("panelTitle")
        bar.addWidget(title)
        self.source_label = QLabel("")
        self.source_label.setProperty("role", "hint")
        bar.addWidget(self.source_label)
        bar.addStretch(1)
        self.rotate_btn = QPushButton("自动旋转")
        self.rotate_btn.setCheckable(True)
        self.rotate_btn.setChecked(True)
        self.rotate_btn.clicked.connect(self._toggle_rotate)
        self.reset_btn = QPushButton("重置视角")
        self.reset_btn.clicked.connect(self.canvas.reset_view)
        self.reload_btn = QPushButton("重新载入")
        self.reload_btn.setProperty("accent", True)
        self.reload_btn.clicked.connect(self.reload)
        for button in (self.rotate_btn, self.reset_btn, self.reload_btn):
            bar.addWidget(button)
        # 关闭按钮与左侧三个视图操作留一道间隔，语义上分开：前面调画面，这里收窗。
        # 接 self.close() → closeEvent 解绑 bus、finished/destroyed 让 AppShell 释放单例
        # （窗口设了 WA_DeleteOnClose），与点标题栏 X / Esc 走同一条收口路径。
        bar.addSpacing(8)
        self.close_btn = QPushButton("关闭")
        self.close_btn.setObjectName("closeButton")
        self.close_btn.setToolTip("关闭脑图窗口")
        self.close_btn.setAccessibleName("关闭脑图窗口")
        self.close_btn.clicked.connect(self.close)
        bar.addWidget(self.close_btn)
        root.addLayout(bar)

        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.addWidget(self.legend)
        self.splitter.addWidget(self.canvas)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setStretchFactor(2, 2)
        self.splitter.setSizes([180, 620, 360])
        self.legend.setMaximumWidth(240)
        self.tabs.setMinimumWidth(320)
        root.addWidget(self.splitter, 1)

    # ------------------------------------------------------------ 联动
    def _wire(self) -> None:
        self.legend.regionClicked.connect(self._on_region_clicked)
        self.legend.isolateToggled.connect(self._on_isolate)
        self.canvas.nodeSelected.connect(self._on_node_selected)
        self.canvas.regionSelected.connect(self.legend.set_isolate)
        self.detail.entityClicked.connect(self._on_entity_chip)
        self.detail.memoryClicked.connect(self._on_memory_chip)
        self.recall.runRequested.connect(self._on_recall)
        self.time_panel.dayChanged.connect(self.canvas.set_day)
        self.time_panel.set_projector(lambda day: time_model.project(self._snapshot, day))
        # 双击展示区→最大化/还原（画布只发信号，窗口状态由这里收口）。
        self.canvas.maximizeRequested.connect(self._toggle_maximize)
        # 切页签→突出该页签相关脑区。
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, index: int) -> None:
        self.canvas.set_emphasis(TAB_EMPHASIS.get(index))

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _toggle_rotate(self, checked: bool) -> None:
        self.canvas.set_auto_rotate(bool(checked))

    def _on_region_clicked(self, region_id: str) -> None:
        self.tabs.setCurrentIndex(0)
        self.canvas.focus_region(region_id)
        self.detail.show_region(region_id)

    def _on_isolate(self, region_id: str) -> None:
        if not region_id:
            self.legend.set_isolate(None)

    def _on_node_selected(self, payload: dict[str, Any]) -> None:
        kind = payload.get("type")
        if kind == "mem":
            mem = payload.get("memory") or {}
            self._selected_mem_ref = payload.get("ref")
            self.detail.show_memory(mem)
        elif kind == "ent":
            self.detail.show_entity(payload.get("ent") or {})
        elif kind == "fn":
            self.detail.show_fn(payload.get("fn") or {})
        elif kind == "hub":
            self.detail.show_region(str(payload.get("region") or ""))
        elif kind == "kind":
            self.detail.show_region("ltm")
        else:
            self.detail.show_overview(self._snapshot)
        self.tabs.setCurrentIndex(0)
        self._refresh_time_detail()

    def _on_entity_chip(self, name: str) -> None:
        ent = next((e for e in self._snapshot.get("entities", []) if str(e.get("name")) == name), None)
        if ent is not None:
            self.canvas.select_node(str(ent.get("ref", "")))
            self.detail.show_entity(ent)

    def _on_memory_chip(self, ref: str) -> None:
        mem = next((m for m in self._snapshot.get("memories", []) if str(m.get("ref")) == ref), None)
        if mem is not None:
            self.canvas.select_node(ref)
            self.detail.show_memory(mem)

    def _on_recall(self, query: str, session_type: str) -> None:
        result = recall_model.score_query(self._snapshot, query, session_type=session_type)
        self.recall.set_result(result)
        self.canvas.play_recall(result)

    def _refresh_time_detail(self) -> None:
        if self._selected_mem_ref is None:
            return
        mem = next((m for m in self._snapshot.get("memories", []) if str(m.get("ref")) == self._selected_mem_ref), None)
        if mem is None:
            return
        info = time_model.explain(mem, now_day=self.time_panel.slider.value())
        if info["never_freezes"]:
            self.time_panel.set_detail("该条豁免（核心 / 未了结约定），永不冻结——查到即解冻，原话不删。")
        else:
            self.time_panel.set_detail(
                f"S≈{info['S']:.1f}；按遗忘曲线再过约 {info['days_to_freeze']:.0f} 天可提取度跌破 0.5 → 冻结。")

    # ------------------------------------------------------------ 数据装配
    def reload(self) -> None:
        """现开只读句柄装配 snapshot（空库回退示例）→ 重建画布模型 + 刷新各面板。"""
        try:
            self._snapshot = map_snapshot.build_snapshot(
                config_dir=self._config_dir or Path("."),
                instance_id=self._instance_id,
                character=self._character,
                bus=self._bus,
            )
        except Exception:  # noqa: BLE001 - 装配失败退回纯示例，窗口不空白
            log.debug("[brain-map] build_snapshot 失败，退回示例", exc_info=True)
            from . import map_examples
            self._snapshot = map_examples.build_example_snapshot()
            map_snapshot.enrich_with_decay(self._snapshot, now_ms=_now_ms())
        self.canvas.set_snapshot(self._snapshot)
        self.legend.set_counts(self._snapshot.get("region_counts", {}))
        self.recall.set_sessions(self._snapshot.get("sessions", []))
        self.time_panel.set_series(time_model.series(self._snapshot))
        self.time_panel.set_projector(lambda day: time_model.project(self._snapshot, day))
        self.detail.show_overview(self._snapshot)
        self.source_label.setText(
            "· 示例数据（本机记忆库为空）" if self._snapshot.get("source") == "example" else "· 真实记忆数据")

    def _counts_provider(self) -> dict[str, int]:
        """存储区角标：ltm/graph 取真实条数、decay 取冻结数（都来自已装配 snapshot）。"""
        memories = self._snapshot.get("memories", [])
        return {
            "ltm": len(memories),
            "graph": len(self._snapshot.get("entities", [])),
            "decay": sum(1 for m in memories if m.get("frozen")),
        }

    # ------------------------------------------------------------ 窄屏 reflow
    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        narrow = self.width() < NARROW_WIDTH
        want = Qt.Vertical if narrow else Qt.Horizontal
        if self.splitter.orientation() != want:
            self.splitter.setOrientation(want)

    # ------------------------------------------------------------ bus / 生命周期
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._bus is not None:
            self.canvas.bind_bus(self._bus)
            self.canvas.refresh_counts()
            self.legend.set_counts(self._snapshot.get("region_counts", {}))

    def closeEvent(self, event) -> None:  # noqa: N802
        self.canvas.unbind_bus()
        super().closeEvent(event)


def _now_ms() -> float:
    import time as _time
    return _time.time() * 1000.0


__all__ = ["BrainMapDialog"]
