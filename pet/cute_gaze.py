# -*- coding: utf-8 -*-
"""视线跟随判据层：空闲时身体/朝向平滑趋近光标。

纯逻辑、与渲染拓扑无关，时间一律由调用方给（注入时钟或显式 ``dt``），
本模块绝不读墙钟、不起定时器——offscreen 测试可同步直调。
"""
from __future__ import annotations

import time
from typing import Any

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_gaze_follow_enabled": False,  # 默认关：避免不必要的注意力
}

GAZE_FLAG_KEYS = tuple(FLAG_DEFAULTS)

# ---------------------------------------------------------------- 阈值常量
IDLE_ACTIVATE_S = 3.0       # 连续空闲超过该时长才激活
DEAD_ZONE_PX = 15.0         # 死区：光标在此范围不产生位移
MAX_OFFSET_PX = 28.0        # 最大偏移（逻辑像素）
SMOOTH_RATE = 2.5           # 每秒趋近比例（指数衰减）
FACE_FLIP_MARGIN_PX = 40.0  # 超过此偏距才翻转朝向


def flag_on(config: Any, key: str) -> bool:
    """热读开关。"""
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


class GazeFollow:
    """视线跟随状态机。

    ``tick(dt, cursor_x, center_x)`` 返回 ``(offset_x, facing)`` 或 ``None``。
    忙标记（``set_busy(True)``）期间归零回正、不跟随。
    """

    def __init__(self, *, clock=None, initial_facing: str = "left") -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self._idle_since: float = self._clock()
        self._busy = False
        self._offset = 0.0
        self._facing = initial_facing

    def reset(self) -> None:
        """状态完全重置（开关切换、角色变更等）。"""
        self._idle_since = self._clock()
        self._busy = False
        self._offset = 0.0

    def set_busy(self, busy: bool) -> None:
        """设置忙标记；进入忙时偏移归零。"""
        if busy and not self._busy:
            self._offset = 0.0
        self._busy = bool(busy)

    def note_activity(self) -> None:
        """外部通知"用户刚刚有互动"——重置空闲计时。"""
        self._idle_since = self._clock()

    def tick(self, dt: float, cursor_x: float, center_x: float) -> tuple[float, str] | None:
        """推进一帧视线跟随。

        参数：
          - dt：距上一帧的时间差（秒）
          - cursor_x：全局水平坐标
          - center_x：宠物身体中心的水平坐标（全局）

        返回 ``(offset_x, facing)`` 表示当前应施加的偏移与朝向，
        或 ``None`` 表示不活跃（无需更新）。
        """
        if self._busy:
            if abs(self._offset) > 0.1:
                self._offset = 0.0
                return 0.0, self._facing
            return None
        idle = self._clock() - self._idle_since
        if idle < IDLE_ACTIVATE_S:
            if abs(self._offset) > 0.1:
                self._offset = 0.0
                return 0.0, self._facing
            return None
        delta = cursor_x - center_x
        if abs(delta) < DEAD_ZONE_PX:
            if abs(self._offset) > 0.1:
                self._offset = 0.0
                return 0.0, self._facing
            return None
        # 指数趋近目标偏移
        target_offset = max(-MAX_OFFSET_PX, min(MAX_OFFSET_PX, delta * 0.15))
        alpha = min(1.0, SMOOTH_RATE * max(0.0, dt))
        self._offset += (target_offset - self._offset) * alpha
        if abs(self._offset) < 0.5:
            self._offset = 0.0
        # 朝向判定
        facing = self._facing
        if cursor_x < center_x - FACE_FLIP_MARGIN_PX:
            facing = "left"
        elif cursor_x > center_x + FACE_FLIP_MARGIN_PX:
            facing = "right"
        self._facing = facing
        return round(self._offset, 1), facing


__all__ = [
    "DEAD_ZONE_PX", "FACE_FLIP_MARGIN_PX", "FLAG_DEFAULTS", "GAZE_FLAG_KEYS",
    "IDLE_ACTIVATE_S", "MAX_OFFSET_PX", "SMOOTH_RATE",
    "GazeFollow", "flag_on",
]
