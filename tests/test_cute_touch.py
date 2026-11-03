# -*- coding: utf-8 -*-
"""可爱互动判定层（抚摸 / 双击连击 / 犯困）的纯逻辑用例。

本模块不碰 Qt：三条链的判据都是「采样进、事件出」的纯函数，按公共面直接断言
（AGENTS.md 的「纯规则从公共接缝测」），拓扑接线用例分别在
``test_pet_cute_touch_window.py``（窗口机）与 ``test_sprite_cute_touch.py``（overlay）。
"""
from __future__ import annotations

from pet import cute_touch as ct


class Clock:
    """可推进的假时钟：判定层一律注入它，绝不用墙钟赌时序。"""

    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += dt
        return self.now


# ------------------------------------------------------------------ 抚摸


def make_tracker(**kw):
    return ct.PatStrokeTracker(clock=Clock(), **kw)


def rub(tracker, *, start_x: float, seconds_per_stroke: float = 0.4,
        amplitude: float = 60.0, strokes: int = 3, t0: float = 0.0) -> None:
    """在 start_x 附近左右来回揉 strokes 次（每次一个来回）。"""
    x = start_x
    t = t0
    for _ in range(strokes):
        for target in (x + amplitude, x, x - amplitude, x):
            t += seconds_per_stroke / 4
            tracker.record(target, t)
        x = start_x


def test_still_air_no_petting() -> None:
    tracker = make_tracker()
    for i in range(20):
        tracker.record(300.0 + i * 40.0, i * 0.05)
    assert tracker.strokes(now=1.0) == 0
    assert tracker.is_petting(now=1.0) is False


def test_back_and_forth_rubbing_is_petting() -> None:
    tracker = make_tracker()
    rub(tracker, start_x=300.0, t0=0.0)
    assert tracker.strokes(now=1.5) >= ct.PAT_MIN_STROKES
    assert tracker.is_petting(now=1.5) is True


def test_slow_drag_across_screen_is_not_petting() -> None:
    """一路拖到屏幕另一头：没有来回，且漂移远超抚摸幅度。"""
    tracker = make_tracker()
    for i in range(30):
        tracker.record(100.0 + i * 60.0, i * 0.4)
    assert tracker.is_petting(now=12.0) is False


def test_jitter_under_amplitude_is_not_petting() -> None:
    """手抖级别的微小往复不算抚摸（单程必须走出最小行程）。"""
    tracker = make_tracker()
    for i in range(30):
        tracker.record(300.0 + (3.0 if i % 2 else -3.0), i * 0.05)
    assert tracker.is_petting(now=1.6) is False


def test_rubbing_then_walking_away_is_not_petting() -> None:
    """先揉了两下、随后把宠物整体搬走：只数最近一段连续的小幅往复。"""
    tracker = make_tracker()
    rub(tracker, start_x=300.0, t0=0.0)
    for i in range(20):
        tracker.record(300.0 + i * 90.0, 1.5 + i * 0.05)
    assert tracker.is_petting(now=2.5) is False


def test_petting_freshness_window_expires_strokes() -> None:
    """抚摸是「此刻正在摸」：太久以前的来回不再作数（松手时要当次摸）。"""
    tracker = make_tracker()
    rub(tracker, start_x=300.0, t0=0.0)
    assert tracker.is_petting(now=1.5) is True
    assert tracker.is_petting(now=1.5 + ct.PAT_WINDOW_S + 1.0) is False


def test_reset_forgets_previous_session() -> None:
    tracker = make_tracker()
    rub(tracker, start_x=300.0, t0=0.0)
    tracker.reset()
    assert tracker.is_petting(now=0.5) is False


# ------------------------------------------------------------------ 双击


def test_double_tap_gate_needs_two_taps_in_window() -> None:
    clock = Clock()
    gate = ct.DoubleTapGate(clock=clock)
    assert gate.tap() is False
    clock.advance(ct.DOUBLE_TAP_WINDOW_S / 2)
    assert gate.tap() is True


def test_double_tap_gate_rejects_slow_taps() -> None:
    clock = Clock()
    gate = ct.DoubleTapGate(clock=clock)
    assert gate.tap() is False
    clock.advance(ct.DOUBLE_TAP_WINDOW_S * 3)
    assert gate.tap() is False


def test_third_rapid_tap_starts_a_new_pair() -> None:
    """连点三下只该来一次双击反应，否则第二、三下会连播两遍惊喜。"""
    clock = Clock()
    gate = ct.DoubleTapGate(clock=clock)
    assert gate.tap() is False
    clock.advance(0.1)
    assert gate.tap() is True
    clock.advance(0.1)
    assert gate.tap() is False


def test_double_tap_gate_reset_clears_anchor() -> None:
    clock = Clock()
    gate = ct.DoubleTapGate(clock=clock)
    gate.tap()
    gate.reset()
    clock.advance(0.1)
    assert gate.tap() is False


# ------------------------------------------------------------------ 犯困


def test_sleepy_needs_yawn_then_nap() -> None:
    machine = ct.SleepyMachine(enabled=True, clock=Clock())
    assert machine.tick(ct.SLEEPY_YAWN_AFTER_S - 1.0) is None
    assert machine.state == ct.AWAKE
    assert machine.tick(1.0) == "yawn"
    assert machine.state == ct.YAWNED
    assert machine.tick(ct.SLEEPY_NAP_AFTER_S - ct.SLEEPY_YAWN_AFTER_S - 1.0) is None
    assert machine.tick(1.0) == "nap"
    assert machine.state == ct.NAPPING


