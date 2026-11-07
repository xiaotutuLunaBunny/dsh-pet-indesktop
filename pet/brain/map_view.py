# -*- coding: utf-8 -*-
"""记忆脑图的 Qt 原生 widget（对齐源 ``public/brain.html`` 的 WebGL 脑图，用
``QGraphicsView`` 重写）。

画布上没有 3D：13 个脑区是带圆角的胶囊节点，按「感知在左、加工在中、表达在右」
的静态布局摆放；脑区之间按 :data:`pet.brain.constants.FLOWS` 画连线；每当
:mod:`pet.brain.bus` 投来一个事件，就在对应脑区里闪一个光点（可随 TTL 淡出）。
``ltm`` / ``graph`` / ``decay`` 三个"有真实存储"的脑区可用注入的快照回调把真实
节点数显示成角标——widget 本身**不构造任何存储**，只在门控激活后由挂点把 provider
接上。

三条纪律：

- **主路径零影响**：不 ``bind_bus`` 就只是一个静态示意图；订阅的是 ``feed`` 里
  ``active()``（连着窗口才组装原文）之后的 queued 信号，没窗口时根本不会投递；
- **门控**：`is_active` 默认接 :func:`pet.feature_activation.is_active`
  （``memory_brain`` 未注册/未激活 → 关闭时连信号都不接），与其余功能模块同源；
- **无原文残留**：光点只按 ``region`` 落位、只带 ``nodes`` 编号做删除跟随，从不
  保存事件 ``data`` 里的正文；删档 ``drop`` 时按编号清掉相关光点。

本模块是脑图包里的 Qt 边界（可 import Qt），被 :mod:`pet.brain.bus` 反向消费的
关系不存在——它订阅 bus，bus 不认识它。
"""
from __future__ import annotations

import logging
import math
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                           QPen)
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsScene, QGraphicsView, QWidget)

from .. import feature_activation as _fa
from .bus import BrainBus
from .constants import FLOWS, REGION_BY_ID, REGION_IDS

log = logging.getLogger(__name__)

#: 画布逻辑尺寸（脑区中心都落在这个坐标系里，与 widget 实际像素无关）。
CANVAS_W = 1000.0
CANVAS_H = 760.0
#: 胶囊默认尺寸（宽 × 高，逻辑单位）。
CAPSULE_W = 150.0
CAPSULE_H = 62.0
#: 光点半径（逻辑单位）。
POINT_R = 8.0
#: 单个脑区同时最多保留的光点数（超出丢最旧的，防长跑图堆内存）。
MAX_POINTS_PER_REGION = 24

#: 脑区静态布局中心（感知在左、加工在中、表达在右）。坐标是"设计常量"，测试据此
#: 断言光点落进正确的脑区，所以它必须与 REGIONS 的 id 一一对应、缺一不可。
REGION_LAYOUT: dict[str, tuple[float, float]] = {
    "input": (90.0, 380.0),
    "vision": (90.0, 170.0),
    "audio": (90.0, 590.0),
    "working": (320.0, 380.0),
    "hippo": (320.0, 180.0),
    "limbic": (320.0, 590.0),
    "graph": (540.0, 120.0),
    "ltm": (540.0, 300.0),
    "core": (540.0, 470.0),
    "decay": (540.0, 630.0),
    "life": (770.0, 210.0),
    "output": (770.0, 470.0),
    "introspect": (770.0, 640.0),
}

#: 展示真实节点角标的脑区（其余脑区只显示活动计数）。
STORAGE_REGIONS = ("ltm", "graph", "decay")


def _capsule_rect(center: tuple[float, float]) -> QRectF:
    cx, cy = center
    return QRectF(cx - CAPSULE_W / 2.0, cy - CAPSULE_H / 2.0, CAPSULE_W, CAPSULE_H)


def _capsule_path(rect: QRectF) -> QPainterPath:
    """胶囊（stadium）外轮廓：半径 = 高度的一半，两端是半圆。"""
    radius = rect.height() / 2.0
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


