# -*- coding: utf-8 -*-
"""抛掷反应判据层（碰壁吐槽 / 落地分档）的纯逻辑用例。

本模块只做反应判定，不碰物理积分、不碰 Qt、不赌墙钟（时钟注入、事件由接线层喂）。
拓扑接线用例见 ``test_window_cute_extra.py`` 与 ``test_sprite_cute_extra.py``。
"""
from __future__ import annotations

from pet import cute_flick as fk


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        # 从非零时刻起步：碰撞首帧不应被同墙冷却误吞（生产墙钟永远远大于 0）。
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += dt
        return self.now


def make() -> tuple[fk.FlickReaction, Clock]:
    clock = Clock()
    return fk.FlickReaction(clock=clock), clock


# ------------------------------------------------------------------ 碰壁吐槽


def test_slow_bounce_is_not_worth_a_line() -> None:
    react, _clock = make()
    assert react.on_bounce(fk.MIN_BOUNCE_SPEED - 1.0) is None


def test_fast_bounce_yields_a_line() -> None:
    react, _clock = make()
    assert react.on_bounce(fk.MIN_BOUNCE_SPEED + 50.0) == "bounce_line"


def test_same_wall_cooldown_suppresses_rapid_bounces() -> None:
    react, clock = make()
    assert react.on_bounce(400.0) == "bounce_line"
    clock.advance(fk.BOUNCE_COOLDOWN_S / 2)
    assert react.on_bounce(400.0) is None  # 冷却内不重复吐槽
    clock.advance(fk.BOUNCE_COOLDOWN_S)
    assert react.on_bounce(400.0) == "bounce_line"  # 冷却过后放行


def test_reset_clears_bounce_history() -> None:
    react, _clock = make()
    react.on_bounce(400.0)
    react.reset()
    # 复位后落地不认旧的碰壁计数
    assert react.on_rest() is None


# ------------------------------------------------------------------ 落地分档


def test_rest_without_bounce_is_not_shown() -> None:
    react, _clock = make()
    assert react.on_rest() is None  # 低速滑出，没碰壁 → 不演


def test_high_peak_speed_lands_scared() -> None:
    react, _clock = make()
    react.on_bounce(fk.SCARED_PEAK_SPEED + 10.0)
    assert react.on_rest() == "scared"


def test_multiple_mild_bounces_land_dizzy() -> None:
    react, clock = make()
    mild = (fk.MIN_BOUNCE_SPEED + fk.SCARED_PEAK_SPEED) / 2.0
    assert react.on_bounce(mild) == "bounce_line"
    clock.advance(fk.BOUNCE_COOLDOWN_S + 0.1)
    assert react.on_bounce(mild) == "bounce_line"
    assert react.on_rest() == "dizzy"


def test_single_mild_bounce_lands_nothing() -> None:
    react, _clock = make()
    mild = (fk.MIN_BOUNCE_SPEED + fk.SCARED_PEAK_SPEED) / 2.0
    react.on_bounce(mild)
    assert react.on_rest() is None  # 一次温和碰壁不值得落地演出


# ------------------------------------------------------------------ 台词与素材


def test_lines_for_routes_to_pool() -> None:
    react, _clock = make()
    assert react.lines_for("bounce_line") == fk.BOUNCE_LINES
    assert react.lines_for("scared") == fk.SCARED_LINES
    assert react.lines_for("dizzy") == fk.DIZZY_LINES


def test_all_landing_pools_non_empty() -> None:
    for pool in (fk.BOUNCE_LINES, fk.DIZZY_LINES, fk.SCARED_LINES):
        assert pool, "台词池不能为空"
        assert all(isinstance(line, str) and line for line in pool)


def test_clip_for_kinds() -> None:
    assert fk.clip_for("dizzy", {"三球抛接"}) == "三球抛接"
    assert fk.clip_for("scared", {"被吓一跳"}) == "被吓一跳"
    assert fk.clip_for("dizzy", {"无关"}) is None
    assert fk.clip_for("unknown_kind", None) is None


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    from pet.config import Config

    initial = Config._initial_data()
    assert set(fk.FLICK_FLAG_KEYS) == set(fk.FLAG_DEFAULTS)
    for key in fk.FLICK_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is fk.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default() -> None:
    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert fk.flag_on({}, "cute_flick_react_enabled") is True
    assert fk.flag_on(Boom(), "cute_flick_react_enabled") is True
    assert fk.flag_on({"cute_flick_react_enabled": False}, "cute_flick_react_enabled") is False
