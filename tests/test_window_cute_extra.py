# -*- coding: utf-8 -*-
"""复杂互动增补的窗口机（legacy PetWindow）接线用例。

判据在各 ``pet/cute_*.py``（已由对应 ``test_cute_*.py`` 锁死），本文件只验**接线层**：
控制器怎么被事件喂、出演/台词落到哪、开关写穿（落盘 + 热读）、以及与 overlay 世界
（``test_sprite_cute_extra.py``）必须一致的同源语义。

纪律（AGENTS.md 时序测试）：节拍定时器停表、交互都是事件驱动（不靠 1s 表推进），
不起真实定时器、不 sleep 赌时序。头部热区用桩固定放大盒，避免依赖具体角色几何。
"""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from pet import cute_feed, cute_flick, cute_head_pat
from pet.config import Config
from pet.window import PetWindow

from tests.pet_window_fakes import FakeClip, FakeLibrary

EXTRA_NAMES = (
    "点击回应-挠痒咯咯笑", "大口吃零食", "吃早餐",
    "被吓一跳", "三球抛接", "用鲸鱼尾巴拍打地面", "打瞌睡被惊醒",
)


class ExtraLibrary(FakeLibrary):
    """素材库补上增补链用到的动画名（缺素材降级由纯逻辑用例锁定）。"""

    def __init__(self) -> None:
        super().__init__()
        for name in EXTRA_NAMES:
            self._clips[name] = FakeClip()

    def names(self):
        return [*super().names(), *EXTRA_NAMES]


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _no_multiscreen_snapshot(monkeypatch):
    from pet import window_placement

    monkeypatch.setattr(window_placement, "desktop_area", lambda: None)


def _make_win(app, tmp_path, **overrides) -> PetWindow:
    cfg = Config(base=tmp_path)
    for key, value in overrides.items():
        cfg.set(key, value)
    win = PetWindow(ExtraLibrary(), cfg)
    win.resize(100, 100)
    win.show()
    win._is_in_interactive_area = lambda pos: True
    extra = win._cute_extra
    extra._timer.stop()  # 停表：交互都由事件直接驱动，不靠后台节拍
    # 出演/台词面收口到列表：断言"演了哪段、冒了哪句"，不碰真实动画与气泡。
    win.plays = []
    win.switcheds = []
    win.shown_lines = []
    extra._head_box = lambda: (0.0, 0.0, 1.0e6, 1.0e6)  # 放大盒：点局部坐标必命中
    win.request_link_anim = lambda clip, *a, **k: win.plays.append(clip)
    win.switch_clip = lambda clip, *a, **k: win.switcheds.append(clip)
    win._show_self_talk_text = lambda text: (win.shown_lines.append(str(text)), True)[1]
    # 关掉既有点击反馈，让断言只看见增补这一族增量。
    win.cfg.set("click_sound_enabled", False)
    win.cfg.set("click_show_self_talk", False)
    win.cfg.set("cute_pat_enabled", False)
    win.cfg.set("cute_double_tap_enabled", False)
    return win


# ------------------------------------------------------------------ 摸头


def test_head_click_appends_reaction_without_consuming(app, tmp_path):
    win = _make_win(app, tmp_path, cute_head_pat_enabled=True)
    consumed = win._cute_extra.on_click_head(20.0, 20.0)
    assert consumed is False  # 普通点击反馈一个字都不改
    assert win.plays and win.plays[-1] == "点击回应-挠痒咯咯笑"
    assert win.shown_lines and win.shown_lines[0] in cute_head_pat.HEAD_PAT_LINES
    win.close()


def test_head_switch_off_records_nothing(app, tmp_path):
    win = _make_win(app, tmp_path, cute_head_pat_enabled=False)
    assert win._cute_extra.on_click_head(20.0, 20.0) is False
    assert win.plays == [] and win.shown_lines == []
    win.close()