class RegionCapsule(QGraphicsItem):
    """一个脑区胶囊：圆角外形 + 显示名 + 活动/节点角标 + 命中闪烁底色。"""

    def __init__(self, region_id: str, center: tuple[float, float], parent=None) -> None:
        super().__init__(parent)
        self.region_id = region_id
        meta = REGION_BY_ID.get(region_id, {})
        self.display_name = str(meta.get("name") or region_id)
        self.base_color = QColor(str(meta.get("color") or "#888888"))
        self._rect = _capsule_rect(center)
        self._path = _capsule_path(self._rect)
        self._center = QPointF(center[0], center[1])
        self._activity = 0        # 今日事件数（feed.region_counts 灌入）
        self._node_count: int | None = None  # 真实节点数（仅存储脑区）
        self._flash = 0.0         # 0..1 命中闪烁强度，随时间回落

    # ------------------------------------------------------------ 几何
    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt 命名
        return self._rect.adjusted(-4, -4, 4, 4)

    def center(self) -> QPointF:
        return self._center

    def rect(self) -> QRectF:
        return QRectF(self._rect)

    # ------------------------------------------------------------ 状态注入
    def set_activity(self, count: int) -> None:
        try:
            self._activity = max(0, int(count))
        except (TypeError, ValueError):
            self._activity = 0
        self.update()

    def set_node_count(self, count: object) -> None:
        self._node_count = None if count is None else max(0, int(count))
        self.update()

    def pulse(self, amount: float = 1.0) -> None:
        self._flash = min(1.0, self._flash + max(0.0, float(amount)))
        self.update()

    def decay_flash(self, factor: float) -> None:
        self._flash = max(0.0, self._flash * factor)
        if self._flash < 0.01:
            self._flash = 0.0
        self.update()

    # ------------------------------------------------------------ 绘制
    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = QColor(self.base_color)
        # 闪烁时更亮：往白一点插值，静态时低饱和。
        glow = color.lighter(115 + int(60 * self._flash))
        fill = QColor(color)
        fill.setAlphaF(0.16 + 0.5 * self._flash)
        gradient = QLinearGradient(self._rect.topLeft(), self._rect.bottomLeft())
        gradient.setColorAt(0.0, glow)
        gradient.setColorAt(1.0, color.darker(120))
        painter.setBrush(fill)
        painter.setPen(QPen(gradient, 2.0 + 1.5 * self._flash))
        painter.drawPath(self._path)

        # 显示名（居中偏上）
        painter.setPen(QPen(QColor("#101018")))
        font = QFont(painter.font())
        font.setPointSizeF(max(11.0, CAPSULE_H * 0.24))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(self._rect, Qt.AlignHCenter | Qt.AlignVCenter, self.display_name)

        # 角标：活动数 + 存储脑区的节点数
        badge_bits: list[str] = []
        if self._activity:
            badge_bits.append(f"{self._activity}")
        if self._node_count is not None:
            badge_bits.append(f"n={self._node_count}")
        if badge_bits:
            font.setBold(False)
            font.setPointSizeF(max(9.0, CAPSULE_H * 0.17))
            painter.setFont(font)
            painter.setPen(QPen(QColor("#5a5a66")))
            badge_rect = QRectF(self._rect.left(), self._rect.bottom() - 16,
                                self._rect.width(), 14)
            painter.drawText(badge_rect, Qt.AlignHCenter | Qt.AlignVCenter,
                             " · ".join(badge_bits))


