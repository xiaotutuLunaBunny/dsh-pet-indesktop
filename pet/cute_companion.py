# -*- coding: utf-8 -*-
"""小跟班「心心」判据层：程序化绘制的蓝色小肥鱼跟随行为。

纯逻辑、不依赖 Qt 窗口。绘制函数 ``paint_companion(painter, state)`` 为独立
纯函数，接线层负责创建跟随透明小窗并定期调用本模块的 ``advance(dt)`` 推进。
"""
from __future__ import annotations

import math
import random
import time
from typing import Any

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_companion_enabled": True,
}

COMPANION_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


# ---------------------------------------------------------------- 行为常量
COMPANION_SIZE = 48          # 绘制区域逻辑像素（正方形）
FOLLOW_LAG_SPRING = 4.0     # 弹簧刚度（跟随滞后）
FOLLOW_DAMPING = 0.7        # 阻尼
BOB_AMPLITUDE = 3.0         # 悬浮摆动幅度
BOB_FREQUENCY = 1.5         # 摆动频率 Hz
FOLLOW_OFFSET_X = -40.0     # 相对主宠的基准偏移（左侧）
FOLLOW_OFFSET_Y = -20.0     # 相对主宠的基准偏移（上方）

# ---------------------------------------------------------------- 状态枚举
STATE_IDLE = "idle"           # 默认悬浮
STATE_FOLLOW = "follow"       # 弹性跟随（主宠移动中）
STATE_HEART = "heart"         # 主宠被抚摸 → 转爱心
STATE_FLEE = "flee"           # 主宠被甩出 → 惊逃
STATE_SNATCH = "snatch"       # 主宠进食 → 偷吃
STATE_SCARED_BACK = "scared"  # 偷吃被吓回
STATE_SPIN = "spin"           # 被投喂 → 转圈


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class CompanionState:
    """跟班当前帧状态（由接线层读取用于渲染）。"""

    def __init__(self) -> None:
        self.x: float = 0.0
        self.y: float = 0.0
        self.vx: float = 0.0
        self.vy: float = 0.0
        self.state: str = STATE_IDLE
        self.state_timer: float = 0.0
        self.bob_phase: float = 0.0
        self.facing: int = 1  # 1=右, -1=左
        self.spin_angle: float = 0.0


