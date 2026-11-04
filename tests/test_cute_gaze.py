# -*- coding: utf-8 -*-
"""视线跟随判据层（空闲趋近光标）的纯逻辑用例。

本模块不碰 Qt：状态机注入时钟、显式给 dt，绝不赌墙钟时序。拓扑接线用例见
``test_window_cute_extra.py`` 与 ``test_sprite_cute_extra.py``。
"""
from __future__ import annotations

from pet import cute_gaze as gz


class Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += dt
        return self.now


def make_state(*, facing: str = "left") -> tuple[gz.GazeFollow, Clock]:
    clock = Clock()
    return gz.GazeFollow(clock=clock, initial_facing=facing), clock


def idle_for(clock: Clock) -> None:
    """把时钟推到超过激活所需的空闲时长。"""
    clock.advance(gz.IDLE_ACTIVATE_S + 0.1)


# ------------------------------------------------------------------ 空闲门控


def test_not_idle_yet_returns_none() -> None:
    follow, _clock = make_state()
    # 刚构造就 tick：空闲时长不足 → 不活跃
    assert follow.tick(0.016, cursor_x=1000.0, center_x=0.0) is None


def test_idle_then_far_cursor_produces_offset() -> None:
    follow, clock = make_state()
    idle_for(clock)
    result = follow.tick(0.5, cursor_x=500.0, center_x=0.0)
    assert result is not None
    offset, _facing = result
    assert offset != 0.0


def test_dead_zone_produces_no_offset() -> None:
    """光标就在身体附近（死区内）不产生位移，避免贴脸抖动。"""
    follow, clock = make_state()
    idle_for(clock)
    within = gz.DEAD_ZONE_PX / 2.0
    assert follow.tick(0.5, cursor_x=within, center_x=0.0) is None


def test_offset_is_clamped_to_max() -> None:
    follow, clock = make_state()
    idle_for(clock)
    # 把光标放极远，多帧推到上限后不应越界
    offset = 0.0
    for _ in range(200):
        result = follow.tick(0.5, cursor_x=100000.0, center_x=0.0)
        assert result is not None
        offset = result[0]
    assert abs(offset) <= gz.MAX_OFFSET_PX + 1e-6


# ------------------------------------------------------------------ 忙 / 活动


def test_busy_suppresses_follow_and_rezeroes() -> None:
    follow, clock = make_state()
    idle_for(clock)
    assert follow.tick(0.5, cursor_x=500.0, center_x=0.0) is not None  # 先建立偏移
    follow.set_busy(True)  # 进入忙时偏移已归零
    # 忙期间不再产生跟随（偏移已在 set_busy 时被抹平）
    assert follow.tick(0.016, cursor_x=500.0, center_x=0.0) is None
    follow.set_busy(False)
    idle_for(clock)
    assert follow.tick(0.5, cursor_x=500.0, center_x=0.0) is not None  # 解忙后恢复


def test_note_activity_resets_idle_clock() -> None:
    follow, clock = make_state()
    idle_for(clock)
    follow.note_activity()  # 刚互动过 → 空闲重新计时
    assert follow.tick(0.016, cursor_x=500.0, center_x=0.0) is None


# ------------------------------------------------------------------ 朝向


def test_facing_follows_cursor_side() -> None:
    follow, clock = make_state(facing="left")
    idle_for(clock)
    _offset, facing = follow.tick(0.5, cursor_x=gz.FACE_FLIP_MARGIN_PX + 50.0, center_x=0.0)
    assert facing == "right"
    idle_for(clock)
    _offset, facing = follow.tick(0.5, cursor_x=-(gz.FACE_FLIP_MARGIN_PX + 50.0), center_x=0.0)
    assert facing == "left"


def test_reset_clears_offset() -> None:
    follow, clock = make_state()
    idle_for(clock)
    follow.tick(0.5, cursor_x=500.0, center_x=0.0)
    follow.reset()
    assert follow.tick(0.016, cursor_x=500.0, center_x=0.0) is None


# ------------------------------------------------------------------ 开关默认口径


def test_gaze_default_is_off() -> None:
    """视线跟随默认关：持续跟随光标有额外开销且干扰感强。"""
    assert gz.FLAG_DEFAULTS["cute_gaze_follow_enabled"] is False


def test_flag_defaults_match_the_config_defaults() -> None:
    from pet.config import Config

    initial = Config._initial_data()
    assert set(gz.GAZE_FLAG_KEYS) == set(gz.FLAG_DEFAULTS)
    for key in gz.GAZE_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is gz.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default() -> None:
    class NoGet:
        pass

    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    # 默认关：缺配桩回落到 False（与开的族相反，专门钉一次）
    assert gz.flag_on({}, "cute_gaze_follow_enabled") is False
    assert gz.flag_on(Boom(), "cute_gaze_follow_enabled") is False
    assert gz.flag_on(NoGet(), "cute_gaze_follow_enabled") is False
    assert gz.flag_on({"cute_gaze_follow_enabled": True}, "cute_gaze_follow_enabled") is True