def test_sleepy_disabled_never_fires() -> None:
    machine = ct.SleepyMachine(enabled=False, clock=Clock())
    assert machine.tick(ct.SLEEPY_NAP_AFTER_S * 3) is None
    assert machine.state == ct.AWAKE


def test_sleepy_does_not_re_yawn() -> None:
    machine = ct.SleepyMachine(enabled=True, clock=Clock())
    machine.tick(ct.SLEEPY_YAWN_AFTER_S)
    assert machine.tick(ct.SLEEPY_NAP_AFTER_S * 2) == "nap"
    assert machine.tick(60.0) is None  # 已经在睡，不再重复打哈欠


def test_activity_wakes_only_when_sleepy() -> None:
    machine = ct.SleepyMachine(enabled=True, clock=Clock())
    assert machine.note_activity() is None  # 醒着时碰一下不需要惊醒反应
    machine.tick(ct.SLEEPY_NAP_AFTER_S)
    assert machine.state == ct.NAPPING
    assert machine.note_activity() == "wake"
    assert machine.state == ct.AWAKE
    assert machine.note_activity() is None


def test_wake_cooldown_blocks_immediate_re_sleep() -> None:
    """刚被惊醒就接着哈欠连天会很滑稽：醒后有一段冷却。"""
    machine = ct.SleepyMachine(enabled=True, clock=Clock())
    machine.tick(ct.SLEEPY_NAP_AFTER_S)
    machine.note_activity()
    assert machine.tick(ct.SLEEPY_NAP_AFTER_S * 2) is None
    machine.tick(ct.SLEEPY_WAKE_COOLDOWN_S)
    assert machine.tick(ct.SLEEPY_YAWN_AFTER_S) == "yawn"


def test_set_enabled_off_clears_sleepy_state() -> None:
    machine = ct.SleepyMachine(enabled=True, clock=Clock())
    machine.tick(ct.SLEEPY_NAP_AFTER_S)
    machine.set_enabled(False)
    assert machine.state == ct.AWAKE
    machine.set_enabled(True)
    assert machine.tick(ct.SLEEPY_YAWN_AFTER_S - 1) is None


# ------------------------------------------------------------------ 素材与台词


def test_clip_for_prefers_first_available() -> None:
    known = {"点击回应-挠痒咯咯笑", "原地小憩沉眠"}
    assert ct.clip_for("pat", known) == "点击回应-挠痒咯咯笑"
    assert ct.clip_for("nap", known) == "原地小憩沉眠"


def test_clip_for_returns_none_without_material() -> None:
    """角色包没有对应素材时必须返回 None：调用方只出台词，绝不绑一个不存在的动画。"""
    assert ct.clip_for("yawn", {"待机呼吸休闲"}) is None
    assert ct.clip_for("pat", set()) is None


def test_clip_for_without_names_uses_preferred() -> None:
    """轻量素材库桩不暴露 names()：按首选名放行，由播放侧的守卫兜住。"""
    assert ct.clip_for("wake", None) == ct.CLIP_CANDIDATES["wake"][0]


def test_all_candidate_kinds_declared() -> None:
    for kind in ("pat", "double_tap", "yawn", "nap", "wake"):
        assert ct.CLIP_CANDIDATES[kind]
        assert all(isinstance(name, str) and name for name in ct.CLIP_CANDIDATES[kind])


def test_line_pools_are_non_empty() -> None:
    """四条链各有一个非空台词池（哈欠池是**缺素材时的降级面**，不能空着）。"""
    for pool in (ct.PAT_LINES, ct.DOUBLE_TAP_LINES, ct.WAKE_LINES, ct.YAWN_LINES):
        assert pool, "台词池不能为空：空池 = 该链只演不说，缺素材时整条链不可见"
        assert all(isinstance(line, str) and line for line in pool)


def test_pick_line_custom_rng_and_empty_pool() -> None:
    assert ct.pick_line(ct.PAT_LINES, rng=_FixedChooser(ct.PAT_LINES[1])) == ct.PAT_LINES[1]
    assert ct.pick_line(()) == ""


def test_pick_line_degrades_on_bad_rng() -> None:
    class Broken:
        def choice(self, seq):
            raise RuntimeError("no rng")

    assert ct.pick_line(ct.WAKE_LINES, rng=Broken()) in ct.WAKE_LINES


class _FixedChooser:
    def __init__(self, value) -> None:
        self._value = value

    def choice(self, seq):
        assert self._value in seq
        return self._value


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    """``FLAG_DEFAULTS`` 必须与 ``Config._initial_data`` 逐键相同。

    「配置默认值 / 规范化默认值 / 运行期热读缺省 / 菜单勾选初值」是同一个口径的四处
    呈现（本仓既有红线）。运行期若把缺省写成 ``False``，轻量配置桩（没这些键的假配置）
    会把「默认开」的功能判成关——配置说开、控制器按关判，正是这条要堵的漂移。
    """
    from pet.config import Config

    initial = Config._initial_data()
    assert set(ct.CUTE_FLAG_KEYS) == set(ct.FLAG_DEFAULTS)
    for key in ct.CUTE_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is ct.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default_not_off() -> None:
    """配置桩缺键 / 不是配置对象 / 取值抛异常 → 都回落到声明的默认值（开）。"""
    class NoGet:
        pass

    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert ct.flag_on({}, "cute_pat_enabled") is True
    assert ct.flag_on(Boom(), "cute_double_tap_enabled") is True
    assert ct.flag_on(NoGet(), "cute_sleepy_enabled") is True
    # 显式的关必须赢过默认的开
    assert ct.flag_on({"cute_pat_enabled": False}, "cute_pat_enabled") is False
    assert ct.flag_on({"cute_pat_enabled": True}, "cute_pat_enabled") is True
