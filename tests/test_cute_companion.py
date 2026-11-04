# -*- coding: utf-8 -*-
"""小跟班「心心」判据层的纯逻辑用例。

覆盖：事件驱动的状态切换、计时器回位、弹性跟随 / 惊逃 / 转圈的确定性推进，以及
程序化绘制函数「不触碰 Qt 外部状态」（喂一个真 QPainter 到离屏 QImage，逐状态不抛）。
状态机注入时钟、显式给 dt，绝不赌墙钟。拓扑接线见 ``test_window_cute_extra.py`` /
``test_sprite_cute_extra.py``。
"""
from __future__ import annotations

from pet import cute_companion as cp


class Clock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FixedChooserRng:
    """只需 choice() 的固定 rng：让惊逃初速度方向确定。"""

    def __init__(self, pick) -> None:
        self._pick = pick

    def choice(self, seq):
        return self._pick


def make_machine(pick=1) -> cp.CompanionMachine:
    return cp.CompanionMachine(clock=Clock(), rng=FixedChooserRng(pick))


# ------------------------------------------------------------------ 事件 → 状态


def test_pat_sets_heart_state() -> None:
    machine = make_machine()
    machine.on_pet_pat()
    assert machine.state.state == cp.STATE_HEART
    assert machine.state.state_timer > 0.0


def test_thrown_sets_flee_with_velocity() -> None:
    machine = make_machine(pick=-1)
    machine.on_pet_thrown()
    assert machine.state.state == cp.STATE_FLEE
    assert machine.state.vx == -120.0


def test_eating_sets_snatch() -> None:
    machine = make_machine()
    machine.on_pet_eating()
    assert machine.state.state == cp.STATE_SNATCH


def test_feed_companion_sets_spin() -> None:
    machine = make_machine()
    machine.on_pet_feed_companion()
    assert machine.state.state == cp.STATE_SPIN


def test_snatch_caught_sets_scared_back() -> None:
    machine = make_machine()
    machine.on_pet_eating()
    machine.on_snatch_caught()
    assert machine.state.state == cp.STATE_SCARED_BACK


# ------------------------------------------------------------------ 计时器回位


def test_timer_expiry_returns_to_idle() -> None:
    machine = make_machine()
    machine.on_pet_pat()
    # 逐步推进直到计时器耗尽（心形态计时 2.0s，每步 0.1s）
    for _ in range(50):
        machine.advance(0.1, 0.0, 0.0)
        if machine.state.state == cp.STATE_IDLE:
            break
    assert machine.state.state == cp.STATE_IDLE


# ------------------------------------------------------------------ 跟随 / 移动


def test_idle_to_follow_when_pet_moving() -> None:
    machine = make_machine()
    machine.advance(0.016, 100.0, 100.0, pet_moving=True)
    assert machine.state.state == cp.STATE_FOLLOW


def test_follow_back_to_idle_when_pet_stops() -> None:
    machine = make_machine()
    machine.advance(0.016, 100.0, 100.0, pet_moving=True)
    assert machine.state.state == cp.STATE_FOLLOW
    machine.advance(0.016, 100.0, 100.0, pet_moving=False)
    assert machine.state.state == cp.STATE_IDLE


def test_follow_converges_toward_offset_target() -> None:
    """弹性跟随应把跟班拉向「主宠 + 基准偏移」的落点。"""
    machine = make_machine()
    pet_x, pet_y = 300.0, 200.0
    target_x = pet_x + cp.FOLLOW_OFFSET_X
    target_y = pet_y + cp.FOLLOW_OFFSET_Y
    for _ in range(400):
        machine.advance(0.05, pet_x, pet_y, pet_moving=False)
    assert abs(machine.state.x - target_x) < 2.0
    assert abs(machine.state.y - target_y) < 2.0


def test_facing_points_at_pet() -> None:
    machine = make_machine()
    machine.advance(0.05, 500.0, 0.0)  # 主宠在右
    assert machine.state.facing == 1


def test_spin_state_accumulates_angle() -> None:
    machine = make_machine()
    machine.on_pet_feed_companion()
    start = machine.state.spin_angle
    machine.advance(0.1, 0.0, 0.0)
    assert machine.state.spin_angle != start


# ------------------------------------------------------------------ 步长与确定性


def test_dt_is_clamped_for_stability() -> None:
    """大步长（卡顿/切窗回来）被夹到 [0,1]，不会把弹簧炸开。"""
    machine = make_machine()
    machine.advance(1000.0, 100.0, 100.0)  # 不该 NaN / 不该飞到天外
    assert machine.state.x == machine.state.x  # not NaN
    assert abs(machine.state.x) < 1e6


def test_advance_is_deterministic() -> None:
    def run() -> tuple[float, float, str]:
        machine = make_machine()
        for i in range(20):
            machine.advance(0.05, 100.0 + i, 50.0, pet_moving=(i % 2 == 0))
        return round(machine.state.x, 6), round(machine.state.y, 6), machine.state.state

    assert run() == run()


def test_reset_clears_state() -> None:
    machine = make_machine()
    machine.on_pet_pat()
    machine.advance(0.05, 100.0, 100.0)
    machine.reset()
    assert machine.state.state == cp.STATE_IDLE
    assert machine.state.x == 0.0


# ------------------------------------------------------------------ 绘制纯函数


def test_paint_companion_touches_only_the_painter() -> None:
    """逐状态喂一个离屏 QPainter：不抛异常、不写回任何外部状态。"""
    from PySide6.QtGui import QImage, QPainter

    for setter, state in (
        (lambda m: None, cp.STATE_IDLE),
        (cp.CompanionMachine.on_pet_pat, cp.STATE_HEART),
        (cp.CompanionMachine.on_pet_thrown, cp.STATE_FLEE),
        (cp.CompanionMachine.on_pet_feed_companion, cp.STATE_SPIN),
    ):
        machine = make_machine()
        setter(machine)
        image = QImage(cp.COMPANION_SIZE, cp.COMPANION_SIZE,
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        try:
            cp.paint_companion(painter, machine.state, dpr=1.0)
        finally:
            painter.end()
        assert machine.state.state == state


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    from pet.config import Config

    initial = Config._initial_data()
    assert set(cp.COMPANION_FLAG_KEYS) == set(cp.FLAG_DEFAULTS)
    for key in cp.COMPANION_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is cp.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default() -> None:
    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert cp.flag_on({}, "cute_companion_enabled") is True
    assert cp.flag_on(Boom(), "cute_companion_enabled") is True
    assert cp.flag_on({"cute_companion_enabled": False}, "cute_companion_enabled") is False