class BrainMapWidget(QGraphicsView):
    """记忆脑图 widget（QGraphicsView）。

    构造即建好 13 脑区 + 连线的静态示意；是否接实时事件由 :meth:`bind_bus` 决定
    （受 ``is_active`` 门控）。``snapshot_provider`` 若给出，:meth:`refresh_counts`
    会拉真实节点数刷新存储脑区角标。
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        is_active: Callable[[str], bool] | None = None,
        snapshot_provider: Callable[[], dict] | None = None,
        point_ttl_ms: int = 1600,
        feature_id: str = "memory_brain",
    ) -> None:
        super().__init__(parent)
        self._active_fn = is_active if is_active is not None else _fa.is_active
        self._feature_id = feature_id
        self._snapshot_provider = snapshot_provider
        self._point_ttl_ms = max(0, int(point_ttl_ms))
        self._bus: BrainBus | None = None
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._scene.setSceneRect(0, 0, CANVAS_W, CANVAS_H)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setBackgroundBrush(QColor("#101018"))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self._region_items: dict[str, RegionCapsule] = {}
        self._points: list[QGraphicsEllipseItem] = []
        self._flow_items: list[QGraphicsPathItem] = []
        self._build_scene()

    # ------------------------------------------------------------ 场景搭建
    def _build_scene(self) -> None:
        self._scene.clear()
        self._region_items = {}
        self._points = []
        self._flow_items = []
        # 连线先画（在胶囊下层）。
        for src, dst, _label in FLOWS:
            s_item = REGION_LAYOUT.get(src)
            d_item = REGION_LAYOUT.get(dst)
            if s_item is None or d_item is None:
                continue
            path = QPainterPath(QPointF(s_item[0], s_item[1]))
            path.lineTo(QPointF(d_item[0], d_item[1]))
            pen = QPen(QColor(120, 130, 160, 90))
            pen.setWidthF(1.4)
            item = self._scene.addPath(path, pen)
            self._flow_items.append(item)
        # 再放脑区胶囊。
        for region_id in REGION_IDS:
            center = REGION_LAYOUT.get(region_id)
            if center is None:
                continue
            capsule = RegionCapsule(region_id, center)
            self._scene.addItem(capsule)
            self._region_items[region_id] = capsule

    # ------------------------------------------------------------ 坐标查询
    def region_scene_rect(self, region_id: str) -> QRectF:
        """脑区在场景坐标里的矩形（测试据此断言光点落位）。未知脑区返回空矩形。"""
        item = self._region_items.get(region_id)
        if item is None:
            return QRectF()
        return item.rect()

    def region_ids(self) -> tuple[str, ...]:
        return tuple(self._region_items)

    # ------------------------------------------------------------ 事件订阅
    def bind_bus(self, bus: BrainBus | None) -> None:
        """接/断实时事件。门控关闭或传 None → 断开；断开时不 detach 计数之外的东西。

        连接是 queued（跨线程信号纪律）：后台 ``emit`` 落在 GUI 线程执行本 widget
        的 :meth:`handle_event`。
        """
        if self._bus is bus:
            return
        if self._bus is not None:
            try:
                self._bus.eventEmitted.disconnect(self.handle_event)
            except (RuntimeError, TypeError):
                pass
            self._detach_viewer()
            self._bus = None
        if bus is None or not self._feature_active():
            return
        self._bus = bus
        bus.eventEmitted.connect(self.handle_event, Qt.QueuedConnection)
        bus.attach()
        self.refresh_counts()

    def unbind_bus(self) -> None:
        self.bind_bus(None)

    def _detach_viewer(self) -> None:
        try:
            if self._bus is not None:
                self._bus.detach()
        except Exception:  # noqa: BLE001 - 断开失败不影响 widget 生命周期
            log.debug("[brain-map] detach 失败", exc_info=True)

    def _feature_active(self) -> bool:
        try:
            return bool(self._active_fn(self._feature_id))
        except Exception:  # noqa: BLE001 - 门控读失败按关闭处理（保守）
            return False

    # ------------------------------------------------------------ 事件处理
    def handle_event(self, payload: dict) -> None:
        """处理 bus 投来的一个事件（普通事件 or 删除跟随）。绝不抛。"""
        try:
            if not isinstance(payload, dict):
                return
            if payload.get("drop"):
                self._handle_drop(payload)
                return
            region = str(payload.get("region") or "")
            capsule = self._region_items.get(region)
            if capsule is None:
                return
            capsule.pulse(0.9)
            self._spawn_point(region, payload)
        except Exception:  # noqa: BLE001 - 旁路可视化出错只告警
            log.warning("[brain-map] 处理事件失败", exc_info=True)

    def _spawn_point(self, region: str, payload: dict) -> None:
        capsule = self._region_items.get(region)
        if capsule is None:
            return
        center = capsule.center()
        # 用事件 id 造一个确定性的散开偏移，光点不重叠且可复现。
        ident = payload.get("id")
        angle = (float(ident) if isinstance(ident, (int, float)) else 0.0) * 0.7
        radius = 10.0 + (abs(angle) % 14.0)
        pos = QPointF(center.x() + radius * math.cos(angle),
                      center.y() + radius * math.sin(angle) * 0.5)
        color = QColor(capsule.base_color).lighter(150)
        item = self._scene.addEllipse(pos.x() - POINT_R, pos.y() - POINT_R,
                                      POINT_R * 2, POINT_R * 2)
        item.setPen(Qt.NoPen)
        item.setBrush(color)
        item.setData(0, region)
        nodes = payload.get("nodes")
        item.setData(1, list(nodes) if isinstance(nodes, (list, tuple)) else [])
        self._points.append(item)
        # 超量先丢最旧，避免长跑把内存堆起来。
        while len(self._points) > MAX_POINTS_PER_REGION * max(1, len(self._region_items)):
            self._remove_point(self._points[0])
        if self._point_ttl_ms > 0:
            QTimer.singleShot(self._point_ttl_ms, lambda pt=item: self._fade_point(pt))

    def _fade_point(self, point: QGraphicsEllipseItem) -> None:
        self._remove_point(point)

    def _remove_point(self, point: QGraphicsEllipseItem) -> None:
        if point in self._points:
            self._points.remove(point)
        try:
            self._scene.removeItem(point)
        except (RuntimeError, ValueError):
            pass

    def _handle_drop(self, payload: dict) -> None:
        """删除跟随：清掉带这些编号（或该会话整条 key + reload）的光点。"""
        raw_nodes = payload.get("nodes")
        nodes = set(str(x) for x in raw_nodes) if isinstance(raw_nodes, (list, tuple)) else set()
        for point in list(self._points):
            carried = point.data(1)
            carried_set = set(carried) if isinstance(carried, list) else set()
            if nodes and (nodes & carried_set):
                self._remove_point(point)
            elif payload.get("reload"):
                self._remove_point(point)

    # ------------------------------------------------------------ 刷新
    def refresh_counts(self) -> None:
        """把真实节点数刷新到存储脑区角标（快照来自注入 provider；provider 缺省跳过）。

        provider 抛异常只跳过这一帧，绝不影响可视化本身——与全脑图「旁路不抛」一致。
        """
        if self._snapshot_provider is None:
            return
        try:
            snapshot = self._snapshot_provider() or {}
        except Exception:  # noqa: BLE001
            log.debug("[brain-map] 快照刷新失败", exc_info=True)
            return
        if not isinstance(snapshot, dict):
            return
        for region_id in STORAGE_REGIONS:
            capsule = self._region_items.get(region_id)
            if capsule is None:
                continue
            if region_id in snapshot:
                capsule.set_node_count(snapshot.get(region_id))

    def set_activity_counts(self, counts: dict) -> None:
        """把 feed 的今日脑区事件数灌进来（诊断/回放静态渲染用）。"""
        if not isinstance(counts, dict):
            return
        for region_id, capsule in self._region_items.items():
            capsule.set_activity(counts.get(region_id, 0))

    def active_point_count(self, region: str | None = None) -> int:
        """当前画布上的光点数（给定脑区则只数该脑区）——测试据此断言落位。"""
        if region is None:
            return len(self._points)
        return sum(1 for p in self._points if p.data(0) == region)

    def point_inside_region(self, region: str) -> bool:
        """最近一个该脑区的光点是否落在脑区胶囊矩形内（测试用几何断言）。"""
        rect = self.region_scene_rect(region)
        if rect.isNull():
            return False
        for point in reversed(self._points):
            if point.data(0) == region:
                return rect.contains(point.boundingRect().center())
        return False

    # ------------------------------------------------------------ 只读访问器（测试/诊断）
    def node_count_for(self, region: str) -> int | None:
        item = self._region_items.get(region)
        return None if item is None else item._node_count

    def activity_for(self, region: str) -> int:
        item = self._region_items.get(region)
        return 0 if item is None else item._activity

    def flash_for(self, region: str) -> float:
        item = self._region_items.get(region)
        return 0.0 if item is None else item._flash

    # ------------------------------------------------------------ 生命周期
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        if self._bus is not None:
            self.refresh_counts()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        self.unbind_bus()
        super().closeEvent(event)


__all__ = ["BrainMapWidget", "RegionCapsule", "REGION_LAYOUT", "CANVAS_W", "CANVAS_H"]
