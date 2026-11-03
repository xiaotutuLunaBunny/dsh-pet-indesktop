# -*- coding: utf-8 -*-
"""可爱互动的 overlay/sprite 世界用例（抚摸 / 双击连击 / 犯困小憩）。

判据本身在 ``pet/cute_touch.py``（已由 tests/test_cute_touch.py 锁死），本文件只
验**接线层**：事件入口怎么喂、出演与台词落在哪只 sprite、开关热读、以及和 legacy
窗口版必须一致的两条优先级（黄金回旋让位、素材缺失只降级、不打断既有表演）。

纪律（AGENTS.md 时序测试）：时钟全部注入、tick 同步直调，不启真实定时器、不 sleep。
sprite 用最小桩（世界只读 interaction_state / dragging / library 三面）。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pet.cute_touch import (  # noqa: E402
    DOUBLE_TAP_LINES,
    PAT_LINES,
    SLEEPY_NAP_AFTER_S,
    SLEEPY_YAWN_AFTER_S,
    WAKE_LINES,
    YAWN_LINES,
)
from pet.pet_sprite import INTERACTION_NORMAL, INTERACTION_THROWN  # noqa: E402
from pet.sprite_cute_touch import SpriteCuteTouchWorld  # noqa: E402

CUTE_NAMES = ("撸猫", "哈欠连天", "原地小憩沉眠", "打瞌睡被惊醒", "点击回应-元气挥手")


class FakeConfig:
    """config.get 协议最小替身（开关热切换 = 测试中途 set）。"""

    def __init__(self, **values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class FakeClock:
    """可注入时钟：困意与双击间隔只由测试推进，禁固定 sleep 赌时序。"""

    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)
        return self.now


class FakeLibrary:
    def __init__(self, names):
        self._names = set(names)

    def names(self):
        return sorted(self._names)


class StubSprite:
    """世界只读这三面：交互态、拖拽旗标、素材库。"""

    def __init__(self, names=CUTE_NAMES):
        self.library = FakeLibrary(names)
        self.interaction_state = INTERACTION_NORMAL
        self.dragging = False


class Harness:
    """世界 + 录制面（play/say）+ 假钟：断言只看「演了哪段、冒了哪句」。"""

    def __init__(self, busy=None, **config):
        self.cfg = FakeConfig(**config)
        self.clock = FakeClock()
        self.plays: list = []
        self.says: list = []
        self.world = SpriteCuteTouchWorld(
            self.cfg, clock=self.clock,
            play=self._play, say=self._say,
            busy=(lambda sprite: bool(busy)) if busy is not None else None,
        )
        self.sprite = StubSprite()

    def _play(self, sprite, name):
        self.plays.append((sprite, name))
        return True

    def _say(self, sprite, text):
        self.says.append((sprite, text))
        return True

    # ------------------------------------------------------------ 手势
    def rub(self, sprite=None, *, cx=500.0, amplitude=60.0, strokes=3, step=0.08):
        """按住后在原地左右揉 strokes 次（时序形态同 legacy 窗口用例）。"""
        target = self.sprite if sprite is None else sprite
        self.world.on_sprite_pressed(target)
        for _ in range(strokes):
            for dx in (amplitude, 0.0, -amplitude, 0.0):
                self.clock.advance(step)
                self.world.on_sprite_motion(target, cx + dx)

    def tap(self, sprite=None, *, gap=0.2):
        """一次点击（按下 + 松手点击）；返回世界的消费判定。"""
        target = self.sprite if sprite is None else sprite
        self.world.on_sprite_pressed(target)
        self.clock.advance(gap)
        return self.world.on_sprite_clicked(target, self.clock())

    def idle_to(self, seconds, sprites=None):
        """把困意推进 ``seconds``：时间基是注入时钟，dt 参数不参与推进。"""
        targets = [self.sprite] if sprites is None else list(sprites)
        self.world.tick(targets, 0.0)
        self.clock.advance(seconds)
        self.world.tick(targets, 0.0)


def test_rubbing_then_release_reacts_on_that_sprite():
    h = Harness(cute_pat_enabled=True)
    h.rub()
    h.world.on_sprite_drag_released(h.sprite)
    assert h.plays == [(h.sprite, "撸猫")]
    assert h.says and h.says[0][1] in PAT_LINES


def test_carrying_the_pet_away_is_just_a_drag():
    h = Harness(cute_pat_enabled=True)
    h.world.on_sprite_pressed(h.sprite)
    for step in range(1, 12):
        h.clock.advance(0.08)
        h.world.on_sprite_motion(h.sprite, 400.0 + step * 90.0)
    h.world.on_sprite_drag_released(h.sprite)
    assert h.plays == []
    assert h.says == []


def test_pat_switch_off_records_nothing():
    h = Harness(cute_pat_enabled=False)
    h.rub()
    h.world.on_sprite_drag_released(h.sprite)
    assert h.plays == [] and h.says == []
    assert h.world.strokes_of(h.sprite) == 0


def test_two_sprites_do_not_share_a_pat_session():
    h = Harness(cute_pat_enabled=True)
    other = StubSprite()
    h.rub()
    # 另一只的松手不该继承这一把的往复
    h.world.on_sprite_drag_released(other)
    assert h.plays == []
    h.world.on_sprite_drag_released(h.sprite)
    assert h.plays == [(h.sprite, "撸猫")]


def test_double_tap_consumes_only_the_second_click():
    h = Harness(cute_double_tap_enabled=True)
    assert h.tap() is False
    assert h.plays == [] and h.says == []  # 第一下的普通点击反馈原样留给调用方
    assert h.tap() is True
    assert h.plays == [(h.sprite, "点击回应-元气挥手")]
    assert h.says and h.says[0][1] in DOUBLE_TAP_LINES


def test_third_rapid_click_starts_a_new_pair():
    h = Harness(cute_double_tap_enabled=True)
    h.tap()
    h.tap()
    assert len(h.plays) == 1
    assert h.tap() is False
    assert len(h.plays) == 1


def test_slow_clicks_are_not_a_double_tap():
    h = Harness(cute_double_tap_enabled=True)
    h.tap(gap=3.0)
    assert h.tap(gap=3.0) is False
    assert h.plays == []


def test_double_tap_yields_to_golden_spin_on_click():
    """「点击触发黄金回旋」是用户显式开启的功能，连点是它的累计圈数：双击让位。"""
    h = Harness(cute_double_tap_enabled=True, golden_spin_on_click=True)
    assert h.tap() is False
    assert h.tap() is False
    assert h.plays == [] and h.says == []


def test_long_idle_yawns_then_naps_without_a_bubble():
    h = Harness(cute_sleepy_enabled=True)
    h.idle_to(SLEEPY_YAWN_AFTER_S - 1.0)
    assert h.plays == []
    h.idle_to(1.0)
    assert h.plays == [(h.sprite, "哈欠连天")]
    assert h.says == []  # 打哈欠**演成了**才冒泡闭嘴：无声的表演不该把用户吵醒
    h.idle_to(SLEEPY_NAP_AFTER_S - SLEEPY_YAWN_AFTER_S)
    assert h.plays[-1] == (h.sprite, "原地小憩沉眠")


def test_yawn_without_material_falls_back_to_a_line():
    """没有哈欠素材的角色：困意第一步不能什么都不演（缺素材降级成一句台词）。

    「无声的表演」只在**演出来了**的时候成立。实机探针在默认角色（shenshen，51 段
    可播素材）上量到的是 ``clip_for("yawn") is None``——若继续按无声语义走，用户要
    等 120 秒的小憩才看得见这条链，第一个信号凭空消失。
    """
    h = Harness(cute_sleepy_enabled=True)
    h.sprite = StubSprite(names=[n for n in CUTE_NAMES if n != "哈欠连天"])
    h.idle_to(SLEEPY_YAWN_AFTER_S - 1.0)
    assert h.plays == [] and h.says == []
    h.idle_to(2.0)
    assert h.plays == []                     # 没有素材就绝不硬绑
    assert h.says and h.says[0][1] in YAWN_LINES


def test_pressing_the_napping_pet_wakes_it():
    h = Harness(cute_sleepy_enabled=True)
    h.idle_to(SLEEPY_NAP_AFTER_S)
    assert h.plays[-1] == (h.sprite, "原地小憩沉眠")
    h.world.on_sprite_pressed(h.sprite)
    assert h.plays[-1] == (h.sprite, "打瞌睡被惊醒")
    assert h.says and h.says[0][1] in WAKE_LINES


def test_wake_has_a_cooldown_so_the_pet_does_not_renap_at_once():
    h = Harness(cute_sleepy_enabled=True)
    h.idle_to(SLEEPY_NAP_AFTER_S)
    h.world.on_sprite_pressed(h.sprite)
    h.idle_to(SLEEPY_NAP_AFTER_S)
    assert h.plays.count((h.sprite, "原地小憩沉眠")) == 1


def test_dragging_does_not_advance_sleepiness():
    """被拎着走是活跃：既不推进困意，也不该在被按住时自己打哈欠。"""
    h = Harness(cute_sleepy_enabled=True)
    h.sprite.dragging = True
    h.idle_to(SLEEPY_NAP_AFTER_S * 2)
    assert h.plays == []
    assert h.world.is_sleepy(h.sprite) is False


def test_sleepy_switch_off_clears_the_bookkeeping():
    h = Harness(cute_sleepy_enabled=True)
    h.idle_to(SLEEPY_YAWN_AFTER_S + 1.0)
    assert h.world.is_sleepy(h.sprite) is True
    h.cfg.set("cute_sleepy_enabled", False)
    h.world.tick([h.sprite], 0.0)
    assert h.world.is_sleepy(h.sprite) is False


def test_missing_clips_degrade_to_a_line_only():
    """角色包没有这些素材：只出台词，绝不绑一个不存在的 clip。"""
    h = Harness(cute_pat_enabled=True)
    plain = StubSprite(names=("待机",))
    h.rub(plain)
    h.world.on_sprite_drag_released(plain)
    assert h.plays == []
    assert h.says and h.says[0][1] in PAT_LINES


def test_busy_pet_is_not_interrupted():
    """唱歌/飞行中：不抢既有表演的画面，点击也交回普通链路。"""
    h = Harness(busy=True, cute_pat_enabled=True, cute_double_tap_enabled=True)
    h.rub()
    h.world.on_sprite_drag_released(h.sprite)
    assert h.plays == [] and h.says == []
    assert h.tap() is False
    assert h.plays == []


def test_reactions_are_skipped_while_the_sprite_is_flying():
    h = Harness(cute_sleepy_enabled=True)
    h.sprite.interaction_state = INTERACTION_THROWN
    h.idle_to(SLEEPY_NAP_AFTER_S * 2)
    assert h.plays == []
    h.sprite.interaction_state = INTERACTION_NORMAL
    h.sprite.dragging = True
    h.idle_to(SLEEPY_NAP_AFTER_S * 2)
    assert h.plays == []


def test_forget_drops_every_bookkeeping_for_that_sprite():
    h = Harness(cute_pat_enabled=True, cute_sleepy_enabled=True)
    h.idle_to(SLEEPY_YAWN_AFTER_S + 1.0)
    h.rub()
    h.world.forget(h.sprite)
    assert h.world.is_sleepy(h.sprite) is False
    assert h.world.strokes_of(h.sprite) == 0
    assert h.world.state_size() == 0


def test_hidden_overlay_freezes_the_idle_clock():
    """整窗隐藏期间看不见的情绪不演，恢复显示也不欠一段哈欠。"""
    h = Harness(cute_sleepy_enabled=True)
    h.world.tick([h.sprite], 0.0)
    h.world.pause()
    h.clock.advance(SLEEPY_NAP_AFTER_S * 2)
    h.world.tick([h.sprite], 0.0)
    assert h.plays == []
    h.world.resume()
    h.idle_to(SLEEPY_YAWN_AFTER_S + 1.0)
    assert h.plays == [(h.sprite, "哈欠连天")]
