# -*- coding: utf-8 -*-
"""对话轨迹视图（ChatWindow「轨迹」标签页）。

三栏布局对齐产品截图：顶部子标签（时长 / 轮次 / 调用 / 子调用）+ 搜索框，
其下时间线（输入 / 模型两行真实段），再下左侧步骤列表 + 右侧详情面板。

数据全部来自 :mod:`pet.chat.trajectory` 的纯派生结果——本模块只做呈现与交互，
不读盘、不改会话格式。样式内联自洽（不依赖窗口级 QSS 也能独立渲染），
颜色沿用窗口强调色。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QLineEdit,
    QAbstractItemView,
)

from .trajectory import (
    INPUT,
    MODEL,
    TrajectoryData,
    build_trajectory,
    format_duration,
    timeline_segments,
)

SUB_TABS = ("时长", "轮次", "调用", "子调用")
_DEFAULT_ACCENT = "#3994ff"
# 步骤来源 → 展示色（用户/桌宠/检索），与气泡角色语义一致
_SOURCE_LABEL = {"用户": "#2b75d6", "桌宠": _DEFAULT_ACCENT, "检索": "#7c5cff"}


@dataclass
class Step:
    """步骤列表里的一行：一条消息或一个子调用。"""

    turn_index: int
    step_no: int
    source: str          # 用户 / 桌宠 / 检索
    kind: str            # input / call / sub
    preview: str
    raw: str
    duration_s: float | None
    reasoning: str = ""
    activity: list[str] = field(default_factory=list)


def _clip(text: str, limit: int = 80) -> str:
    text = str(text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _build_steps(data: TrajectoryData) -> list[Step]:
    steps: list[Step] = []
    for turn in data.turns:
        no = 1
        if turn.user_msg is not None:
            content = str(getattr(turn.user_msg, "content", "") or "")
            steps.append(Step(turn.index, no, "用户", "input", _clip(content), content, None))
            no += 1
        if turn.assistant_msg is not None:
            content = str(getattr(turn.assistant_msg, "content", "") or "")
            reasoning = str(getattr(turn.assistant_msg, "reasoning", "") or "")
            steps.append(Step(
                turn.index, no, "桌宠", "call", _clip(content), content,
                turn.duration_s, reasoning, list(turn.sub_calls),
            ))
            no += 1
        for line in turn.sub_calls:
            steps.append(Step(turn.index, no, "检索", "sub", _clip(line), str(line), None))
            no += 1
    return steps


def rows_for_mode(data: TrajectoryData, mode: str, query: str = "") -> list[Step]:
    """按子标签与搜索词过滤步骤列表（纯函数，供视图与测试共用）。"""
    steps = _build_steps(data)
    if mode == "轮次":
        # 每轮一条代表行：优先助手调用，否则用户输入
        picked: list[Step] = []
        by_turn: dict[int, list[Step]] = {}
        for step in steps:
            by_turn.setdefault(step.turn_index, []).append(step)
        for turn in data.turns:
            group = by_turn.get(turn.index, [])
            rep = next((s for s in group if s.kind == "call"), None) or next(
                (s for s in group if s.kind == "input"), None)
            if rep is not None:
                picked.append(rep)
        steps = picked
    elif mode == "调用":
        steps = [s for s in steps if s.kind == "call"]
    elif mode == "子调用":
        steps = [s for s in steps if s.kind == "sub"]

    needle = str(query or "").strip().lower()
    if needle:
        steps = [s for s in steps if needle in s.raw.lower() or needle in s.preview.lower()]
    return steps


# ---------------------------------------------------------------- 时间线


class TimelineGantt(QWidget):
    """两行甘特：输入（瞬时刻度）/ 模型（生成段）。横轴按会话总时长归一。"""

    segment_clicked = Signal(int)  # turn_index

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("trajectory-timeline")
        self._segments: list = []
        self._total_s = 0.0
        self._accent = QColor(_DEFAULT_ACCENT)
        self._selected_turn = 0
        self.setMinimumHeight(74)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_accent(self, color: str) -> None:
        self._accent = QColor(color if QColor(color).isValid() else _DEFAULT_ACCENT)
        self.update()

    def set_data(self, segments: list, total_s: float | None) -> None:
        self._segments = list(segments)
        # 归一基准：优先用传入总时长，退化到最晚段右端，避免除零
        span = total_s if (total_s and total_s > 0) else max((s.end_s for s in self._segments), default=0.0)
        self._total_s = max(span, 0.0)
        self.update()

    def set_selected_turn(self, turn_index: int) -> None:
        self._selected_turn = int(turn_index)
        self.update()

    def _lane_geometry(self) -> tuple[float, float, float]:
        label_w = 46.0
        left = label_w
        right = self.width() - 10.0
        return left, max(1.0, right - left), label_w

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        left, track_w, label_w = self._lane_geometry()
        lanes = [("输入", 16.0), ("模型", 44.0)]
        bar_h = 12.0
        painter.setFont(QFont(self.font().family(), 9))

        # 轨道底纹
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(128, 128, 128, 22))
        for _, top in lanes:
            painter.drawRoundedRect(QRectF(left, top, track_w, bar_h), 3.0, 3.0)

        def x_of(seconds: float) -> float:
            if self._total_s <= 0:
                return left
            ratio = max(0.0, min(1.0, seconds / self._total_s))
            return left + ratio * track_w

        for seg in self._segments:
            if seg.kind == INPUT:
                x = x_of(seg.start_s)
                color = QColor("#2b75d6") if seg.turn_index != self._selected_turn else self._accent
                painter.setPen(QPen(color, 2.0))
                painter.drawLine(QPointF(x, 12.0), QPointF(x, 30.0))
            elif seg.kind == MODEL:
                x0 = x_of(seg.start_s)
                x1 = x_of(seg.end_s)
                if x1 - x0 < 2.0:
                    x1 = x0 + 2.0
                color = self._accent if seg.turn_index != self._selected_turn else self._accent.darker(130)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(x0, 44.0, x1 - x0, bar_h), 3.0, 3.0)

        # 行标签
        painter.setPen(QColor(128, 128, 128))
        for name, top in lanes:
            painter.drawText(QRectF(0, top - 2, label_w - 4, bar_h + 4),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._segments or self._total_s <= 0:
            return
        left, track_w, _ = self._lane_geometry()
        ratio = max(0.0, min(1.0, (event.position().x() - left) / track_w))
        seconds = ratio * self._total_s
        # 命中：最近的 model 段（其起点 <= seconds），否则最近的任意段
        best = None
        best_gap = float("inf")
        for seg in self._segments:
            if seg.kind == MODEL and seg.start_s <= seconds <= max(seg.end_s, seg.start_s + 1e-6):
                best = seg
                break
            gap = min(abs(seg.start_s - seconds), abs(seg.end_s - seconds))
            if gap < best_gap:
                best_gap = gap
                best = seg
        if best is not None:
            self.segment_clicked.emit(best.turn_index)


# ---------------------------------------------------------------- 步骤列表


class _StepRow(QFrame):
    """步骤列表里的一行：轮次徽标 + 来源图标 + 预览 + 时长。"""

    def __init__(self, step: Step, parent=None):
        super().__init__(parent)
        self.step = step
        self.setObjectName("trajectory-step-row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 10, 6)
        layout.setSpacing(8)

        badge = QLabel(f"#{step.turn_index}")
        badge.setObjectName("trajectory-step-badge")
        badge.setFixedWidth(26)
        layout.addWidget(badge)

        mark = QLabel(step.source[:1])
        mark.setObjectName("trajectory-step-mark")
        mark.setProperty("source", step.source)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(22, 22)
        layout.addWidget(mark)

        text = QLabel(step.preview or "（空）")
        text.setObjectName("trajectory-step-text")
        text.setWordWrap(False)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(text, 1)

        dur = QLabel(format_duration(step.duration_s))
        dur.setObjectName("trajectory-step-duration")
        layout.addWidget(dur)


class StepListWidget(QListWidget):
    """步骤列表：每行一个自定义 `_StepRow`，选中发 `step_selected`。"""

    step_selected = Signal(object)  # Step | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("trajectory-step-list")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSpacing(2)
        self._rows: list[Step] = []
        self.currentItemChanged.connect(self._emit_selected)

    def set_rows(self, rows: list[Step]) -> None:
        self._rows = list(rows)
        self.clear()
        for index, step in enumerate(self._rows):
            item = QListWidgetItem(self)
            row = _StepRow(step, self)
            item.setSizeHint(row.sizeHint())
            self.addItem(item)
            self.setItemWidget(item, row)
            item.setData(Qt.ItemDataRole.UserRole, index)
        if not self._rows:
            placeholder = QListWidgetItem("（无匹配步骤）", self)
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)

    def current_step(self) -> Step | None:
        item = self.currentItem()
        if item is None:
            return None
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is None or not (0 <= int(index) < len(self._rows)):
            return None
        return self._rows[int(index)]

    def select_turn(self, turn_index: int) -> None:
        for row, step in enumerate(self._rows):
            if step.turn_index == turn_index:
                self.setCurrentRow(row)
                return

    def _emit_selected(self, current, _previous) -> None:
        self.step_selected.emit(self.current_step() if current is not None else None)


# ---------------------------------------------------------------- 详情面板


class DetailInspector(QFrame):
    """右侧详情：子标签 概述 / 预览 / 原始内容 / 来源，展示选中步骤。"""

    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("trajectory-inspector")
        self.setFrameShape(QFrame.Shape.NoFrame)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.head_badge = QLabel("")
        self.head_badge.setObjectName("trajectory-inspector-title")
        header.addWidget(self.head_badge)
        header.addStretch(1)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("trajectory-inspector-close")
        self.close_button.setText("✕")
        self.close_button.setToolTip("关闭详情")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.closed)
        header.addWidget(self.close_button)
        root.addLayout(header)

        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self._tab_buttons: dict[str, QToolButton] = {}
        self._body = QStackedLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        pages: list[tuple[str, QWidget]] = []
        for name in ("概述", "预览", "原始内容", "来源"):
            button = QToolButton(self)
            button.setObjectName("trajectory-inspector-tab")
            button.setText(name)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, n=name: self._select_tab(n))
            tabs.addWidget(button)
            self._tab_buttons[name] = button
            page = self._make_page(name)
            pages.append((name, page))
            self._body.addWidget(page)
        root.addLayout(tabs)
        root.addLayout(self._body, 1)
        self._pages = dict(pages)
        self._select_tab("概述")
        self.show_empty()

    def _make_page(self, name: str) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        if name == "概述":
            self.overview = QFrame(page)
            self.overview.setObjectName("trajectory-overview")
            grid = QVBoxLayout(self.overview)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            self.field_source = self._field(grid, "来源")
            self.field_status = self._field(grid, "状态")
            self.field_duration = self._field(grid, "时长")
            layout.addWidget(self.overview)
            preview_caption = QLabel("预览")
            preview_caption.setObjectName("trajectory-caption")
            layout.addWidget(preview_caption)
            self.overview_preview = QLabel("—")
            self.overview_preview.setObjectName("trajectory-preview")
            self.overview_preview.setWordWrap(True)
            self.overview_preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            layout.addWidget(self.overview_preview, 1)
        elif name == "预览":
            self.preview_text = self._scroll_text(page, "trajectory-raw")
        elif name == "原始内容":
            self.raw_text = self._scroll_text(page, "trajectory-raw")
        else:  # 来源
            self.source_text = self._scroll_text(page, "trajectory-raw")
        return page

    @staticmethod
    def _field(grid, label_text: str) -> QLabel:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        cap = QLabel(label_text)
        cap.setObjectName("trajectory-field-label")
        cap.setFixedWidth(48)
        value = QLabel("—")
        value.setObjectName("trajectory-field-value")
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(cap)
        row.addWidget(value, 1)
        grid.addLayout(row)
        return value

    @staticmethod
    def _scroll_text(page: QWidget, object_name: str) -> QLabel:
        scroll = QScrollArea(page)
        scroll.setObjectName("trajectory-text-scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        label = QLabel("—")
        label.setObjectName(object_name)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        label.setContentsMargins(2, 2, 8, 2)
        scroll.setWidget(label)
        outer = page.layout()
        outer.addWidget(scroll, 1)
        return label

    def _select_tab(self, name: str) -> None:
        for key, button in self._tab_buttons.items():
            button.setChecked(key == name)
        self._body.setCurrentWidget(self._pages[name])

    def show_empty(self) -> None:
        self.head_badge.setText("选择步骤查看详情")
        for value in (self.field_source, self.field_status, self.field_duration):
            value.setText("—")
        self.overview_preview.setText("—")
        self.preview_text.setText("—")
        self.raw_text.setText("—")
        self.source_text.setText("—")

    def show_step(self, step: Step | None) -> None:
        if step is None:
            self.show_empty()
            return
        self.head_badge.setText(f"{step.source} · 第 {step.turn_index} 轮 · 第 {step.step_no} 步")
        self.field_source.setText(step.source)
        self.field_status.setText("已完成")
        self.field_duration.setText(format_duration(step.duration_s))
        self.overview_preview.setText(step.raw or "—")
        self.preview_text.setText(_clip(step.raw, 400) or "—")
        raw = step.raw
        if step.kind == "call" and step.reasoning:
            raw = f"{raw}\n\n【深度思考】\n{step.reasoning}"
        if step.activity:
            raw = f"{raw}\n\n【检索/子调用】\n" + "\n".join(step.activity)
        self.raw_text.setText(raw or "—")
        self.source_text.setText(
            f"来源：{step.source}\n轮次：第 {step.turn_index} 轮 · 第 {step.step_no} 步\n类型：{step.kind}")


# ---------------------------------------------------------------- 顶层视图


class TrajectoryView(QWidget):
    """「轨迹」标签页主体：子标签 + 搜索 + 时间线 + 步骤列表 + 详情面板。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("trajectory-view")
        self._mode = "时长"
        self._data = build_trajectory(_EmptySession())
        self._session = None

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        # 顶部：子标签 + 搜索 + 汇总
        top = QHBoxLayout()
        top.setSpacing(6)
        self.sub_tab_buttons: dict[str, QToolButton] = {}
        for name in SUB_TABS:
            button = QToolButton(self)
            button.setObjectName("trajectory-subtab")
            button.setText(name)
            button.setCheckable(True)
            button.setChecked(name == self._mode)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, n=name: self.set_mode(n))
            top.addWidget(button)
            self.sub_tab_buttons[name] = button
        top.addStretch(1)
        self.summary_label = QLabel("", self)
        self.summary_label.setObjectName("trajectory-summary")
        top.addWidget(self.summary_label)
        self.search = QLineEdit(self)
        self.search.setObjectName("trajectory-search")
        self.search.setPlaceholderText("搜索")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(180)
        self.search.textChanged.connect(self._refresh_list)
        top.addWidget(self.search)
        root.addLayout(top)

        self.timeline = TimelineGantt(self)
        self.timeline.segment_clicked.connect(self.step_list_select_turn)
        root.addWidget(self.timeline)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.step_list = StepListWidget(self)
        self.inspector = DetailInspector(self)
        self.step_list.step_selected.connect(self.inspector.show_step)
        self.inspector.closed.connect(self._clear_selection)
        body.addWidget(self.step_list, 3)
        body.addWidget(self.inspector, 2)
        root.addLayout(body, 1)

        self._apply_style()

    # ------------------------------------------------------------ 数据

    def set_session(self, session) -> None:
        """按会话重建轨迹数据、时间线与步骤列表。"""
        self._session = session
        self._data = build_trajectory(session)
        self.timeline.set_data(timeline_segments(session, self._data), self._data.total_duration_s)
        self._refresh_list()

    def set_accent(self, color: str) -> None:
        self._accent = color
        self.timeline.set_accent(color)

    @property
    def data(self) -> TrajectoryData:
        return self._data

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode not in SUB_TABS:
            return
        self._mode = mode
        for name, button in self.sub_tab_buttons.items():
            button.setChecked(name == mode)
        self._refresh_list()

    def step_list_select_turn(self, turn_index: int) -> None:
        self.step_list.select_turn(turn_index)

    # ------------------------------------------------------------ 内部

    def _refresh_list(self) -> None:
        rows = rows_for_mode(self._data, self._mode, self.search.text())
        self.step_list.set_rows(rows)
        self.summary_label.setText(
            f"{len(self._data.turns)} 轮 · {self._data.call_count} 调用 · "
            f"{self._data.sub_call_count} 子调用 · 总时长 {format_duration(self._data.total_duration_s)}")
        if rows:
            self.step_list.setCurrentRow(0)
        else:
            self.inspector.show_step(None)

    def _clear_selection(self) -> None:
        self.step_list.clearSelection()
        self.inspector.show_step(None)

    def _apply_style(self) -> None:
        accent = getattr(self, "_accent", _DEFAULT_ACCENT)
        self.setStyleSheet(f"""
            QWidget#trajectory-view {{ background: transparent; }}
            QToolButton#trajectory-subtab {{
                border: 1px solid #e2e4e8; border-radius: 7px; padding: 4px 12px;
                background: #ffffff; color: #252525; font-size: 12px;
            }}
            QToolButton#trajectory-subtab:checked {{
                border-color: {accent}; color: {accent}; font-weight: 600;
            }}
            QLabel#trajectory-summary {{ color: #777777; font-size: 11px; }}
            QLineEdit#trajectory-search {{
                border: 1px solid #e2e4e8; border-radius: 7px; padding: 4px 10px;
                background: #ffffff; color: #252525;
            }}
            QWidget#trajectory-timeline {{ background: transparent; }}
            QListWidget#trajectory-step-list {{
                background: #ffffff; border: 1px solid #e2e4e8; border-radius: 12px;
            }}
            QListWidget#trajectory-step-list::item {{ border: none; }}
            QListWidget#trajectory-step-list::item:selected {{ background: #eef4ff; }}
            QFrame#trajectory-step-row {{ background: transparent; }}
            QLabel#trajectory-step-badge {{ color: #9a9aa3; font-size: 11px; }}
            QLabel#trajectory-step-mark {{
                color: #ffffff; border-radius: 11px; font-size: 11px; font-weight: 600;
            }}
            QLabel#trajectory-step-mark[source="用户"] {{ background: #2b75d6; }}
            QLabel#trajectory-step-mark[source="桌宠"] {{ background: {accent}; }}
            QLabel#trajectory-step-mark[source="检索"] {{ background: #7c5cff; }}
            QLabel#trajectory-step-text {{ color: #252525; font-size: 13px; }}
            QLabel#trajectory-step-duration {{ color: #777777; font-size: 11px; }}
            QFrame#trajectory-inspector {{
                background: #fbfbfd; border: 1px solid #e2e4e8; border-radius: 12px;
            }}
            QLabel#trajectory-inspector-title {{ color: #2b2b2b; font-size: 13px; font-weight: 600; }}
            QToolButton#trajectory-inspector-close {{
                border: none; background: transparent; color: #9a9aa3; font-size: 14px;
            }}
            QToolButton#trajectory-inspector-tab {{
                border: none; background: transparent; padding: 3px 8px;
                color: #777777; font-size: 12px;
            }}
            QToolButton#trajectory-inspector-tab:checked {{ color: {accent}; font-weight: 600; }}
            QLabel#trajectory-caption {{ color: #777777; font-size: 11px; }}
            QLabel#trajectory-field-label {{ color: #777777; font-size: 12px; }}
            QLabel#trajectory-field-value {{ color: #252525; font-size: 12px; }}
            QLabel#trajectory-preview {{ color: #252525; font-size: 13px; }}
            QLabel#trajectory-raw {{ color: #252525; font-size: 12px; }}
            QScrollArea#trajectory-text-scroll {{ background: transparent; }}
        """)


class _EmptySession:
    """构造初值用的空会话替身（无 messages → 空轨迹）。"""

    messages: list = []
