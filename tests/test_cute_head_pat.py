# -*- coding: utf-8 -*-
"""摸头揉搓判定层（头部热区）的纯逻辑用例。

本模块不碰 Qt：判据是「坐标进、命中与否出」的纯函数，按公共面直接断言
（AGENTS.md 的「纯规则从公共接缝测」），拓扑接线用例分别在
``test_window_cute_extra.py``（窗口机）与 ``test_sprite_cute_extra.py``（overlay）。
"""
from __future__ import annotations

from pet import cute_head_pat as hp


# ------------------------------------------------------------------ 热区判定


def test_head_box_none_never_hits() -> None:
    """没有头部框（角色包未提供几何）时一律判不命中——不误触发摸头。"""
    assert hp.is_head_hit(100.0, 100.0, 1.0, None) is False


def test_hit_inside_head_box() -> None:
    box = (10, 10, 60, 50)
    assert hp.is_head_hit(30.0, 30.0, 1.0, box) is True


def test_miss_outside_head_box() -> None:
    box = (10, 10, 60, 50)
    assert hp.is_head_hit(80.0, 30.0, 1.0, box) is False
    assert hp.is_head_hit(30.0, 90.0, 1.0, box) is False


def test_box_is_scaled_before_hit_test() -> None:
    """局部坐标已按 scale 放大，热区也要按同一 scale 换算后才可比。"""
    box = (10, 10, 60, 50)
    # scale=2 → 热区变 (20,20,120,100)：点 (100,80) 落在放大后的框内
    assert hp.is_head_hit(100.0, 80.0, 2.0, box) is True
    # 未放大时同一点在框外
    assert hp.is_head_hit(100.0, 80.0, 1.0, box) is False


def test_box_edges_are_inclusive() -> None:
    box = (10, 10, 60, 50)
    assert hp.is_head_hit(10.0, 10.0, 1.0, box) is True
    assert hp.is_head_hit(60.0, 50.0, 1.0, box) is True


# ------------------------------------------------------------------ 素材候选


def test_clip_for_prefers_first_available() -> None:
    known = {"原地敲击桌面互动", "轻快摇摆舞"}
    assert hp.clip_for(known) == "原地敲击桌面互动"


def test_clip_for_returns_none_without_material() -> None:
    """角色包没有候选素材时返回 None：调用方只出台词，绝不绑一个不存在的动画。"""
    assert hp.clip_for({"待机呼吸休闲"}) is None
    assert hp.clip_for(set()) is None


def test_clip_for_without_names_uses_preferred() -> None:
    """轻量素材库桩不暴露 names()：按首选名放行，由播放侧的守卫兜住。"""
    assert hp.clip_for(None) == hp.CLIP_CANDIDATES[0]


def test_candidates_are_non_empty_strings() -> None:
    assert hp.CLIP_CANDIDATES
    assert all(isinstance(name, str) and name for name in hp.CLIP_CANDIDATES)


# ------------------------------------------------------------------ 台词池


def test_head_pat_lines_non_empty() -> None:
    assert hp.HEAD_PAT_LINES, "台词池不能为空：空池 = 该链只演不说"
    assert all(isinstance(line, str) and line for line in hp.HEAD_PAT_LINES)


def test_pick_line_custom_rng_and_empty_pool() -> None:
    assert hp.pick_line(hp.HEAD_PAT_LINES, rng=_Fixed(hp.HEAD_PAT_LINES[1])) == hp.HEAD_PAT_LINES[1]
    assert hp.pick_line(()) == ""


def test_pick_line_degrades_on_bad_rng() -> None:
    class Broken:
        def choice(self, seq):
            raise RuntimeError("no rng")

    assert hp.pick_line(hp.HEAD_PAT_LINES, rng=Broken()) in hp.HEAD_PAT_LINES


class _Fixed:
    def __init__(self, value) -> None:
        self._value = value

    def choice(self, seq):
        assert self._value in seq
        return self._value


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    """``FLAG_DEFAULTS`` 必须与 ``Config._initial_data`` 逐键相同（本仓既有红线）。"""
    from pet.config import Config

    initial = Config._initial_data()
    assert set(hp.HEAD_PAT_FLAG_KEYS) == set(hp.FLAG_DEFAULTS)
    for key in hp.HEAD_PAT_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is hp.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default_not_off() -> None:
    class NoGet:
        pass

    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert hp.flag_on({}, "cute_head_pat_enabled") is True
    assert hp.flag_on(Boom(), "cute_head_pat_enabled") is True
    assert hp.flag_on(NoGet(), "cute_head_pat_enabled") is True
    assert hp.flag_on({"cute_head_pat_enabled": False}, "cute_head_pat_enabled") is False
