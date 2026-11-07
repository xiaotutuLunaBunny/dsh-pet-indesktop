# -*- coding: utf-8 -*-
"""记忆脑图的 Qt 原生画布：``QGraphicsView`` 之上的**即时模式伪 3D 投影**。

对齐源 ``memory-brain-map.html`` 的 WebGL 神经网络观感，但不引 QtWebEngine：
``QTimer``（~30fps）逐帧推进（自动旋转、神经元闪烁、节点弹性趋位、闪烁回落），
视口 ``paintEvent`` 手绘——透视投影 ``s = F / (F + z)``（``F = 1100``，逐式平移源
``proj`` / ``projectAll``），发光精灵图缓存、分类边线（conflict 虚线）、只读外壳环、
脑区名 / 实体名 / 命中 pill 文本。指针交互：左键拖 = 旋转、滚轮 = 以光标缩放、
Shift / 中键 = 平移、点击拾取（深度加权）→ 选中回调、hover tooltip。

**保留旧公开 API 契约**（``bind_bus`` / ``unbind_bus`` / ``handle_event`` /
``refresh_counts`` / ``region_scene_rect`` / ``active_point_count`` /
``point_inside_region`` / ``node_count_for`` / ``activity_for`` / ``flash_for`` /
``set_activity_counts`` / ``region_ids``）——事件光点与几何查询走一套**与相机无关**
的 2D 逻辑坐标（:data:`REGION_LAYOUT`），测试据此做确定性断言，3D 旋转不影响它。

三条纪律不变：**主路径零影响**（不 ``bind_bus`` 只是静态示意；订阅 ``feed`` 里
``active()`` 之后的 queued 信号，没窗口不投递）、**门控**（``is_active`` 默认接
:func:`pet.feature_activation.is_active`，未激活连信号都不接）、**无原文残留**
（光点只按 ``region`` 落位、只带 ``nodes`` 编号做删除跟随，从不保存事件正文）。
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient, QPixmap
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QToolTip, QWidget

from .. import feature_activation as _fa
from . import map_layout, time_model
from .bus import BrainBus
from .constants import REGION_BY_ID, REGION_IDS

log = logging.getLogger(__name__)

#: 2D 逻辑画布尺寸（事件层 / 几何查询坐标系，与相机无关）。
CANVAS_W = 1000.0
CANVAS_H = 760.0
CAPSULE_W = 150.0
CAPSULE_H = 62.0
POINT_R = 8.0
MAX_POINTS_PER_REGION = 24

#: 脑区在 2D 逻辑坐标里的锚点（感知左 / 加工中 / 表达右）。事件光点与几何查询据此
#: 落位——测试断言"光点落进脑区矩形"依赖它确定、不随 3D 旋转漂移，故必须与
#: REGIONS 的 id 一一对应、缺一不可。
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

#: 展示真实节点角标的脑区（其余只显示活动计数）。
STORAGE_REGIONS = ("ltm", "graph", "decay")

#: 透视投影焦距（平移源 ``F``）与整体偏移（``OFFX`` / ``OFFY``）。
PROJ_F = map_layout.PROJ_F
OFFX, OFFY = map_layout.OFFX, map_layout.OFFY

#: 分类边线的基础透明度（平移源 ``EDGE_ALPHA``）。
EDGE_ALPHA: dict[str, int] = {
    "intra": 22, "lattice": 16, "me": 40, "rel": 70,
    "conflict": 110, "flow": 16, "flowhub": 34,
}
#: 逐帧常量。
TICK_MS = 33  # ~30fps
FLASH_DECAY = 0.86
SPRING = 0.14  # 节点弹性趋位系数

#: 检索演示的**飞行粒子**编排（平移源 ``spark()`` / ``drawNodes`` 的贝塞尔彗星）：
#: 粒子沿 ``a→b`` 的二次贝塞尔弧飞行，尾部分段拖影，命中节点叠加放大辉光脉冲。
SPARK_TAIL = 4           # 每颗粒子拖尾分段（源 drawNodes 的 s=0..3）
SPARK_ARC_LIFT = 70.0    # 贝塞尔控制点在中点基础上抬升的 y（源 -70），让轨迹成弧
RECALL_WINDOW_S = 5.6    # 检索动画编排总时长（秒），到点清排队列并停环境放电让位
AMBIENT_MIN_GAP = 0.32   # 环境放电流光最小间隔（秒，源 lastAmbient 320ms）
AMBIENT_CAP = 24         # 环境流光并发上限（源 particles.length < 24）


def _capsule_rect(center: tuple[float, float]) -> QRectF:
    cx, cy = center
    return QRectF(cx - CAPSULE_W / 2.0, cy - CAPSULE_H / 2.0, CAPSULE_W, CAPSULE_H)


class RegionCapsule:
    """一个脑区的 2D 逻辑锚 + 状态持有（活动数 / 真实节点数 / 闪烁强度）。

    不再是 ``QGraphicsItem``（渲染改到视口 ``paintEvent`` 手绘），但保留
    ``rect()`` / ``center()`` / ``boundingRect()`` / ``set_activity`` /
    ``set_node_count`` / ``pulse`` / ``decay_flash`` 的既有语义，供事件落位、
    几何查询与只读访问器复用。"""

    def __init__(self, region_id: str, center: tuple[float, float]) -> None:
        self.region_id = region_id
        meta = REGION_BY_ID.get(region_id, {})
        self.display_name = str(meta.get("name") or region_id)
        self.base_color = QColor(str(meta.get("color") or "#888888"))
        self._rect = _capsule_rect(center)
        self._center = QPointF(center[0], center[1])
        self._activity = 0
        self._node_count: int | None = None
        self._flash = 0.0

    # ------------------------------------------------------------ 几何
    def boundingRect(self) -> QRectF:  # noqa: N802 - 兼容旧命名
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

    def set_node_count(self, count: object) -> None:
        self._node_count = None if count is None else max(0, int(count))

    def pulse(self, amount: float = 1.0) -> None:
        self._flash = min(1.0, self._flash + max(0.0, float(amount)))

    def decay_flash(self, factor: float) -> None:
        self._flash = max(0.0, self._flash * factor)
        if self._flash < 0.01:
            self._flash = 0.0


class Spark:
    """一个事件光点（2D 逻辑坐标）：只带 ``region`` 与 ``nodes`` 编号，不存正文。"""

    __slots__ = ("region", "nodes", "pos", "born", "color")

    def __init__(self, region: str, pos: QPointF, nodes: list[str], color: QColor, born: float) -> None:
        self.region = region
        self.pos = pos
        self.nodes = nodes
        self.color = color
        self.born = born

    def data(self, index: int):  # 兼容旧 QGraphicsItem.data 语义
        if index == 0:
            return self.region
        if index == 1:
            return self.nodes
        return None

    def boundingRect(self) -> QRectF:  # noqa: N802 - 兼容旧调用
        return QRectF(self.pos.x() - POINT_R, self.pos.y() - POINT_R, POINT_R * 2, POINT_R * 2)


class BrainMapWidget(QGraphicsView):
    """记忆脑图画布（``QGraphicsView`` 子类，视口即时模式手绘）。

    构造即铺好 13 脑区 2D 锚（事件/几何用）+ 起一个 ~30fps 的 ``QTimer``；是否接
    实时事件由 :meth:`bind_bus` 决定（受 ``is_active`` 门控）。:meth:`set_snapshot`
    喂进 snapshot → 由 :func:`pet.brain.map_layout.build_layout` 生成 3D 节点/边模型
    并逐帧投影渲染。``snapshot_provider`` 若给出，:meth:`refresh_counts` 拉真实
    节点数刷新存储脑区角标——widget 本身**不构造任何存储**。
    """

    #: 点击选中一个节点时携带其负载（总览/脑区 hub/功能卡 fn/kind/记忆 mem/实体 ent）。
    nodeSelected = Signal(dict)
    #: 选中节点所属脑区（联动图例高亮 / 详情区）。
    regionSelected = Signal(str)
    #: 双击展示区：请求顶层窗口最大化/还原（画布不直接碰窗口状态，交给上层装配）。
    maximizeRequested = Signal()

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
        # 空场景仅为满足 QGraphicsView 前置，不参与渲染（渲染全在 paintEvent）。
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setBackgroundBrush(QColor("#0a0a12"))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        # 2D 逻辑锚（事件落位 + 几何查询）。
        self._region_items: dict[str, RegionCapsule] = {
            rid: RegionCapsule(rid, REGION_LAYOUT[rid]) for rid in REGION_IDS if rid in REGION_LAYOUT
        }
        self._points: list[Spark] = []

        # 3D 模型 + 相机。
        self._model: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._yaw = 0.0
        self._pitch = 0.35
        self._zoom = 1.0
        self._panX = 0.0
        self._panY = 0.0
        self._target_yaw = 0.0
        self._auto_rotate = True
        self._reduced_motion = False
        self._selected_index: int | None = None
        self._hover_index: int | None = None
        self._selected_region: str | None = None
        self._day = 0
        self._recall_refs: set[str] = set()
        self._recall_until = 0.0
        # 检索演示的飞行粒子：_particles 为活跃彗星，_recall_queue 为待触发编排（绝对起点）。
        self._particles: list[dict] = []
        self._recall_queue: list[tuple] = []
        self._recall_start = 0.0
        self._last_ambient = 0.0
        self._ambient_cursor = 0
        # 页签联动突出：集合内脑区正常亮、集合外淡出；None = 全亮（未做页签聚焦）。
        self._emphasis: set[str] | None = None
        self._sprite_cache: dict[str, QPixmap] = {}
        self._proj: list[tuple[float, float, float]] = []  # 每帧缓存的屏幕坐标 (sx, sy, s)

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------ 3D 模型装配
    def set_snapshot(self, snapshot: dict[str, Any] | None) -> None:
        """喂进 snapshot → 重建 3D 节点/边模型（空/坏只回退到静态示意，绝不抛）。"""
        self._snapshot = snapshot or {}
        if not isinstance(self._snapshot, dict):
            self._snapshot = {}
        try:
            self._model = map_layout.build_layout(self._snapshot) if self._snapshot else None
        except Exception:  # noqa: BLE001 - 布局失败退回无模型，仍可看事件
            log.debug("[brain-map] 布局构建失败", exc_info=True)
            self._model = None
        # 模型重建：旧飞行粒子/编排队列里的节点索引已失效，一并清空。
        self._particles = []
        self._recall_queue = []
        self._apply_day_to_model()
        if self._model:
            hub = self._model["regions"]["hub"]
            self._selected_index = hub.get("core") if "core" in hub else None
        self.viewport().update()

    def _apply_day_to_model(self) -> None:
        """按 :mod:`pet.brain.time_model` 的未来态刷新 ltm 记忆节点 alpha。"""
        if not self._model or not self._snapshot:
            return
        nodes = self._model["nodes"]
        memories = self._snapshot.get("memories", [])
        for m in memories:
            idx = self._model["mem_ref_index"].get(str(m.get("ref", "")))
            if idx is None:
                continue
            st = time_model.future_state(m, self._day)
            alpha = 0.42 if st["frozen"] else 1.0
            nodes[idx]["alpha"] = alpha
            nodes[idx]["target_alpha"] = alpha

    # ------------------------------------------------------------ 相机 API
    def focus_region(self, region_id: str) -> None:
        """把镜头转向某脑区（选中其 hub），并高亮该区。"""
        self._selected_region = region_id
        if self._model:
            hub = self._model["regions"]["hub"].get(region_id)
            if hub is not None:
                self._selected_index = hub
        self.viewport().update()

    def select_node(self, ref: str) -> None:
        """按编号（``ltm:`` / ``ent:``）选中节点。"""
        if not self._model:
            return
        idx = self._model["node_by_ref"].get(str(ref))
        if idx is not None:
            self._selected_index = idx
            self.viewport().update()

    def set_day(self, day: int) -> None:
        """时间推演联动：把推演天数灌进来，重刷 ltm 节点淡入淡出。"""
        self._day = max(0, int(day))
        self._apply_day_to_model()
        self.viewport().update()

    def set_auto_rotate(self, enabled: bool) -> None:
        self._auto_rotate = bool(enabled)

    def set_emphasis(self, region_ids) -> None:
        """按页签/语义突出相关脑区：集合内正常显示、集合外淡出；传 ``None`` 恢复全亮。

        只影响 3D 模型节点的绘制 alpha（`_effective_alpha`），不动 2D 事件层与几何查询，
        故不影响事件落位类确定性断言。"""
        self._emphasis = None if region_ids is None else {str(r) for r in region_ids}
        self.viewport().update()

    def _effective_alpha(self, node: dict) -> float:
        """节点最终绘制 alpha：基础 alpha × （突出开启且非相关区时的淡出系数）。"""
        alpha = float(node.get("alpha", 1.0))
        if self._emphasis is not None and str(node.get("region")) not in self._emphasis:
            alpha *= 0.22
        return alpha

    def reset_view(self) -> None:
        self._yaw = 0.0
        self._pitch = 0.35
        self._zoom = 1.0
        self._panX = 0.0
        self._panY = 0.0
        self.viewport().update()

    def play_recall(self, stages: Any) -> None:
        """驱动**检索演示动画**：沿贝塞尔弧飞行的 3D 粒子沿链路逐段点亮，命中节点叠辉光。

        对齐参考页 ``memory-brain-map.html`` 点「再检索一次」的观感：查询从
        input→working→core 流光注入，core 再向每个命中记忆射金光、命中向 output 射橙光，
        沿途节点依次辉光脉冲。可传 ``recall_model.score_query`` 的结果（读 ``hits``）
        或命中 ref 列表。既有公开语义（``_recall_refs`` / 命中 ``hl``）保留。"""
        refs: set[str] = set()
        if isinstance(stages, dict):
            for hit in stages.get("hits", []) or []:
                ref = hit.get("ref")
                if ref:
                    refs.add(str(ref))
        elif isinstance(stages, (list, tuple)):
            for item in stages:
                if isinstance(item, dict) and item.get("ref"):
                    refs.add(str(item["ref"]))
                elif isinstance(item, str):
                    refs.add(item)
        self._recall_refs = refs
        self._recall_start = time.monotonic()
        self._recall_until = self._recall_start + RECALL_WINDOW_S
        self._recall_queue = []
        if self._model:
            self._build_recall_choreography(refs)
        self.viewport().update()

    def _build_recall_choreography(self, refs: set[str]) -> None:
        """把一次检索展开成带时间偏移的飞行粒子编排（排入 ``_recall_queue``）。

        链路：input→working→core（查询注入）→ 每个命中记忆（金光，错峰）→ output（橙光）。
        每个粒子附带 ``pulse_idx``：排入时目标节点先辉光一下，与彗星起飞同步。"""
        nodes = self._model["nodes"]
        hubs = self._model["regions"]["hub"]
        by_ref = self._model["node_by_ref"]
        core = hubs.get("core")
        # 命中节点：先标记（保留旧语义），具体辉光时刻随彗星起飞再打（见 pulse_idx）。
        hit_idx: list[int] = []
        for ref in refs:
            idx = by_ref.get(ref)
            if idx is not None:
                hit_idx.append(idx)
        if core is None:
            for idx in hit_idx:
                nodes[idx]["hl"] = 1.0
            return
        t = 0.0
        for src, dst in (("input", "working"), ("working", "core")):
            a, b = hubs.get(src), hubs.get(dst)
            if a is not None and b is not None:
                color = str(nodes[a].get("color") or "#5cc8ff")
                self._queue_spark(t, a, b, color, 0.8, 3.0, pulse_idx=b)
                t += 0.5
        # core→每个命中记忆（关键词/语义金光，错峰）；命中同时辉光。
        for j, idx in enumerate(hit_idx[:40]):
            self._queue_spark(t + j * 0.05, core, idx, "#ffe57a", 0.7, 2.2, pulse_idx=idx)
        # 命中→output（表达注入，橙光）。
        out = hubs.get("output")
        if out is not None:
            t2 = t + 0.9
            for j, idx in enumerate(hit_idx[:12]):
                self._queue_spark(t2 + j * 0.09, idx, out, "#ffa65c", 0.8, 2.6)

    def _queue_spark(self, offset: float, a_idx, b_idx, color: str,
                     dur: float = 0.8, size: float = 2.4, pulse_idx=None) -> None:
        """把一颗粒子按相对检索起点的 ``offset`` 秒排入待触发队列（存绝对起点）。"""
        self._recall_queue.append((self._recall_start + max(0.0, offset),
                                   a_idx, b_idx, str(color), dur, size, pulse_idx))

    def _spark(self, a_idx, b_idx, color: str, dur: float = 0.8,
               size: float = 2.4, start: float | None = None) -> None:
        """直排一颗活跃飞行粒子（绝对 ``start`` 缺省为当前时刻）；越界索引安全忽略。"""
        if a_idx is None or b_idx is None or not self._model:
            return
        n = len(self._model["nodes"])
        if not (0 <= a_idx < n and 0 <= b_idx < n):
            return
        self._particles.append({
            "a": int(a_idx), "b": int(b_idx), "color": str(color),
            "start": time.monotonic() if start is None else start,
            "dur": max(0.05, float(dur)), "size": float(size),
        })

    # ------------------------------------------------------------ 逐帧动画
    def _tick(self) -> None:
        now = time.monotonic()
        if self._auto_rotate and not self._reduced_motion and self._model:
            self._target_yaw += 0.0025
        # 相机平滑趋位
        self._yaw += (self._target_yaw - self._yaw) * 0.08
        # 闪烁回落
        for capsule in self._region_items.values():
            if capsule._flash:
                capsule.decay_flash(FLASH_DECAY)
        # 节点弹性趋位 + 高亮回落
        if self._model:
            for node in self._model["nodes"]:
                for axis in "xyz":
                    node[axis] += (node["t" + axis] - node[axis]) * SPRING
                node["alpha"] += (node["target_alpha"] - node["alpha"]) * 0.08
                if node.get("hl"):
                    node["hl"] = max(0.0, node["hl"] - 0.02)
        # 光点 TTL 淡出
        if self._point_ttl_ms > 0 and self._points:
            cutoff = now - self._point_ttl_ms / 1000.0
            for point in list(self._points):
                if point.born < cutoff:
                    self._remove_point(point)
        if self._recall_until and now > self._recall_until:
            self._recall_refs = set()
            self._recall_until = 0.0
        # 检索编排：到点的排队粒子转活跃彗星（顺带脉冲目标节点）。
        self._drain_recall_queue(now)
        # 推进飞行粒子：寿命到即回收。
        self._advance_particles(now)
        # 无检索时沿数据流放一颗环境流光，让网络平时也有生气（reduced-motion 关闭）。
        self._maybe_ambient(now)
        self.viewport().update()

    def _drain_recall_queue(self, now: float) -> None:
        """把 ``_recall_queue`` 中起点已到 ``now`` 的编排粒子转为活跃飞行，并触发目标辉光。"""
        if not self._recall_queue:
            return
        due = [c for c in self._recall_queue if c[0] <= now]
        if not due:
            return
        self._recall_queue = [c for c in self._recall_queue if c[0] > now]
        for start, a, b, color, dur, size, pulse_idx in due:
            self._spark(a, b, color, dur, size, start=start)
            if pulse_idx is not None and self._model and 0 <= pulse_idx < len(self._model["nodes"]):
                node = self._model["nodes"][pulse_idx]
                node["hl"] = 1.0
                node["hc"] = color

    def _advance_particles(self, now: float) -> None:
        """丢弃飞完（u>1）的粒子，保留尚在途中的。"""
        if not self._particles:
            return
        self._particles = [p for p in self._particles if (now - p["start"]) / p["dur"] <= 1.0]

    def _maybe_ambient(self, now: float) -> None:
        """检索未进行、非 reduced-motion 时，沿一条数据流脑区 hub 间放一颗缓慢流光。"""
        if not self._model or self._reduced_motion:
            return
        if self._recall_queue or now < self._recall_until:
            return
        if len(self._particles) >= AMBIENT_CAP or now - self._last_ambient < AMBIENT_MIN_GAP:
            return
        flows = self._model.get("flows") or []
        if not flows:
            return
        self._last_ambient = now
        self._ambient_cursor += 1
        src, dst = flows[self._ambient_cursor % len(flows)][0], flows[self._ambient_cursor % len(flows)][1]
        hubs = self._model["regions"]["hub"]
        a, b = hubs.get(src), hubs.get(dst)
        if a is not None and b is not None:
            color = str(self._model["nodes"][a].get("color") or "#8be36f")
            self._spark(a, b, color, 1.5, 1.6)

    # ------------------------------------------------------------ 投影
    def _project(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        """世界坐标 → 视口像素（yaw 绕 Y、pitch 绕 X、透视 ``s = F/(F+z)``）。"""
        cyw, syw = math.cos(self._yaw), math.sin(self._yaw)
        x1 = x * cyw + z * syw
        z1 = -x * syw + z * cyw
        cpt, spt = math.cos(self._pitch), math.sin(self._pitch)
        y1 = y * cpt - z1 * spt
        z2 = y * spt + z1 * cpt
        denom = PROJ_F + z2
        s = PROJ_F / denom if abs(denom) > 1.0 else PROJ_F / (1.0 if denom >= 0 else -1.0)
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        base = min(vw, vh) / 1200.0 * self._zoom
        cx0 = vw / 2.0 + self._panX
        cy0 = vh / 2.0 + self._panY
        sx = cx0 + (x1 + OFFX) * s * base
        sy = cy0 + (y1 + OFFY) * s * base
        return sx, sy, s * base

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)
        self._paint_background(painter)
        if self._model:
            self._paint_model(painter)
        self._paint_event_layer(painter)
        painter.end()

    def _paint_background(self, painter: QPainter) -> None:
        vw = self.viewport().width()
        vh = self.viewport().height()
        grad = QRadialGradient(vw * 0.5, vh * 0.45, max(vw, vh) * 0.75)
        grad.setColorAt(0.0, QColor("#141a2e"))
        grad.setColorAt(1.0, QColor("#08080f"))
        painter.fillRect(0, 0, vw, vh, grad)

    def _paint_model(self, painter: QPainter) -> None:
        nodes = self._model["nodes"]
        edges = self._model["edges"]
        proj = [self._project(n["x"], n["y"], n["z"]) for n in nodes]
        self._proj = proj
        order = sorted(range(len(nodes)), key=lambda i: -nodes[i]["z"])

        # 只读外壳（back）
        self._paint_shell(painter, back=True)

        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        for e in edges:
            self._paint_edge(painter, e, proj)

        for i in order:
            node = nodes[i]
            sx, sy, scale = proj[i]
            self._paint_node(painter, node, sx, sy, scale)

        # 飞行粒子（检索/环境流光）：仍在加色混合下叠亮尾迹，与节点辉光同调。
        self._paint_particles(painter)

        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        self._paint_shell(painter, back=False)
        self._paint_labels(painter, nodes, proj, order)

    def _paint_edge(self, painter: QPainter, e: dict, proj: list) -> None:
        a, b = e["a"], e["b"]
        if a >= len(proj) or b >= len(proj):
            return
        ax, ay, _ = proj[a]
        bx, by, _ = proj[b]
        kind = e.get("kind", "intra")
        alpha = EDGE_ALPHA.get(kind, 24)
        color = QColor(e.get("color") or "#888888")
        color.setAlpha(alpha)
        pen = QPen(color)
        if kind == "conflict":
            pen.setStyle(Qt.DashLine)
            pen.setWidthF(1.2)
        elif kind in ("rel", "flowhub", "me"):
            pen.setWidthF(1.0)
        else:
            pen.setWidthF(0.6)
        if str(e.get("color", "")).startswith("#") and kind in ("me", "rel"):
            color.setAlpha(min(255, alpha + 40))
            pen.setColor(color)
        painter.setPen(pen)
        painter.drawLine(QPointF(ax, ay), QPointF(bx, by))

    def _paint_node(self, painter: QPainter, node: dict, sx: float, sy: float, scale: float) -> None:
        alpha = self._effective_alpha(node)
        if alpha <= 0.02:
            return
        size = float(node.get("size", 2.0))
        radius = max(1.0, size * scale * 2.4)
        sprite = self._sprite(str(node.get("color", "#ffffff")))
        painter.setPen(Qt.NoPen)
        painter.setOpacity(alpha)
        painter.drawPixmap(int(sx - radius), int(sy - radius), int(radius * 2), int(radius * 2), sprite)
        hl = float(node.get("hl", 0.0))
        if node.get("type") in ("hub", "fn", "kind", "ent") or hl > 0.0:
            ring = QColor(node.get("color", "#ffffff"))
            ring.setAlpha(int(180 * alpha) + int(60 * hl))
            pen = QPen(ring, 1.0 + hl)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(sx, sy), radius * 0.6, radius * 0.6)
            painter.setBrush(Qt.NoBrush)
        if hl > 0.02:
            # 命中辉光脉冲：放大发光精灵叠加（平移源 n.hl>0.02 的大 sprite）；强命中再叠振荡环。
            glow = QColor(node.get("hc", node.get("color", "#ffe57a")))
            gr = radius * (2.5 + 3.5 * hl)
            painter.setPen(Qt.NoPen)
            painter.setOpacity(min(1.0, hl) * alpha * 0.95)
            painter.drawPixmap(int(sx - gr), int(sy - gr), int(gr * 2), int(gr * 2), self._sprite(glow.name()))
            if hl > 0.6:
                osc = math.sin(time.monotonic() * 6.0) * 1.5 if not self._reduced_motion else 0.0
                ring = QColor(glow)
                ring.setAlpha(int(220 * alpha))
                painter.setPen(QPen(ring, 1.3))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(sx, sy), radius * 2.0 + 3.0 + osc, radius * 2.0 + 3.0 + osc)
        if node.get("frozen"):
            gray = QColor("#8c90ff")
            gray.setAlpha(60)
            painter.setPen(QPen(gray, 0.8))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(sx, sy), radius * 0.5, radius * 0.5)
        painter.setOpacity(1.0)

    def _paint_particles(self, painter: QPainter) -> None:
        """沿二次贝塞尔弧绘制飞行彗星（平移源 drawNodes 尾部分段）：4 段拖影渐隐。

        控制点取两节点中点并上抬 ``SPARK_ARC_LIFT``，使轨迹成弧；尾段 ``s`` 沿时间往
        后取 ``v = u - s*0.045``，越靠尾越细越淡，叠在已有加色混合上发出流光尾迹。"""
        if not self._particles:
            return
        nodes = self._model["nodes"]
        now = time.monotonic()
        painter.setPen(Qt.NoPen)
        for p in self._particles:
            u = (now - p["start"]) / p["dur"]
            if u < 0.0 or u > 1.0:
                continue
            a, b = nodes[p["a"]], nodes[p["b"]]
            ax, ay, az = a["x"], a["y"], a["z"]
            bx, by, bz = b["x"], b["y"], b["z"]
            mx, my, mz = (ax + bx) / 2.0, (ay + by) / 2.0 - SPARK_ARC_LIFT, (az + bz) / 2.0
            sprite = self._sprite(p["color"])
            for s in range(SPARK_TAIL):
                v = u - s * 0.045
                if v < 0.0:
                    break
                w = 1.0 - v
                px = w * w * ax + 2 * w * v * mx + v * v * bx
                py = w * w * ay + 2 * w * v * my + v * v * by
                pz = w * w * az + 2 * w * v * mz + v * v * bz
                sx, sy, scale = self._project(px, py, pz)
                r = max(1.0, p["size"] * scale * 3.2 * (1.0 - s * 0.2))
                painter.setOpacity(max(0.0, 1.0 - s * 0.24) * 0.95)
                painter.drawPixmap(int(sx - r), int(sy - r), int(r * 2), int(r * 2), sprite)
        painter.setOpacity(1.0)

    def _paint_labels(self, painter: QPainter, nodes: list, proj: list, order: list) -> None:
        font = QFont(painter.font())
        font.setPointSizeF(11.0)
        font.setBold(True)
        painter.setFont(font)
        # 只画 hub 名（13 区）+ 选中/命中节点的 pill，避免文字爆炸。
        for i in order:
            node = nodes[i]
            if node["type"] != "hub":
                continue
            sx, sy, _ = proj[i]
            la = 220 if self._emphasis is None or str(node.get("region")) in self._emphasis else 70
            painter.setPen(QPen(QColor(230, 234, 255, la)))
            rect = QRectF(sx - 60, sy - node.get("size", 6.0) * 8 - 16, 120, 16)
            painter.drawText(rect, Qt.AlignCenter, str(node.get("name", "")))
        if self._selected_index is not None and self._selected_index < len(nodes):
            self._paint_pill(painter, nodes[self._selected_index], proj[self._selected_index])
        for ref in self._recall_refs:
            idx = self._model["node_by_ref"].get(ref)
            if idx is not None and idx < len(nodes):
                self._paint_pill(painter, nodes[idx], proj[idx])

    def _paint_pill(self, painter: QPainter, node: dict, coordinates: tuple) -> None:
        sx, sy, _ = coordinates
        text = str(node.get("name", ""))[:24]
        font = QFont(painter.font())
        font.setBold(False)
        font.setPointSizeF(10.0)
        painter.setFont(font)
        w = max(40.0, len(text) * 8.0)
        rect = QRectF(sx - w / 2, sy + 8, w, 18)
        bg = QColor("#20202a")
        bg.setAlpha(220)
        painter.setPen(QPen(QColor(node.get("color", "#0a84ff")), 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(QPen(QColor("#e9ecff")))
        painter.drawText(rect, Qt.AlignCenter, text)

    def _paint_shell(self, painter: QPainter, *, back: bool) -> None:
        # 用两条半透明环近似椭球外壳（front/back 各画一遍做景深）。
        shell = self._model.get("shell", map_layout.SHELL)
        cx, cy, cz = 0.0, float(shell.get("cy", 30)), 0.0
        sx, sy, scale = self._project(cx, cy, cz)
        rx = float(shell["rx"]) * scale
        ry = float(shell["ry"]) * scale
        color = QColor("#2a3a6a")
        color.setAlpha(28 if back else 44)
        painter.setPen(QPen(color, 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(sx, sy), rx, ry)

    def _sprite(self, color_hex: str) -> QPixmap:
        """径向发光精灵缓存：中心亮、边缘透明，加色混合叠出光晕。"""
        sprite = self._sprite_cache.get(color_hex)
        if sprite is not None:
            return sprite
        size = 64
        sprite = QPixmap(size, size)
        sprite.fill(Qt.transparent)
        painter = QPainter(sprite)
        painter.setRenderHint(QPainter.Antialiasing, True)
        base = QColor(color_hex)
        grad = QRadialGradient(size / 2.0, size / 2.0, size / 2.0)
        core = QColor(base)
        core.setAlpha(255)
        mid = QColor(base)
        mid.setAlpha(150)
        edge = QColor(base)
        edge.setAlpha(0)
        grad.setColorAt(0.0, core)
        grad.setColorAt(0.35, mid)
        grad.setColorAt(1.0, edge)
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(0, 0, size, size)
        painter.end()
        self._sprite_cache[color_hex] = sprite
        return sprite

    # ------------------------------------------------------------ 2D 事件层（测试锚）
    def _logical_to_viewport(self, lx: float, ly: float) -> QPointF:
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        k = min(vw / CANVAS_W, vh / CANVAS_H)
        ox = (vw - CANVAS_W * k) / 2.0
        oy = (vh - CANVAS_H * k) / 2.0
        return QPointF(ox + lx * k, oy + ly * k)

    def _paint_event_layer(self, painter: QPainter) -> None:
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        k = min(vw / CANVAS_W, vh / CANVAS_H)
        # 光点（加色）
        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        for point in self._points:
            center = self._logical_to_viewport(point.pos.x(), point.pos.y())
            radius = max(2.0, POINT_R * k)
            painter.setPen(Qt.NoPen)
            painter.drawPixmap(int(center.x() - radius), int(center.y() - radius),
                               int(radius * 2), int(radius * 2), self._sprite(point.color.name()))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        # 脑区命中环 + 角标
        font = QFont(painter.font())
        font.setPointSizeF(max(8.0, 9.0 * k))
        for region_id, capsule in self._region_items.items():
            if not (capsule._flash or capsule._activity or capsule._node_count):
                continue
            center = self._logical_to_viewport(capsule.center().x(), capsule.center().y())
            ring = QColor(capsule.base_color)
            ring.setAlpha(int(70 + 160 * capsule._flash))
            painter.setPen(QPen(ring, 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, CAPSULE_W * 0.36 * k, CAPSULE_H * 0.7 * k)
            bits: list[str] = []
            if capsule._activity:
                bits.append(str(capsule._activity))
            if capsule._node_count is not None:
                bits.append(f"n={capsule._node_count}")
            if bits:
                painter.setFont(font)
                painter.setPen(QPen(QColor("#c8cce0")))
                rect = QRectF(center.x() - 40 * k, center.y() + CAPSULE_H * 0.5 * k, 80 * k, 14)
                painter.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, " · ".join(bits))

    # ------------------------------------------------------------ 坐标查询
    def region_scene_rect(self, region_id: str) -> QRectF:
        item = self._region_items.get(region_id)
        return QRectF() if item is None else item.rect()

    def region_ids(self) -> tuple[str, ...]:
        return tuple(self._region_items)

    # ------------------------------------------------------------ 事件订阅
    def bind_bus(self, bus: BrainBus | None) -> None:
        """接/断实时事件。门控关闭或传 None → 断开；连接是 queued（跨线程信号纪律）。"""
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
        ident = payload.get("id")
        angle = (float(ident) if isinstance(ident, (int, float)) else 0.0) * 0.7
        radius = 10.0 + (abs(angle) % 14.0)
        pos = QPointF(center.x() + radius * math.cos(angle),
                      center.y() + radius * math.sin(angle) * 0.5)
        color = QColor(capsule.base_color).lighter(150)
        nodes = payload.get("nodes")
        node_list = [str(x) for x in nodes] if isinstance(nodes, (list, tuple)) else []
        self._points.append(Spark(region, pos, node_list, color, time.monotonic()))
        while len(self._points) > MAX_POINTS_PER_REGION * max(1, len(self._region_items)):
            self._remove_point(self._points[0])

    def _remove_point(self, point: Spark) -> None:
        if point in self._points:
            self._points.remove(point)

    def _handle_drop(self, payload: dict) -> None:
        """删除跟随：清掉带这些编号（或 reload 整条）的光点。"""
        raw_nodes = payload.get("nodes")
        nodes = set(str(x) for x in raw_nodes) if isinstance(raw_nodes, (list, tuple)) else set()
        for point in list(self._points):
            carried = set(point.nodes)
            if nodes and (nodes & carried):
                self._remove_point(point)
            elif payload.get("reload"):
                self._remove_point(point)

    # ------------------------------------------------------------ 刷新
    def refresh_counts(self) -> None:
        """把真实节点数刷新到存储脑区角标（快照来自注入 provider；provider 缺省跳过）。"""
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
        if region is None:
            return len(self._points)
        return sum(1 for p in self._points if p.data(0) == region)

    def point_inside_region(self, region: str) -> bool:
        rect = self.region_scene_rect(region)
        if rect.isNull():
            return False
        for point in reversed(self._points):
            if point.data(0) == region:
                return rect.contains(point.boundingRect().center())
        return False

    # ------------------------------------------------------------ 只读访问器
    def node_count_for(self, region: str) -> int | None:
        item = self._region_items.get(region)
        return None if item is None else item._node_count

    def activity_for(self, region: str) -> int:
        item = self._region_items.get(region)
        return 0 if item is None else item._activity

    def flash_for(self, region: str) -> float:
        item = self._region_items.get(region)
        return 0.0 if item is None else item._flash

    def selected_region(self) -> str | None:
        return self._selected_region

    # ------------------------------------------------------------ 指针交互
    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if event.button() == Qt.LeftButton and not (event.modifiers() & Qt.ShiftModifier):
            self._drag_mode = "rotate"
            self._drag_last = pos
            node = self._pick_at(pos)
            if node is not None and event.button() == Qt.LeftButton:
                self._select_index_at_click(node)
            self._auto_rotate = False
        elif event.button() == Qt.MiddleButton or (event.modifiers() & Qt.ShiftModifier):
            self._drag_mode = "pan"
            self._drag_last = pos
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        mode = getattr(self, "_drag_mode", None)
        last = getattr(self, "_drag_last", None)
        if mode and last is not None:
            dx = pos.x() - last.x()
            dy = pos.y() - last.y()
            if mode == "rotate":
                self._target_yaw += dx * 0.006
                self._pitch = max(-1.2, min(1.2, self._pitch + dy * 0.006))
                self._yaw = self._target_yaw
            elif mode == "pan":
                self._panX += dx
                self._panY += dy
            self._drag_last = pos
            self.viewport().update()
        else:
            node = self._pick_at(pos)
            self._hover_index = node
            self._show_tooltip(node, pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_mode = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        """双击展示区 = 请求最大化/还原窗口（发信号交上层，画布不碰窗口状态）。"""
        if event.button() == Qt.LeftButton:
            self._drag_mode = None
            self.maximizeRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        factor = 1.0015 ** (-event.angleDelta().y())
        self._zoom = max(0.4, min(4.0, self._zoom * factor))
        self.viewport().update()
        event.accept()

    def _select_index_at_click(self, index: int) -> None:
        self._selected_index = index
        if self._model and 0 <= index < len(self._model["nodes"]):
            node = self._model["nodes"][index]
            self._selected_region = node.get("region")
            self.viewport().update()
            payload = self._node_payload(index)
            if payload is not None:
                self.nodeSelected.emit(payload)
                if payload.get("region"):
                    self.regionSelected.emit(str(payload["region"]))

    def _node_payload(self, index: int) -> dict[str, Any] | None:
        """节点索引 → 详情面板负载（含类型 / ref / 关联的记忆或实体或功能卡）。"""
        if not self._model or not (0 <= index < len(self._model["nodes"])):
            return None
        node = self._model["nodes"][index]
        return {
            "index": index, "type": node.get("type"), "region": node.get("region"),
            "ref": node.get("ref"), "name": node.get("name"), "color": node.get("color"),
            "memory": node.get("mem"), "ent": node.get("ent"), "fn": node.get("fn"),
            "kind": node.get("kind"),
        }

    def _pick_at(self, pos) -> int | None:
        """深度加权拾取：命中半径内取最近的节点（屏幕半径随景深缩放）。"""
        if not self._model or not self._proj:
            return None
        nodes = self._model["nodes"]
        best: int | None = None
        best_d = float("inf")
        for i, node in enumerate(nodes):
            sx, sy, _ = self._proj[i]
            radius = max(6.0, float(node.get("size", 2.0)) * 4.0)
            d = (sx - pos.x()) ** 2 + (sy - pos.y()) ** 2
            if d <= radius * radius and d < best_d:
                best_d = d
                best = i
        return best

    def _show_tooltip(self, index: int | None, pos) -> None:
        if index is None or not self._model:
            QToolTip.hideText()
            return
        node = self._model["nodes"][index]
        name = str(node.get("name", ""))[:40]
        QToolTip.showText(self.mapToGlobal(QPointF(pos)), f"{node.get('type','')} · {name}", self)

    # ------------------------------------------------------------ 生命周期
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._bus is not None:
            self.refresh_counts()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self.unbind_bus()
        super().closeEvent(event)


__all__ = ["BrainMapWidget", "RegionCapsule", "REGION_LAYOUT", "CANVAS_W", "CANVAS_H"]
