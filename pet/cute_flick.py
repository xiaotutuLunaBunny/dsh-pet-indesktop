# -*- coding: utf-8 -*-
"""抛掷反应判据层：被甩出/弹弓飞行中的反弹吐槽与落地演出。

本模块只做**反应判定**（纯函数），物理积分仍由既有 ``physics.py`` /
``sprite_physics.py`` 负责；接线层在 physics tick 结算后把 bounce/rest 事件
喂给本模块，由本模块决定"该不该演、演什么"。
"""
from __future__ import annotations

import random
import time
from typing import Any, Iterable

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_flick_react_enabled": True,
}

FLICK_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


# ---------------------------------------------------------------- 阈值常量
MIN_BOUNCE_SPEED = 200.0     # px/s：低于此速度的碰壁不配吐槽
BOUNCE_COOLDOWN_S = 0.6      # 同墙冷却
SCARED_PEAK_SPEED = 500.0    # 峰值速度超过此值 → 受惊而非头晕

# ---------------------------------------------------------------- 素材候选
CLIP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "dizzy": ("三球抛接", "用鲸鱼尾巴拍打地面"),
    "scared": ("被吓一跳", "打瞌睡被惊醒"),
}

# ---------------------------------------------------------------- 台词池
BOUNCE_LINES: tuple[str, ...] = (
    "哇啊！墙！墙墙墙！",
    "哎哟——谁把墙挪过来了！",
    "这不是我的赛道！",
    "碰壁了碰壁了…",
)

DIZZY_LINES: tuple[str, ...] = (
    "头好晕…转圈圈…",
    "地心引力你给我等着！",
    "我…我是宇航员…",
    "下次…记得带头盔…",
)

SCARED_LINES: tuple[str, ...] = (
    "呀啊啊啊！！！要死了要死了！",
    "放我下来放我下来放我下来！",
    "我是无辜的——！",
)

_DEFAULT_RNG = random.Random()


def clip_for(kind: str, known_names: Any) -> str | None:
    """按候选优先级挑一个素材库里真的有的动画名。"""
    candidates = CLIP_CANDIDATES.get(kind, ())
    if not candidates:
        return None
    if known_names is None:
        return str(candidates[0])
    try:
        known = set(known_names)
    except TypeError:
        return str(candidates[0])
    for name in candidates:
        if name in known:
            return str(name)
    return None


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


class FlickReaction:
    """抛掷反应状态机：由接线层喂 bounce/rest 事件。"""

    def __init__(self, *, clock=None, rng: Any = None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self._last_bounce_at: float = 0.0
        self._peak_speed: float = 0.0
        self._bounce_count: int = 0

    def reset(self) -> None:
        """每次抛掷开始时清零（由接线层在 enter physics mode 时调用）。"""
        self._last_bounce_at = 0.0
        self._peak_speed = 0.0
        self._bounce_count = 0

    def on_bounce(self, speed: float, now: float | None = None) -> str | None:
        """碰壁事件；返回 ``"bounce_line"`` 表示该吐槽，None 表示不演。"""
        now = float(self._clock() if now is None else now)
        if speed < MIN_BOUNCE_SPEED:
            return None
        if now - self._last_bounce_at < BOUNCE_COOLDOWN_S:
            return None
        self._last_bounce_at = now
        self._peak_speed = max(self._peak_speed, speed)
        self._bounce_count += 1
        return "bounce_line"

    def on_rest(self, now: float | None = None) -> str | None:
        """落地静止事件；返回 ``"dizzy"`` / ``"scared"`` / None。"""
        del now  # 暂不使用，保留接口一致性
        if self._bounce_count == 0:
            # 没碰壁就落地 = 低速滑出，不演
            return None
        if self._peak_speed >= SCARED_PEAK_SPEED:
            return "scared"
        if self._bounce_count >= 2:
            return "dizzy"
        return None

    @property
    def bounce_lines(self):
        return BOUNCE_LINES

    @property
    def landing_lines(self, kind: str = "dizzy"):
        del kind
        return DIZZY_LINES

    def lines_for(self, event: str) -> tuple[str, ...]:
        if event == "bounce_line":
            return BOUNCE_LINES
        if event == "scared":
            return SCARED_LINES
        return DIZZY_LINES

    def pick(self, lines: Iterable[str]) -> str:
        return pick_line(lines, rng=self._rng)


__all__ = [
    "BOUNCE_COOLDOWN_S", "BOUNCE_LINES", "CLIP_CANDIDATES",
    "DIZZY_LINES", "FLAG_DEFAULTS", "FLICK_FLAG_KEYS",
    "MIN_BOUNCE_SPEED", "SCARED_LINES", "SCARED_PEAK_SPEED",
    "FlickReaction", "clip_for", "flag_on", "pick_line",
]
