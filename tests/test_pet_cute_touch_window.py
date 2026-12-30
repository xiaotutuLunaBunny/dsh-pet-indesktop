# -*- coding: utf-8 -*-
"""可爱互动的窗口机（legacy PetWindow）接线用例。

事件形态复用 ``tests/test_pet_interaction_locks.py`` 的合成鼠标事件 + 假大屏
（无边界环境），断言只看**公共可见效果**：切到哪条动画、冒了哪句台词。
困意推进用注入时钟同步直调 ``_on_tick()``，不起真实定时器、不 sleep 赌时序。
"""
from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from pet import cute_touch
from pet.config import Config
from pet.window import PetWindow

from tests.pet_window_fakes import FakeClip, FakeLibrary

CUTE_NAMES = ("撸猫", "哈欠连天", "原地小憩沉眠", "打瞌睡被惊醒", "点击回应-元气挥手")


class CuteLibrary(FakeLibrary):
    """素材库里补上可爱互动用到的动画名（缺素材的降级由纯逻辑用例锁定）。"""

    def __init__(self) -> None:
        super().__init__()
        for name in CUTE_NAMES:
            self._clips[name] = FakeClip()

    def names(self):
        return [*super().names(), *CUTE_NAMES]


class _NoYawnLibrary(CuteLibrary):
    """把哈欠素材摘掉：模拟实机在默认角色（shenshen）上量到的缺素材形态。"""

    def names(self):
        return [n for n in super().names() if n != "哈欠连天"]


class _BigScreen:
    """无边界假屏（理由同 tests/test_pet_interaction_locks.py 的同名桩）。"""

    def name(self):
        return "big"

    def availableGeometry(self):  # noqa: N802
        return QRect(0, 0, 4096, 3072)

    def geometry(self):  # noqa: N802
        return self.availableGeometry()

    def devicePixelRatio(self):  # noqa: N802
        return 1.0


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_multiscreen_snapshot(monkeypatch):
    from pet import window_placement

    monkeypatch.setattr(window_placement, "desktop_area", lambda: None)


def _press(global_pos: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress, global_pos, global_pos,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )


def _release(global_pos: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease, global_pos, global_pos,
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    )


def _move(global_pos: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseMove, global_pos, global_pos,
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )


def _make_win(app, tmp_path, **overrides) -> PetWindow:
    cfg = Config(base=tmp_path)
    for key, value in overrides.items():
        cfg.set(key, value)
    win = PetWindow(CuteLibrary(), cfg)
    win.resize(100, 100)
    win.show()
    win._is_in_interactive_area = lambda pos: True
    win._screen_available = lambda *a, **k: _BigScreen()
    # 台词呈现面收口到一个列表：断言"冒了哪句"，不关心气泡控件内部。
    win.shown_lines = []
    win._show_self_talk_text = lambda text: (win.shown_lines.append(str(text)), True)[1]
    # 关掉点击台词/音效/回旋等既有反馈，让断言只看见可爱互动这一族增量。
    win.cfg.set("click_sound_enabled", False)
    win.cfg.set("click_show_self_talk", False)
    win._cute._timer.stop()
    return win


def _rub(win: PetWindow, *, cx: float = 500.0, cy: float = 500.0,
         amplitude: float = 60.0, strokes: int = 3) -> None:
    """按住后在原地左右揉 strokes 次（先拖出阈值，再往复）。"""
    win.mousePressEvent(_press(QPointF(cx, cy)))
    for _ in range(strokes):
        for dx in (amplitude, 0.0, -amplitude, 0.0):
            win.mouseMoveEvent(_move(QPointF(cx + dx, cy)))


def _tap(win: PetWindow, pos: QPointF) -> None:
    win.mousePressEvent(_press(pos))
    win.mouseReleaseEvent(_release(pos))


# ------------------------------------------------------------------ 抚摸


def test_rubbing_then_release_gives_a_petting_response(app, tmp_path):
    win = _make_win(app, tmp_path)
    _rub(win)
    win.mouseReleaseEvent(_release(QPointF(500.0, 500.0)))
    assert win.anim == "撸猫"
    assert win.shown_lines and win.shown_lines[0] in cute_touch.PAT_LINES
    win.close()


def test_plain_drag_release_stays_on_the_idle_chain(app, tmp_path):
    """一路搬走不是抚摸：既有的「松手回待机」语义逐字不变。"""
    win = _make_win(app, tmp_path)
    start = QPointF(400.0, 400.0)
    win.mousePressEvent(_press(start))
    for step in range(1, 12):
        win.mouseMoveEvent(_move(QPointF(400.0 + step * 90.0, 400.0)))
    win.mouseReleaseEvent(_release(QPointF(1400.0, 400.0)))
    assert win.anim in list(win.idles)
    assert win.shown_lines == []
    win.close()


def test_pat_switch_off_restores_previous_release_behavior(app, tmp_path):
    win = _make_win(app, tmp_path, cute_pat_enabled=False)
    _rub(win)
    win.mouseReleaseEvent(_release(QPointF(500.0, 500.0)))
    assert win.anim in list(win.idles)
    assert win.shown_lines == []
    win.close()


# ------------------------------------------------------------------ 双击


