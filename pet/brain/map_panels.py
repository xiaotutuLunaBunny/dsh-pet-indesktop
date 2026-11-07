# -*- coding: utf-8 -*-
"""脑图窗口的四块面板：图例 / 详情 / 检索演示 / 时间推演（Qt，深色 token）。

这些是 :mod:`pet.brain.map_window` 组装的**展示层**，本身不读盘、不接 bus：数据都由
窗口把已装配好的 snapshot / 检索结果 / 推演序列灌进来。文案来自
:mod:`pet.brain.region_docs`（本地化职责，不抄 HTML 里本项目不存在的 bge‑m3/FTS5）。

视觉沿用项目深色小窗语言（卡片 12px 圆角 1px 边框、强调 ``#0a84ff``、按钮 7px 圆角、
不用 emoji、语义色点），见 ``.agents/skills/desktop-pet-ui-style``。窄屏适配
（图例转横条、面板转底部抽屉）由窗口侧布局切换承担，本模块只提供各自的最小尺寸与
横向 sizePolicy。
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from . import region_docs
from .constants import REGION_BY_ID, REGION_IDS

DAY_MIN = 0
DAY_MAX = 240


def _color_icon(color: str, size: int = 12) -> QIcon:
    """脑区/类别的语义色点（实心圆，非 emoji）：作为按钮图标与图例点。"""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pix)


class RegionLegend(QWidget):
    """左栏 13 区图例：色点 + 名 + 计数，点击选中、可「只看该区」互斥高亮。"""

    regionClicked = Signal(str)
    isolateToggled = Signal(str)  # 再次点同一区 → 取消互斥（传空串表示关闭）

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("brainLegend")
        self._buttons: dict[str, QPushButton] = {}
        self._counts: dict[str, int] = {}
        self._isolate: str | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(2)
        title = QLabel("脑区")
        title.setObjectName("panelTitle")
        layout.addWidget(title)
        for rid in REGION_IDS:
            meta = REGION_BY_ID.get(rid, {})
            btn = QPushButton(str(meta.get("name") or rid))
            btn.setObjectName("legendRow")
            btn.setCheckable(True)
            btn.setIcon(_color_icon(str(meta.get("color") or "#888888")))
            btn.setIconSize(QSize(12, 12))
            btn.setProperty("region", rid)
            btn.clicked.connect(lambda _checked=False, r=rid: self._on_click(r))
            self._buttons[rid] = btn
            layout.addWidget(btn)
        layout.addStretch(1)

    def _on_click(self, rid: str) -> None:
        if self._isolate == rid:
            self._isolate = None
            self.set_isolate(None)
            self.isolateToggled.emit("")
        else:
            self._isolate = rid
            self.set_isolate(rid)
            self.isolateToggled.emit(rid)
        self.regionClicked.emit(rid)

    def set_counts(self, counts: dict[str, int]) -> None:
        for rid, btn in self._buttons.items():
            n = int(counts.get(rid, 0) or 0)
            self._counts[rid] = n
            btn.setText(self._label(rid, n))

    def _label(self, rid: str, count: int) -> str:
        name = str(REGION_BY_ID.get(rid, {}).get("name") or rid)
        return f"{name}　{count}" if count else name

    def set_isolate(self, rid: str | None) -> None:
        self._isolate = rid
        for key, btn in self._buttons.items():
            btn.setChecked(key == rid)

    def active_region(self) -> str | None:
        return self._isolate


class DetailPanel(QScrollArea):
    """详情页签：按选中类型渲染卡片（总览 / 脑区 / 功能卡 / kind / 记忆 / 实体）。"""

    entityClicked = Signal(str)
    memoryClicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("brainDetail")
        self.setWidgetResizable(True)
        self._body = QWidget()
        self._layout = QVBoxLayout(self._body)
        self._layout.setContentsMargins(12, 12, 12, 12)
        self._layout.setSpacing(10)
        self._layout.addStretch(1)
        self.setWidget(self._body)

    # ------------------------------------------------------------ 渲染入口
    def clear(self) -> None:
        while self._layout.count() > 1:  # 留末尾 stretch
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def show_overview(self, snapshot: dict[str, Any]) -> None:
        self.clear()
        source = "示例数据" if snapshot.get("source") == "example" else "真实记忆"
        self._add_title("记忆脑图 · 总览")
        self._add_hint(f"数据源：{source}")
        card = self._card()
        grid = QGridLayout(card)
        mem = snapshot.get("memories", [])
        frozen = sum(1 for m in mem if m.get("frozen"))
        pairs = (
            ("记忆条目", str(len(mem))),
            ("其中冻结", str(frozen)),
            ("图谱实体", str(len(snapshot.get("entities", [])))),
            ("关系三元组", str(len(snapshot.get("relations", [])))),
            ("冲突对", str(len(snapshot.get("conflicts", [])))),
            ("脑区", str(len(REGION_IDS))),
        )
        for idx, (key, val) in enumerate(pairs):
            grid.addWidget(self._kv(key, val), idx // 2, idx % 2)
        self._insert(card)

    def show_region(self, region_id: str) -> None:
        self.clear()
        doc = region_docs.region_doc(region_id)
        self._add_title(doc["name"])
        self._add_hint(doc["desc"])
        for fn in doc["fns"]:
            self._insert(self._fn_card(fn))

    def show_fn(self, fn: dict[str, Any]) -> None:
        self.clear()
        self._insert(self._fn_card(fn))

    def show_memory(self, mem: dict[str, Any]) -> None:
        self.clear()
        self._add_title("记忆条目")
        card = self._card()
        v = QVBoxLayout(card)
        text = QLabel(str(mem.get("text", "")))
        text.setWordWrap(True)
        text.setProperty("role", "value")
        v.addWidget(text)
        from .map_layout import CAT_STYLE
        cat = str(mem.get("cat", "fact"))
        style = CAT_STYLE.get(cat, {"name": cat, "color": "#888888"})
        meta_bits = [
            f"类别 {style['name']}",
            f"层 {mem.get('layer', '')}",
            f"重要性 {mem.get('i0', 0):.2f}",
            f"可提取 R {mem.get('R', 0):.2f}",
            f"已放 {int(mem.get('age_days', 0))} 天",
        ]
        hint = QLabel(" · ".join(meta_bits))
        hint.setWordWrap(True)
        hint.setProperty("role", "label")
        v.addWidget(hint)
        state = QLabel("已冻结（不再自己冒出，查到即解冻；原话不删）" if mem.get("frozen")
                       else "活跃" + ("（豁免：核心/未了结约定）" if mem.get("exempt") else ""))
        state.setProperty("role", "stateFrozen" if mem.get("frozen") else "stateActive")
        v.addWidget(state)
        self._add_chips(v, [str(e) for e in (mem.get("entities") or [])], self.entityClicked)
        self._insert(card)

    def show_entity(self, ent: dict[str, Any]) -> None:
        self.clear()
        self._add_title(f"实体 · {ent.get('name', '')}")
        card = self._card()
        v = QVBoxLayout(card)
        refs = ent.get("mem_refs") or []
        hint = QLabel(f"类型 {ent.get('type', 'thing')} · 关联记忆 {len(refs)} 条")
        hint.setProperty("role", "label")
        v.addWidget(hint)
        self._add_chips(v, [str(r) for r in refs[:24]], self.memoryClicked)
        self._insert(card)

    # ------------------------------------------------------------ 小构件
    def _add_title(self, text: str) -> None:
        label = QLabel(text)
        label.setObjectName("panelTitle")
        self._insert(label)

    def _add_hint(self, text: str) -> None:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setProperty("role", "hint")
        self._insert(label)

    def _card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("detailCard")
        return card

    def _kv(self, key: str, val: str) -> QWidget:
        row = QFrame()
        grid = QGridLayout(row)
        grid.setContentsMargins(0, 0, 0, 0)
        k = QLabel(key)
        k.setProperty("role", "label")
        v = QLabel(val)
        v.setProperty("role", "value")
        grid.addWidget(k, 0, 0)
        grid.addWidget(v, 0, 1)
        return row

    def _fn_card(self, fn: dict[str, Any]) -> QFrame:
        card = self._card()
        v = QVBoxLayout(card)
        name = QLabel(str(fn.get("name", "")))
        name.setProperty("role", "fnName")
        v.addWidget(name)
        desc = QLabel(str(fn.get("desc", "")))
        desc.setWordWrap(True)
        desc.setProperty("role", "value")
        v.addWidget(desc)
        for pname, pval in fn.get("params", []) or []:
            row = QLabel(f"{pname}：{pval}")
            row.setProperty("role", "label")
            v.addWidget(row)
        src = fn.get("src")
        if src:
            code = QLabel(str(src))
            code.setProperty("role", "code")
            v.addWidget(code)
        return card

    def _add_chips(self, layout: QVBoxLayout, names: list[str], signal: Signal) -> None:
        if not names:
            return
        wrap = QWidget()
        flow = QHBoxLayout(wrap)
        flow.setContentsMargins(0, 0, 0, 0)
        flow.setSpacing(6)
        for name in names:
            chip = QPushButton(name)
            chip.setObjectName("chip")
            chip.clicked.connect(lambda _c=False, n=name: signal.emit(n))
            flow.addWidget(chip)
        flow.addStretch(1)
        layout.addWidget(wrap)

    def _insert(self, widget: QWidget) -> None:
        self._layout.insertWidget(self._layout.count() - 1, widget)


class RecallPanel(QWidget):
    """检索演示页签：选会话、输查询、看六步与各分量条、预览注入块。"""

    runRequested = Signal(str, str)  # (query, session_type)

    _EXAMPLES = ("小满喜欢吃什么", "那天下大雨的事", "考研复习的约定", "上次说好的火锅")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("brainRecall")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.session_combo = QComboBox()
        self.session_combo.addItem("私聊", "private")
        self.session_combo.addItem("群聊", "group")
        top.addWidget(QLabel("会话"))
        top.addWidget(self.session_combo)
        top.addStretch(1)
        layout.addLayout(top)

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("输入这一轮想问的话…")
        layout.addWidget(self.query_edit)

        self.run_btn = QPushButton("开始检索")
        self.run_btn.setProperty("accent", True)
        self.run_btn.clicked.connect(self._fire)
        layout.addWidget(self.run_btn)

        chips = QHBoxLayout()
        for text in self._EXAMPLES:
            chip = QPushButton(text)
            chip.setObjectName("chip")
            chip.clicked.connect(lambda _c=False, t=text: self.query_edit.setText(t))
            chips.addWidget(chip)
        chips.addStretch(1)
        layout.addLayout(chips)

        self.steps_box = QVBoxLayout()
        self._phase_names = _recall_phase_names()
        self._step_labels: list[QLabel] = []
        for phase in self._phase_names:
            label = QLabel("○ " + phase)
            label.setProperty("role", "step")
            self._step_labels.append(label)
            self.steps_box.addWidget(label)
        layout.addLayout(self.steps_box)

        self.hits_area = QScrollArea()
        self.hits_area.setWidgetResizable(True)
        self._hits_body = QWidget()
        self._hits_layout = QVBoxLayout(self._hits_body)
        self._hits_layout.setContentsMargins(0, 0, 0, 0)
        self._hits_layout.addStretch(1)
        self.hits_area.setWidget(self._hits_body)
        layout.addWidget(self.hits_area, 1)

        self.inject_label = QLabel("")
        self.inject_label.setWordWrap(True)
        self.inject_label.setProperty("role", "hint")
        layout.addWidget(self.inject_label)

    def set_sessions(self, sessions: list[dict[str, Any]]) -> None:
        self.session_combo.clear()
        for s in sessions:
            self.session_combo.addItem(str(s.get("name") or s.get("key")), str(s.get("type", "private")))
        if self.session_combo.count() == 0:
            self.session_combo.addItem("私聊", "private")

    def _session_type(self) -> str:
        data = self.session_combo.currentData()
        return str(data) if data in ("private", "group") else "private"

    def _fire(self) -> None:
        query = self.query_edit.text().strip()
        if query:
            self.runRequested.emit(query, self._session_type())

    def set_result(self, result: dict[str, Any]) -> None:
        # 步骤点亮：演示时六步全部置为已完成态。
        for idx, label in enumerate(self._step_labels):
            label.setText(("● " if idx < len(self._step_labels) else "○ ") + self._phase_names[idx])
        while self._hits_layout.count() > 1:
            item = self._hits_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        sem_note = "" if result.get("sem_configured") else "（语义路：未配置向量，恒 0）"
        header = QLabel(f"候选 {result.get('candidates', 0)} 条 · 命中 {len(result.get('hits', []))} 条 · 门槛 {result.get('min_score', 0):.2f}{sem_note}")
        header.setWordWrap(True)
        header.setProperty("role", "label")
        self._hits_layout.insertWidget(0, header)
        for hit in result.get("hits", []):
            self._hits_layout.insertWidget(self._hits_layout.count() - 1, self._hit_card(hit))
        lines = [str(h.get("text", "")) for h in result.get("hits", []) if not h.get("below")]
        self.inject_label.setText("注入预览：\n" + ("\n".join(f"- {t}" for t in lines) if lines else "（无过门槛的记忆）"))

    def _hit_card(self, hit: dict[str, Any]) -> QFrame:
        card = QFrame()
        card.setObjectName("detailCard")
        v = QVBoxLayout(card)
        title = QLabel(str(hit.get("text", ""))[:60])
        title.setWordWrap(True)
        title.setProperty("role", "value")
        v.addWidget(title)
        comp = hit.get("components", {})
        bar = self._component_bar(comp, hit.get("score", 0.0))
        v.addWidget(bar)
        flag = "（低于门槛）" if hit.get("below") else ""
        score = QLabel(f"总分 {hit.get('score', 0):.3f}{flag}")
        score.setProperty("role", "label")
        v.addWidget(score)
        return card

    def _component_bar(self, comp: dict[str, float], total: float) -> QWidget:
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        denom = max(1e-6, total)
        for key in ("kw", "sem", "imp", "rec", "graph", "intent"):
            value = float(comp.get(key, 0.0))
            if value <= 0:
                continue
            seg = QFrame()
            color = QColor(region_docs.RECALL_CHANNELS.get(key, {}).get("color", "#888888"))
            seg.setStyleSheet(f"background:{color.name()}; border-radius:2px;")
            seg.setFixedHeight(10)
            seg.setFixedWidth(max(4, int(220 * value / denom)))
            seg.setToolTip(f"{region_docs.RECALL_CHANNELS.get(key, {}).get('name', key)} {value:.3f}")
            row.addWidget(seg)
        row.addStretch(1)
        return widget


class TimePanel(QWidget):
    """时间推演页签：天数滑条 + 播放、活跃/冻结 tiles、折线、逐条未来态说明。"""

    dayChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("brainTime")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        row = QHBoxLayout()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(DAY_MIN, DAY_MAX)
        self.slider.setValue(0)
        self.slider.valueChanged.connect(lambda d: self._on_day(int(d)))
        row.addWidget(self.slider, 1)
        self.play_btn = QPushButton("播放")
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        layout.addLayout(row)

        self.day_label = QLabel("第 0 天")
        self.day_label.setProperty("role", "value")
        layout.addWidget(self.day_label)

        tiles = QHBoxLayout()
        self.active_tile = QLabel("活跃 0")
        self.active_tile.setObjectName("tileActive")
        self.frozen_tile = QLabel("冻结 0")
        self.frozen_tile.setObjectName("tileFrozen")
        tiles.addWidget(self.active_tile)
        tiles.addWidget(self.frozen_tile)
        tiles.addStretch(1)
        layout.addLayout(tiles)

        self.chart = _LineChart()
        self.chart.setMinimumHeight(160)
        layout.addWidget(self.chart, 1)

        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setProperty("role", "hint")
        layout.addWidget(self.detail)

        self._timer = QTimer(self)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._advance)
        self._project: Callable[[int], dict[str, Any]] | None = None

    def set_projector(self, projector: Callable[[int], dict[str, Any]]) -> None:
        """灌入 ``lambda day: time_model.project(snapshot, day)``：面板据此刷 tiles。"""
        self._project = projector

    def set_series(self, series: list[list[int]]) -> None:
        self.chart.set_series(series)

    def set_detail(self, text: str) -> None:
        self.detail.setText(text)

    def _on_day(self, day: int) -> None:
        self.day_label.setText(f"第 {day} 天")
        if self._project is not None:
            tiles = self._project(day).get("tiles", {})
            self.active_tile.setText(f"活跃 {tiles.get('active', 0)}")
            self.frozen_tile.setText(f"冻结 {tiles.get('frozen', 0)}")
        self.dayChanged.emit(day)

    def toggle_play(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.play_btn.setText("播放")
        else:
            if self.slider.value() >= DAY_MAX:
                self.slider.setValue(DAY_MIN)
            self._timer.start()
            self.play_btn.setText("暂停")

    def _advance(self) -> None:
        nxt = self.slider.value() + 4
        if nxt >= DAY_MAX:
            self.slider.setValue(DAY_MAX)
            self._timer.stop()
            self.play_btn.setText("播放")
        else:
            self.slider.setValue(nxt)


class _LineChart(QWidget):
    """0–240 天的活跃/冻结折线（QPainter 手绘，深色卡片底）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._series: list[list[int]] = []
        self.setObjectName("detailCard")

    def set_series(self, series: list[list[int]]) -> None:
        self._series = series
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        painter.setPen(QPen(QColor("#3a3a42")))
        painter.drawRect(rect)
        if not self._series:
            return
        total = max((row[1] + row[2]) for row in self._series) or 1
        max_day = self._series[-1][0] or 1
        w, h = rect.width(), rect.height()

        def point(day, value):
            x = rect.left() + w * (day / max_day)
            y = rect.bottom() - h * (value / total)
            return QPointF(x, y)

        for idx, color in ((1, "#ffe57a"), (2, "#8c90ff")):
            pen = QPen(QColor(color))
            pen.setWidthF(1.6)
            painter.setPen(pen)
            prev = None
            for row in self._series:
                cur = point(row[0], row[idx])
                if prev is not None:
                    painter.drawLine(prev, cur)
                prev = cur


def _recall_phase_names() -> list[str]:
    from . import recall_model
    return [f"{phase['name']}｜{phase['desc']}" for phase in recall_model.RECALL_PHASES]


__all__ = ["DetailPanel", "RecallPanel", "RegionLegend", "TimePanel"]