class CompanionMachine:
    """小跟班行为状态机。

    接线层在每个 tick 调用 ``advance(dt, pet_x, pet_y, pet_moving)``，
    然后读取 ``state`` 属性绘制。
    """

    def __init__(self, *, clock=None, rng: Any = None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng if rng is not None else random.Random()
        self.state = CompanionState()

    def reset(self) -> None:
        self.state = CompanionState()

    # ---------------------------------------------------------------- 事件触发
    def on_pet_pat(self) -> None:
        """主宠被抚摸 → 跟班转爱心。"""
        self.state.state = STATE_HEART
        self.state.state_timer = 2.0

    def on_pet_thrown(self) -> None:
        """主宠被甩出 → 跟班惊逃。"""
        self.state.state = STATE_FLEE
        self.state.state_timer = 1.5
        # 给一个逃离初速度
        self.state.vx = self._rng.choice([-1, 1]) * 120.0
        self.state.vy = -80.0

    def on_pet_eating(self) -> None:
        """主宠在进食 → 跟班偷吃。"""
        self.state.state = STATE_SNATCH
        self.state.state_timer = 1.0

    def on_pet_feed_companion(self) -> None:
        """投喂跟班 → 转圈。"""
        self.state.state = STATE_SPIN
        self.state.state_timer = 2.0

    def on_snatch_caught(self) -> None:
        """偷吃被主宠发现 → 吓回。"""
        self.state.state = STATE_SCARED_BACK
        self.state.state_timer = 0.8

    # ---------------------------------------------------------------- 推进
    def advance(self, dt: float, pet_x: float, pet_y: float,
                pet_moving: bool = False) -> None:
        """推进一帧。

        参数：
          - dt：时间差（秒）
          - pet_x/pet_y：主宠身体中心（全局逻辑坐标）
          - pet_moving：主宠正在移动（拖拽/飞行/走路）
        """
        s = self.state
        dt = max(0.0, min(1.0, dt))  # 防大步长

        # 计时器推进
        if s.state_timer > 0.0:
            s.state_timer -= dt
            if s.state_timer <= 0.0:
                s.state = STATE_IDLE
                s.state_timer = 0.0

        # 摆动相位（始终推进）
        s.bob_phase += BOB_FREQUENCY * dt * 2.0 * math.pi

        # 转圈角度
        if s.state == STATE_SPIN:
            s.spin_angle += 360.0 * 2.0 * dt  # 每秒 2 圈
            if s.spin_angle >= 360.0:
                s.spin_angle -= 360.0

        # 目标位置
        target_x = pet_x + FOLLOW_OFFSET_X
        target_y = pet_y + FOLLOW_OFFSET_Y

        if s.state == STATE_FLEE:
            # 惊逃：自由飞（只受重力回弹）
            s.vy += 200.0 * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
            # 逃到范围外就拉回
            if abs(s.x - pet_x) > 300.0:
                s.state = STATE_IDLE
        elif s.state == STATE_SCARED_BACK:
            # 快速回到跟班位
            alpha = _clamp(8.0 * dt, 0.0, 1.0)
            s.x += (target_x - s.x) * alpha
            s.y += (target_y - s.y) * alpha
        else:
            # 弹性跟随
            spring_x = (target_x - s.x) * FOLLOW_LAG_SPRING
            spring_y = (target_y - s.y) * FOLLOW_LAG_SPRING
            s.vx = (s.vx + spring_x * dt) * FOLLOW_DAMPING
            s.vy = (s.vy + spring_y * dt) * FOLLOW_DAMPING
            s.x += s.vx * dt
            s.y += s.vy * dt
            if pet_moving and s.state == STATE_IDLE:
                s.state = STATE_FOLLOW
            elif not pet_moving and s.state == STATE_FOLLOW:
                s.state = STATE_IDLE

        # 朝向
        s.facing = 1 if pet_x > s.x else -1


# ---------------------------------------------------------------- 绘制
# paint_companion 由接线层在 paintEvent 中调用；本模块顶层不 import Qt，
# 避免 offscreen 测试收集时强制依赖 Qt widget。

def paint_companion(painter, state: CompanionState, dpr: float = 1.0) -> None:
    """程序化绘制小跟班（蓝色小鱼形态）。

    ``painter``：QPainter 实例（调用方已 translate 到跟班窗口原点）。
    """
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QBrush, QColor, QPen

    size = COMPANION_SIZE * dpr
    cx = size / 2.0
    bob_y = math.sin(state.bob_phase) * BOB_AMPLITUDE * dpr

    painter.save()

    # 转圈旋转
    if state.state == STATE_SPIN:
        painter.translate(cx, cx + bob_y)
        painter.rotate(state.spin_angle)
        painter.translate(-cx, -(cx + bob_y))

    # 身体（椭圆）
    body_w = 16.0 * dpr
    body_h = 10.0 * dpr
    body_x = cx - body_w / 2.0
    body_y = cx - body_h / 2.0 + bob_y

    painter.setPen(QPen(QColor(60, 140, 200), 1.0 * dpr))
    painter.setBrush(QBrush(QColor(100, 180, 230)))
    painter.drawEllipse(int(body_x), int(body_y), int(body_w), int(body_h))

    # 尾巴
    tail_x = body_x if state.facing > 0 else body_x + body_w
    tail_dir = -1 if state.facing > 0 else 1
    tw = 5.0 * dpr * tail_dir
    th = 7.0 * dpr
    painter.drawPolygon([
        QPointF(tail_x, cx + bob_y),
        QPointF(tail_x + tw, cx + bob_y - th / 2),
        QPointF(tail_x + tw, cx + bob_y + th / 2),
    ])

    # 眼睛
    eye_off = 4.0 * dpr * state.facing
    er = 1.5 * dpr
    painter.setBrush(QBrush(QColor(30, 60, 100)))
    painter.setPen(QPen(Qt.PenStyle.NoPen))
    painter.drawEllipse(int(cx + eye_off - er), int(cx - er + bob_y),
                        int(er * 2), int(er * 2))

    # 状态装饰
    if state.state == STATE_HEART:
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(QBrush(QColor(255, 120, 150)))
        hs = 4.0 * dpr
        painter.drawEllipse(int(cx - hs), int(body_y - hs * 2),
                            int(hs * 2), int(hs))
    elif state.state == STATE_FLEE:
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(QBrush(QColor(150, 210, 255)))
        ss = 2.5 * dpr
        painter.drawEllipse(int(cx + 8.0 * dpr), int(body_y),
                            int(ss), int(ss * 1.5))

    painter.restore()


__all__ = [
    "BOB_AMPLITUDE", "BOB_FREQUENCY", "COMPANION_FLAG_KEYS",
    "COMPANION_SIZE", "CompanionMachine", "CompanionState",
    "FLAG_DEFAULTS", "FOLLOW_DAMPING", "FOLLOW_LAG_SPRING",
    "FOLLOW_OFFSET_X", "FOLLOW_OFFSET_Y",
    "STATE_FOLLOW", "STATE_FLEE", "STATE_HEART", "STATE_IDLE",
    "STATE_SCARED_BACK", "STATE_SNATCH", "STATE_SPIN",
    "flag_on", "paint_companion",
]
