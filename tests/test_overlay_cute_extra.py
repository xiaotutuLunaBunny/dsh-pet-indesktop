# -*- coding: utf-8 -*-
"""复杂互动增补的 overlay 拓扑端到端接线回归（真 OverlayShell + 真 PetSprite + 合成鼠标事件）。

单元测试（``tests/test_sprite_cute_extra.py``）只验世界本身的判据与降级；本文件验
**接线是否真的通**：增补世界挂进宿主 extras 尾段、碰壁回调接进物理控制器、退出注销挂上
监听、点击热区经 overlay 的松手分发把坐标送到世界——与 ``tests/test_overlay_cute_touch.py``
同款（那是三链的红线，本文件是增补链的同构对照，二者互不改动）。

纪律（AGENTS.md 时序测试）：offscreen；同步直调事件处理器，不起真实 QTimer、不 sleep
赌时序；头顶热区用桩固定放大盒，避免依赖具体角色几何。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import tests.test_sprite_menu_facade as fac  # noqa: E402
from pet import cute_head_pat  # noqa: E402
from tests.test_overlay_dead_switches import _hit_pos, _mouse_event  # noqa: E402

app = QApplication.instance() or QApplication([])

# 增补链出演素材（缺素材只降级的分支另有单元测试，这里补全好端到端"演了哪一段"）
EXTRA_NAMES = ("点击回应-挠痒咯咯笑", "大口吃零食", "被吓一跳", "打瞌睡被惊醒")


class ExtraLibrary(fac.RichLibrary):
    """facade 假库 + ``names()`` 面 + 增补链素材。

    真库的 ``names()`` 是候选素材降级的唯一判据，端到端才看得见摸头演了哪一段。
    """

    def __init__(self):
        super().__init__()
        for name in EXTRA_NAMES:
            self._clips[name] = fac.FakeClip(name, 24)

    def names(self):
        return sorted(self._clips)


def _make_shell(tmp_path, values=None):
    """真壳 + 录制面：``plays`` 看行为控制器被要求播什么，``says`` 看冒了什么台词。

    只留摸头这一条增补链默认开，其余增补链和三链全关——断言只看见被测的那一条增量。
    """
    base = {
        "cute_head_pat_enabled": True,
        "cute_pat_enabled": False, "cute_double_tap_enabled": False,
        "cute_sleepy_enabled": False, "cute_gaze_follow_enabled": False,
        "cute_flick_react_enabled": False, "cute_feed_enabled": False,
        "cute_mood_enabled": False, "cute_companion_enabled": False,
    }
    base.update(values or {})
    shell, _lib = fac._make_shell(tmp_path, base)
    lib = ExtraLibrary()
    shell.lib = lib
    shell.sprite.library = lib
    shell.overlay.click_feedback = None       # 音效在接线测试里只有无关副作用
    shell.sprite.bind_clip("idle1")
    shell.sprite._rebuild_pixmap()            # 换库后重建命中图，否则点不中（空跑）
    plays: list = []
    says: list = []
    real_play_once = shell.behavior.play_once
    shell.behavior.play_once = (
        lambda sprite, name: (plays.append(str(name)), real_play_once(sprite, name))[1])
    shell._show_self_talk_text = lambda text: (says.append(str(text)), True)[1]
    return shell, plays, says


def _click_head(shell):
    """命中宠物中心的一次单击（按下即松手，不升级为拖拽）。"""
    pos = _hit_pos(shell.sprite)
    overlay = shell.overlay
    overlay.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, pos))
    overlay.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, pos))


def test_extra_world_is_wired_into_the_host_chain(tmp_path):
    """接线清单：世界在 extras 尾段、overlay 上有引用、碰壁回调接进物理、移除时注销。"""
    shell, _plays, _says = _make_shell(tmp_path)
    try:
        host = shell._main_host
        assert host.cute_extra is not None, "建壳时未装配增补世界"
        assert host.cute_extra in host.extras
        # 可爱互动仍占 extras 末位（三链接线契约），增补世界排在其前
        assert host.extras[-1] is host.cute
        assert host.extras.index(host.cute_extra) < host.extras.index(host.cute)
        assert shell.overlay.cute_extra is host.cute_extra
        assert host.physics.on_bounce == shell._on_sprite_physics_bounce
        assert host.cute_extra.forget in shell.overlay._sprite_removed_listeners
    finally:
        shell._delete_runtime_marker()


def test_head_click_end_to_end_appends_without_consuming(tmp_path):
    """头顶单击：在普通点击反馈之上追加摸头回应，且不吃掉这一下（既有反馈照走）。"""
    shell, plays, says = _make_shell(tmp_path)
    try:
        shell._main_host.cute_extra._head_box_fn = lambda sprite: (0.0, 0.0, 1e6, 1e6)
        clicked: list = []
        real_clicked = shell.behavior.on_sprite_clicked
        shell.behavior.on_sprite_clicked = (
            lambda target: (clicked.append(target), real_clicked(target))[1])
        _click_head(shell)
        assert "点击回应-挠痒咯咯笑" in plays          # 追加了摸头演出
        assert any(line in cute_head_pat.HEAD_PAT_LINES for line in says)
        assert clicked == [shell.sprite]              # 普通点击链路一字未改
    finally:
        shell._delete_runtime_marker()


def test_body_click_is_not_a_head_pat(tmp_path):
    """热区外（身体）的普通点击不追加摸头——既有反馈逐字不变。"""
    shell, plays, says = _make_shell(tmp_path)
    try:
        # 头顶盒收到左上角 1×1：中心点击落在盒子外
        shell._main_host.cute_extra._head_box_fn = lambda sprite: (0.0, 0.0, 1.0, 1.0)
        _click_head(shell)
        assert "点击回应-挠痒咯咯笑" not in plays
        assert not any(line in cute_head_pat.HEAD_PAT_LINES for line in says)
    finally:
        shell._delete_runtime_marker()


def test_head_switch_off_hot_change_stops_the_reaction(tmp_path):
    """关开关即热生效：config 落 False 后同一击不再追加摸头（世界每击前热读）。"""
    shell, plays, says = _make_shell(tmp_path)
    try:
        shell._main_host.cute_extra._head_box_fn = lambda sprite: (0.0, 0.0, 1e6, 1e6)
        shell._config.set("cute_head_pat_enabled", False)
        _click_head(shell)
        assert "点击回应-挠痒咯咯笑" not in plays
        assert not any(line in cute_head_pat.HEAD_PAT_LINES for line in says)
    finally:
        shell._delete_runtime_marker()
