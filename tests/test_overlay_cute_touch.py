# -*- coding: utf-8 -*-
"""可爱互动的 overlay 拓扑端到端回归（真 OverlayShell + 真 PetSprite + 合成鼠标事件）。

单元测试（tests/test_sprite_cute_touch.py）只验世界本身的判据与降级；本文件验
**接线是否真的通**：世界挂进宿主 extras、按下/拖拽采样/松手/点击四条事件路径把
手势送到世界、出演落到该 sprite 的行为控制器、台词落到该 sprite 的气泡面。

纪律（AGENTS.md 时序测试）：offscreen；同步直调事件处理器，不起真实 QTimer、不
sleep 赌时序；困意推进用替换进去的假时钟 + 直接调宿主 tick 链。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import tests.test_sprite_menu_facade as fac  # noqa: E402
from pet import cute_touch  # noqa: E402
from tests.test_overlay_dead_switches import _hit_pos, _mouse_event  # noqa: E402

app = QApplication.instance() or QApplication([])

CUTE_NAMES = ("撸猫", "哈欠连天", "原地小憩沉眠", "打瞌睡被惊醒", "点击回应-元气挥手")


class CuteLibrary(fac.RichLibrary):
    """facade 假库 + ``names()`` 面 + 可爱互动素材。

    真库的 ``names()`` 是素材清单的唯一来源（缺素材只降级的分支另有单元测试），
    这里把它补上，端到端才看得见"演了哪一段"。
    """

    def __init__(self):
        super().__init__()
        for name in CUTE_NAMES:
            self._clips[name] = fac.FakeClip(name, 24)

    def names(self):
        return sorted(self._clips)


def _make_shell(tmp_path, values=None):
    """真壳 + 录制面：``plays`` 看行为控制器被要求播什么，``says`` 看冒了什么台词。"""
    config_values = {"cute_pat_enabled": True, "cute_double_tap_enabled": True}
    config_values.update(values or {})
    shell, _lib = fac._make_shell(tmp_path, config_values)
    lib = CuteLibrary()
    shell.lib = lib
    shell.sprite.library = lib
    shell.overlay.click_feedback = None      # 音效在接线测试里只有无关副作用
    # 命中图来自当前绑定帧：换库后必须重绑+重建，否则 sprite_at 全打不中
    #（合成鼠标事件会静默走「未命中」分支，端到端用例就变成空跑）。
    shell.sprite.bind_clip("idle1")
    shell.sprite._rebuild_pixmap()
    plays: list = []
    says: list = []
    real_play_once = shell.behavior.play_once
    shell.behavior.play_once = (
        lambda sprite, name: (plays.append(str(name)), real_play_once(sprite, name))[1])
    # 台词落点收口到列表：气泡门禁/样式与本次要验的东西无关。
    shell._show_self_talk_text = lambda text: (says.append(str(text)), True)[1]
    return shell, plays, says


def _rub(shell, *, strokes=3, amplitude=60.0):
    """按住宠物在原地左右揉 strokes 次（返回最后停留的光标位置）。"""
    sprite = shell.sprite
    pos = _hit_pos(sprite)
    overlay = shell.overlay
    overlay.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, pos))
    x = float(pos[0])
    for _ in range(strokes):
        for dx in (amplitude, 0.0, -amplitude, 0.0):
            target = (x + dx, float(pos[1]))
            overlay.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, target))
    return target


def _tap(shell):
    sprite = shell.sprite
    pos = _hit_pos(sprite)
    shell.overlay.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, pos))
    shell.overlay.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, pos))
    sprite._rebuild_pixmap()  # 点击换绑后命中图要重建（同 dead_switches 用例）
    return pos


def test_world_is_wired_into_the_host_chain(tmp_path):
    """接线清单：世界在宿主 extras 尾段、overlay 上有钩子、移除时注销、显隐成对冻结。"""
    shell, _plays, _says = _make_shell(tmp_path)
    try:
        host = shell._main_host
        assert host.cute is shell._cute
        assert host.extras[-1] is host.cute          # 消费方：读结算后的 sprite 状态
        assert shell.overlay.cute is host.cute
        assert shell.overlay._press_cb == shell._on_sprite_pressed
        assert shell.overlay._drag_motion_cb == shell._on_sprite_drag_motion
        assert host.cute.forget in shell.overlay._sprite_removed_listeners
    finally:
        shell._delete_runtime_marker()


def test_rubbing_in_place_gives_a_petting_response(tmp_path):
    shell, plays, says = _make_shell(tmp_path)
    try:
        release_at = _rub(shell)
        shell.overlay.mouseReleaseEvent(
            _mouse_event(QEvent.Type.MouseButtonRelease, release_at))
        assert "撸猫" in plays
        assert says and says[-1] in cute_touch.PAT_LINES
    finally:
        shell._delete_runtime_marker()


def test_dragging_across_the_screen_is_not_a_pet(tmp_path):
    """一路搬走 = 普通拖拽：既有的「松手回待机」语义不因新开关而变少。"""
    shell, plays, says = _make_shell(tmp_path)
    try:
        sprite = shell.sprite
        pos = _hit_pos(sprite)
        start_x = sprite.pos.x()
        overlay = shell.overlay
        overlay.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, pos))
        x = float(pos[0])
        for step in range(1, 10):
            overlay.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, (x + step * 90.0, pos[1])))
        overlay.mouseReleaseEvent(_mouse_event(
            QEvent.Type.MouseButtonRelease, (x + 9 * 90.0, pos[1])))
        # 拖拽确实发生了（否则这两条断言只是空跑）；右缘钳位后仍应比起点更靠右
        assert sprite.pos.x() > start_x
        assert plays == []
        assert says == []
    finally:
        shell._delete_runtime_marker()


def test_double_tap_upgrades_the_second_click(tmp_path):
    shell, plays, says = _make_shell(tmp_path)
    try:
        clicked: list = []
        real_clicked = shell.behavior.on_sprite_clicked
        shell.behavior.on_sprite_clicked = (
            lambda target: (clicked.append(target), real_clicked(target))[1])
        _tap(shell)
        assert clicked == [shell.sprite]        # 第一下的普通点击链路一字未改
        first_lines = len(says)
        _tap(shell)
        assert "点击回应-元气挥手" in plays
        assert says and says[-1] in cute_touch.DOUBLE_TAP_LINES
        assert len(says) == first_lines + 1     # 第二下只多这一句
    finally:
        shell._delete_runtime_marker()


def test_pat_switch_off_leaves_the_drag_release_untouched(tmp_path):
    shell, plays, says = _make_shell(tmp_path, {"cute_pat_enabled": False})
    try:
        start_x = float(_hit_pos(shell.sprite)[0])
        release_at = _rub(shell)
        shell.overlay.mouseReleaseEvent(
            _mouse_event(QEvent.Type.MouseButtonRelease, release_at))
        assert shell.sprite.pos.x() != start_x        # 揉动真的发生了
        assert plays == [] and says == []
        assert shell._cute.strokes_of(shell.sprite) == 0   # 关掉就不记账
    finally:
        shell._delete_runtime_marker()


def test_sleepiness_advances_on_the_host_tick_chain(tmp_path):
    """困意由宿主 tick 链（extras）驱动：推进假钟到阈值就自己演一段哈欠。"""
    shell, plays, _says = _make_shell(tmp_path, {"cute_sleepy_enabled": True})
    try:
        world = shell._cute
        clock = [1000.0]
        world._clock = lambda: clock[0]
        world.clear_all()
        host = shell._main_host
        host.tick(0.016)                       # 建基线
        clock[0] += cute_touch.SLEEPY_YAWN_AFTER_S - 1.0
        host.tick(0.016)
        assert "哈欠连天" not in plays
        clock[0] += 1.0
        host.tick(0.016)
        assert plays == ["哈欠连天"]
    finally:
        shell._delete_runtime_marker()