def test_head_pat_without_material_only_says(app, tmp_path):
    win = _make_win(app, tmp_path, cute_head_pat_enabled=True)
    win.lib = FakeLibrary()  # 候选素材一个都没有 → 只出台词
    win._cute_extra.on_click_head(20.0, 20.0)
    assert win.plays == []
    assert win.shown_lines and win.shown_lines[0] in cute_head_pat.HEAD_PAT_LINES
    win.close()


# ------------------------------------------------------------------ 开关写穿 / 热读


def test_flag_write_through_reaches_the_controller(app, tmp_path):
    """set_cute_*_enabled：落盘 + 控制器热读（关掉就不再演）。"""
    win = _make_win(app, tmp_path)
    win.set_cute_head_pat_enabled(False)
    assert win.cfg.get("cute_head_pat_enabled") is False
    assert win._cute_extra.on_click_head(20.0, 20.0) is False
    assert win.shown_lines == []
    win.set_cute_head_pat_enabled(True)
    win._cute_extra.on_click_head(20.0, 20.0)
    assert win.shown_lines and win.shown_lines[0] in cute_head_pat.HEAD_PAT_LINES
    win.close()


# ------------------------------------------------------------------ 抛掷反应


def test_bounce_then_hard_landing_reacts(app, tmp_path):
    win = _make_win(app, tmp_path, cute_flick_react_enabled=True)
    extra = win._cute_extra
    extra.on_physics_enter()
    extra.on_physics_bounce(600.0)  # 高速碰壁 → 吐槽
    assert win.shown_lines and win.shown_lines[-1] in cute_flick.BOUNCE_LINES
    extra.on_physics_rest()  # 落地：峰值高 → 受惊
    assert win.switcheds and win.switcheds[-1] in cute_flick.CLIP_CANDIDATES["scared"]
    win.close()


def test_flick_switch_off_is_noop(app, tmp_path):
    win = _make_win(app, tmp_path, cute_flick_react_enabled=False)
    extra = win._cute_extra
    extra.on_physics_enter()
    extra.on_physics_bounce(600.0)
    extra.on_physics_rest()
    assert win.shown_lines == [] and win.switcheds == []
    win.close()


# ------------------------------------------------------------------ 喂食


def test_feed_plays_says_and_notes_mood(app, tmp_path):
    win = _make_win(app, tmp_path, cute_feed_enabled=True, cute_mood_enabled=True)
    win.feed_pet("零食")  # 偏好 20 → eat_favorite
    assert win.plays and win.plays[-1] == "大口吃零食"
    assert win.shown_lines
    m = win._cute_extra._mood
    assert m is not None and m.affinity > 0.0
    win.close()


def test_feed_switch_off_is_noop(app, tmp_path):
    win = _make_win(app, tmp_path, cute_feed_enabled=False)
    win.feed_pet("零食")
    assert win.plays == [] and win.shown_lines == []
    win.close()


# ------------------------------------------------------------------ 小跟班


def test_companion_toggle_open_then_close(app, tmp_path):
    win = _make_win(app, tmp_path, cute_companion_enabled=True)
    assert win.companion_active() is False
    win.toggle_companion()
    assert win.companion_active() is True
    win.toggle_companion()
    assert win.companion_active() is False
    win.close()


def test_companion_disabled_never_opens(app, tmp_path):
    win = _make_win(app, tmp_path, cute_companion_enabled=False)
    win.toggle_companion()
    assert win.companion_active() is False
    win.close()


# ------------------------------------------------------------------ 心情持久化


def test_shutdown_persists_mood_state_file(app, tmp_path):
    win = _make_win(app, tmp_path, cute_feed_enabled=True, cute_mood_enabled=True)
    win.feed_pet("正餐")
    extra = win._cute_extra
    affinity = extra._mood.affinity
    extra.shutdown()
    slot = getattr(win.cfg, "instance_id", "") or "0"
    path = str(win.cfg.dir) + f"/cute-mood-slot-{slot}.json"
    from pet import cute_mood

    reloaded = cute_mood.MoodMachine.load(path)
    assert reloaded.affinity == affinity
    win.close()
