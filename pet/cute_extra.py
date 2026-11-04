# -*- coding: utf-8 -*-
"""复杂互动增补的统一开关声明。

六个新键的默认值在此集中声明（config.py 的 `_initial_data` / `normalize`
/ 菜单初值 / 运行期热读缺省都读这里），保证口径一致。
"""
from __future__ import annotations

from . import (
    cute_companion,
    cute_feed,
    cute_flick,
    cute_gaze,
    cute_head_pat,
    cute_mood,
)

# 全部新增开关键 → 默认值（唯一声明处）
EXTRA_FLAG_DEFAULTS: dict[str, bool] = {
    **cute_head_pat.FLAG_DEFAULTS,
    **cute_gaze.FLAG_DEFAULTS,
    **cute_flick.FLAG_DEFAULTS,
    **cute_feed.FLAG_DEFAULTS,
    **cute_companion.FLAG_DEFAULTS,
    **cute_mood.FLAG_DEFAULTS,
}

EXTRA_FLAG_KEYS = tuple(EXTRA_FLAG_DEFAULTS)


def flag_on(config, key: str) -> bool:
    """热读增补开关键（默认值取自本模块的集中声明，缺配不炸）。"""
    fallback = bool(EXTRA_FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


__all__ = ["EXTRA_FLAG_DEFAULTS", "EXTRA_FLAG_KEYS", "flag_on"]
