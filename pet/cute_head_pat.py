# -*- coding: utf-8 -*-
"""摸头揉搓判定层：点击落在头部热区时给一段专属回应。

判据：用户单次点击落在头部框（``catalog.character_head_box``）范围内时触发，
与既有的「点击回应」路径互不干涉（不替换既有反馈，只有识别到"在摸头"时才追加）。
"""
from __future__ import annotations

import random
from typing import Any, Iterable

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_head_pat_enabled": True,
}

HEAD_PAT_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    """热读开关：每次判定现读配置，热改即时生效。"""
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


# ---------------------------------------------------------------- 素材候选
CLIP_CANDIDATES: tuple[str, ...] = (
    "点击回应-挠痒咯咯笑",
    "原地敲击桌面互动",
    "轻快摇摆舞",
)

# ---------------------------------------------------------------- 台词池
HEAD_PAT_LINES: tuple[str, ...] = (
    "头顶是最敏感的地方呀…嘿嘿",
    "摸摸头，今天也要元气满满哦",
    "唔…头发要炸了啦",
    "被摸头的话…会乖一整天的哦",
    "只有头顶可以摸，其他地方…也不行啦！",
)

_DEFAULT_RNG = random.Random()


def clip_for(known_names: Any) -> str | None:
    """按候选优先级挑一个素材库里真的有的动画名。"""
    if known_names is None:
        return str(CLIP_CANDIDATES[0])
    try:
        known = set(known_names)
    except TypeError:
        return str(CLIP_CANDIDATES[0])
    for name in CLIP_CANDIDATES:
        if name in known:
            return str(name)
    return None


def is_head_hit(local_x: float, local_y: float, scale: float,
                head_box: tuple[int, int, int, int] | None) -> bool:
    """判断点击局部坐标是否落在头部热区。

    ``local_x/local_y`` 是窗口/sprite 内的局部逻辑坐标（已考虑 scale）；
    ``head_box`` 是逻辑 640×360 坐标的 (x1, y1, x2, y2)。
    如果 ``head_box`` 为 None，返回 False（不触发）。
    """
    if head_box is None:
        return False
    x1, y1, x2, y2 = head_box
    # 换算到局部坐标（乘 scale）
    sx1, sy1 = x1 * scale, y1 * scale
    sx2, sy2 = x2 * scale, y2 * scale
    return sx1 <= local_x <= sx2 and sy1 <= local_y <= sy2


def pick_line(lines: Iterable[str], *, rng: Any = None) -> str:
    """随机一条台词；空池返回空串。"""
    values = [str(line) for line in (lines or ()) if str(line)]
    if not values:
        return ""
    r = rng if rng is not None else _DEFAULT_RNG
    chooser = getattr(r, "choice", None)
    if not callable(chooser):
        return values[0]
    try:
        return str(chooser(values))
    except Exception:
        return values[0]


__all__ = [
    "CLIP_CANDIDATES", "FLAG_DEFAULTS", "HEAD_PAT_FLAG_KEYS",
    "HEAD_PAT_LINES", "clip_for", "flag_on", "is_head_hit", "pick_line",
]
