# -*- coding: utf-8 -*-
"""喂食与饥饿判据层（饱食度衰减 / 提示讨食 / 投喂分档）的纯逻辑用例。

纯逻辑、不碰 Qt、不赌墙钟：HungerMachine 注入时钟、显式给 dt。拓扑接线用例见
``test_window_cute_extra.py`` 与 ``test_sprite_cute_extra.py``。
"""
from __future__ import annotations

from pet import cute_feed as fd


class Clock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += dt
        return self.now


def make_machine(**kw) -> tuple[fd.HungerMachine, Clock]:
    clock = Clock()
    return fd.HungerMachine(clock=clock, **kw), clock


# ------------------------------------------------------------------ 饱食度衰减


def test_satiety_decays_with_time() -> None:
    machine, _clock = make_machine(initial_satiety=50.0)
    machine.tick(10.0)
    assert machine.satiety < 50.0
    assert abs(machine.satiety - (50.0 - fd.DECAY_PER_S * 10.0)) < 1e-6


def test_decay_floor_at_zero() -> None:
    machine, _clock = make_machine(initial_satiety=1.0)
    machine.tick(10000.0)
    assert machine.satiety == 0.0


def test_feed_raises_and_caps_at_hundred() -> None:
    machine, _clock = make_machine(initial_satiety=90.0)
    machine.feed(50.0)
    assert machine.satiety == 100.0


# ------------------------------------------------------------------ 提示 / 讨食


def test_hint_fires_after_idle_threshold() -> None:
    machine, clock = make_machine(initial_satiety=50.0)
    assert machine.tick(0.1) is None  # 刚开始不提示
    clock.advance(fd.HUNGRY_HINT_S + 1.0)
    assert machine.tick(0.1) == "hint"


def test_hint_only_shows_once() -> None:
    machine, clock = make_machine(initial_satiety=50.0)
    clock.advance(fd.HUNGRY_HINT_S + 1.0)
    assert machine.tick(0.1) == "hint"
    assert machine.tick(0.1) is None  # 已提示过，不刷屏


def test_begging_fires_at_longer_idle() -> None:
    machine, clock = make_machine(initial_satiety=50.0)
    clock.advance(fd.BEGGING_S + 1.0)
    assert machine.tick(0.1) == "beg"  # 讨食优先于提示（先判 beg）


def test_feeding_resets_hint_and_beg_flags() -> None:
    machine, clock = make_machine(initial_satiety=50.0)
    clock.advance(fd.HUNGRY_HINT_S + 1.0)
    machine.tick(0.1)  # 冒提示
    machine.feed()  # 喂一口 → 重新计时
    clock.advance(fd.HUNGRY_HINT_S + 1.0)
    assert machine.tick(0.1) == "hint"  # 提示旗标被喂养复位，可再冒


# ------------------------------------------------------------------ 投喂分档


def test_offer_refuses_when_full() -> None:
    machine, _clock = make_machine(initial_satiety=fd.FULL_SATIETY)
    kind, line = fd.offer(fd.FISH, machine)
    assert kind == "refuse_full"
    assert line in fd.REFUSE_LINES
    assert machine.satiety == fd.FULL_SATIETY  # 拒绝时不喂


def test_offer_favorite_food_for_pref_high() -> None:
    machine, _clock = make_machine(initial_satiety=10.0)
    before = machine.satiety
    kind, line = fd.offer(fd.FISH, machine)  # 小鱼干偏好 30 ≥ 20
    assert kind == "eat_favorite"
    assert line in fd.EAT_FAVORITE_LINES
    assert machine.satiety > before  # 真的吃下了


def test_offer_snack_counts_as_favorite() -> None:
    machine, _clock = make_machine(initial_satiety=10.0)
    kind, _line = fd.offer(fd.SNACK, machine)  # 零食偏好 20 == 20
    assert kind == "eat_favorite"


def test_offer_normal_food_for_low_pref() -> None:
    machine, _clock = make_machine(initial_satiety=10.0)
    kind, line = fd.offer(fd.FRUIT, machine)  # 水果偏好 5 < 20
    assert kind == "eat_normal"
    assert line in fd.EAT_NORMAL_LINES


# ------------------------------------------------------------------ 素材 / 台词


def test_all_food_declared() -> None:
    assert set(fd.FOODS) == {fd.FISH, fd.SNACK, fd.FRUIT, fd.MEAL}
    for food in fd.FOODS:
        assert food in fd.FOOD_PREFERENCE


def test_clip_for_each_kind() -> None:
    assert fd.clip_for("eat_normal", {"吃早餐"}) == "吃早餐"
    assert fd.clip_for("eat_favorite", set()) is None
    assert fd.clip_for("missing_kind", None) is None


def test_line_pools_non_empty() -> None:
    for pool in (fd.EAT_NORMAL_LINES, fd.EAT_FAVORITE_LINES, fd.REFUSE_LINES,
                 fd.HUNGRY_HINT_LINES, fd.BEGGING_LINES):
        assert pool, "台词池不能为空"
        assert all(isinstance(line, str) and line for line in pool)


def test_hint_and_begging_line_helpers() -> None:
    assert fd.hungry_hint_line() in fd.HUNGRY_HINT_LINES
    assert fd.begging_line() in fd.BEGGING_LINES


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    from pet.config import Config

    initial = Config._initial_data()
    assert set(fd.FEED_FLAG_KEYS) == set(fd.FLAG_DEFAULTS)
    for key in fd.FEED_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is fd.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default() -> None:
    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert fd.flag_on({}, "cute_feed_enabled") is True
    assert fd.flag_on(Boom(), "cute_feed_enabled") is True
    assert fd.flag_on({"cute_feed_enabled": False}, "cute_feed_enabled") is False