def test_double_tap_upgrades_the_second_click(app, tmp_path, monkeypatch):
    # 普通点击池里本身也含「点击回应-元气挥手」且随机抽取；固定抽签避免偶发撞车。
    monkeypatch.setattr(PetWindow, "_pick", staticmethod(lambda pool, exclude=None: "点击回应-开心跃动"))
    win = _make_win(app, tmp_path)
    pos = QPointF(300.0, 300.0)
    _tap(win, pos)
    first_click_anim = win.anim
    assert first_click_anim in list(win.clicks)
    assert win.shown_lines == []  # 第一下的普通点击反馈没有被改动
    _tap(win, pos)
    assert win.anim == "点击回应-元气挥手"
    assert win.shown_lines and win.shown_lines[0] in cute_touch.DOUBLE_TAP_LINES
    assert first_click_anim != win.anim
    win.close()


def test_third_rapid_tap_falls_back_to_normal_click(app, tmp_path):
    win = _make_win(app, tmp_path)
    pos = QPointF(300.0, 300.0)
    _tap(win, pos)
    _tap(win, pos)
    assert len(win.shown_lines) == 1
    _tap(win, pos)
    assert len(win.shown_lines) == 1
    assert win.anim in list(win.clicks)
    win.close()


def test_double_tap_switch_off_keeps_plain_clicks(app, tmp_path, monkeypatch):
    monkeypatch.setattr(PetWindow, "_pick", staticmethod(lambda pool, exclude=None: "点击回应-开心跃动"))
    win = _make_win(app, tmp_path, cute_double_tap_enabled=False)
    pos = QPointF(300.0, 300.0)
    _tap(win, pos)
    _tap(win, pos)
    assert win.shown_lines == []
    assert win.anim != "点击回应-元气挥手"
    win.close()


# ------------------------------------------------------------------ 犯困


def test_double_tap_yields_to_golden_spin_on_click(app, tmp_path):
    """「点击触发黄金回旋」是显式开启的功能，连点在它那里是累计圈数：双击惊喜让位。"""
    win = _make_win(app, tmp_path, golden_spin_on_click=True, golden_spin_direct=True)
    pos = QPointF(300.0, 300.0)
    spin = win._golden_spin
    _tap(win, pos)
    _tap(win, pos)
    assert spin.active and spin.queued_turns == 2  # 两下都归回旋，没有被双击抢走
    assert win.shown_lines == []
    win.close()


def _sleepy_clock(win: PetWindow):
    """把控制器的困意节拍换成可推进的假时钟（不起真实 QTimer）。"""
    fake = [0.0]
    cute = win._cute
    cute._clock = lambda: fake[0]
    cute._timer.stop()
    cute.sync_enabled()
    cute._timer.stop()
    return cute, fake


def test_long_idle_yawns_then_naps(app, tmp_path):
    win = _make_win(app, tmp_path)
    cute, fake = _sleepy_clock(win)
    fake[0] = cute_touch.SLEEPY_YAWN_AFTER_S - 1.0
    cute._on_tick()
    assert win.anim != "哈欠连天"
    fake[0] += 1.0
    cute._on_tick()
    assert win.anim == "哈欠连天"
    assert win.shown_lines == []  # 打哈欠不冒泡
    fake[0] += cute_touch.SLEEPY_NAP_AFTER_S - cute_touch.SLEEPY_YAWN_AFTER_S
    cute._on_tick()
    assert win.anim == "原地小憩沉眠"
    win.close()


def test_yawn_without_clip_says_it_is_sleepy(app, tmp_path):
    """没有哈欠素材 = 缺素材降级成一句台词，困意第一步不能什么都不演。

    「演成了才闭嘴」这条口径与 overlay 世界同构（见
    ``test_sprite_cute_touch.py::test_yawn_without_material_falls_back_to_a_line``）。
    """
    win = _make_win(app, tmp_path)
    win.lib = _NoYawnLibrary()
    cute, fake = _sleepy_clock(win)
    before = win.anim
    fake[0] = cute_touch.SLEEPY_YAWN_AFTER_S + 1.0
    cute._on_tick()
    assert win.anim == before, "库里没有哈欠素材就不该硬绑"
    assert win.shown_lines and win.shown_lines[-1] in cute_touch.YAWN_LINES
    win.close()


def test_being_poked_while_napping_wakes_the_pet(app, tmp_path):
    win = _make_win(app, tmp_path)
    cute, fake = _sleepy_clock(win)
    fake[0] = cute_touch.SLEEPY_NAP_AFTER_S
    cute._on_tick()
    assert win.anim == "原地小憩沉眠"
    win.mark_activity()  # 公共活跃锚点：碰一下/联动事件都走这里
    fake[0] += 1.0
    cute._on_tick()
    assert win.anim == "打瞌睡被惊醒"
    assert win.shown_lines and win.shown_lines[0] in cute_touch.WAKE_LINES
    win.close()


def test_sleepy_switch_off_never_starts_the_beat(app, tmp_path):
    win = _make_win(app, tmp_path, cute_sleepy_enabled=False)
    cute = win._cute
    cute._clock = lambda: 10_000.0
    cute.sync_enabled()
    assert cute._timer.isActive() is False
    assert cute.sleepy_enabled is False
    win.close()


def test_cute_flags_write_through_and_reach_the_controller(app, tmp_path):
    """菜单/设置页的写入口：落盘 + 控制器热读（关掉就不再演）。"""
    win = _make_win(app, tmp_path)
    win.set_cute_pat_enabled(False)
    assert win.cfg.get("cute_pat_enabled") is False
    _rub(win)
    win.mouseReleaseEvent(_release(QPointF(500.0, 500.0)))
    assert win.anim in list(win.idles)
    win.set_cute_pat_enabled(True)
    _rub(win)
    win.mouseReleaseEvent(_release(QPointF(500.0, 500.0)))
    assert win.anim == "撸猫"
    win.close()
