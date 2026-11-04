# -*- coding: utf-8 -*-
"""心情与亲密度养成判据层。

纯逻辑、不依赖 Qt、不读墙钟。持久化走独立状态文件 ``cute-mood-slot-N.json``，
本模块只负责内存态推进与接口。
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any, Iterable

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_mood_enabled": True,
}

MOOD_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


# ---------------------------------------------------------------- 常量
AFFINITY_MAX = 100.0
AFFINITY_DECAY_PER_S = 0.02      # 自然回落（约 50 分钟从满回落 60 点）
SAVE_THROTTLE_S = 30.0           # 落盘节流

# 亲密度阈值档位（含 >=）
THRESH_HAPPY = 60.0
THRESH_SAD = 20.0

# 事件分值
EVENT_SCORES: dict[str, float] = {
    "pat": 2.0,
    "head_pat": 3.0,
    "double_tap": 1.5,
    "feed_eat": 5.0,
    "feed_refuse": -1.0,
    "play": 2.0,
    "throw_hard": -3.0,
    "wake_startled": -1.0,
}

# 心情四档
MOOD_HAPPY = "happy"
MOOD_NORMAL = "normal"
MOOD_SAD = "sad"
MOOD_SEEKING = "seeking"

# ---------------------------------------------------------------- 高亲密撒娇台词（覆盖既有链）
INTIMATE_LINES: dict[str, tuple[str, ...]] = {
    "pat": (
        "最喜欢你啦…不许摸别人！",
        "再蹭蹭…就一下下…",
        "你今天身上有阳光的味道",
    ),
    "head_pat": (
        "只有你能摸这里哦…",
        "嘿嘿…好舒服…不要停…",
    ),
    "double_tap": (
        "突然袭击…心跳都加速了！",
        "想抱抱就直说嘛…",
    ),
}

# 待机候选（按心情）
IDLE_CANDIDATES: dict[str, tuple[str, ...]] = {
    MOOD_HAPPY: ("轻快摇摆舞", "待机呼吸休闲"),
    MOOD_NORMAL: ("待机呼吸休闲",),
    MOOD_SAD: ("工作状态-垂头叹气冒汗", "待机呼吸休闲"),
    MOOD_SEEKING: ("工作状态-原地踱步张望", "待机呼吸休闲"),
}

_DEFAULT_RNG = random.Random()


def mood_for(affinity: float) -> str:
    """按亲密度返回当前心情档位。"""
    if affinity >= THRESH_HAPPY:
        return MOOD_HAPPY
    if affinity < THRESH_SAD:
        return MOOD_SAD
    return MOOD_NORMAL


def pick_line(lines: Iterable[str], *, rng: Any = None) -> str:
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


class MoodMachine:
    """心情与亲密度养成状态机。

    用法：
      1. 接线层各链触发后调用 ``note_event("pat")``；
      2. ``tick(dt)`` 推进自然回落；
      3. ``mood_lines_for(chain, fallback)`` 获取当前心情下的台词池；
      4. ``idle_clip(known)`` 获取当前心情下的待机候选；
      5. 接线层定期调用 ``save(path)`` 落盘。
    """

    def __init__(self, *, affinity: float = 0.0, clock=None, rng: Any = None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self.affinity = max(0.0, min(AFFINITY_MAX, float(affinity)))
        self._seeking_count = 0  # 连续被忽略次数 → seeking 判定
        self._last_save_at: float = 0.0

    @property
    def mood(self) -> str:
        return mood_for(self.affinity)

    def note_event(self, kind: str) -> None:
        """记录一次互动事件对亲密度的影响。"""
        delta = EVENT_SCORES.get(kind, 0.0)
        self.affinity = max(0.0, min(AFFINITY_MAX, self.affinity + delta))
        if delta > 0:
            self._seeking_count = 0

    def tick(self, dt: float) -> None:
        """推进自然回落。"""
        self.affinity = max(0.0, self.affinity - AFFINITY_DECAY_PER_S * max(0.0, float(dt)))

    def mood_lines_for(self, chain: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
        """当前心情下的台词池：高亲密时返回撒娇覆盖，否则返回原始。"""
        if self.affinity >= THRESH_HAPPY and chain in INTIMATE_LINES:
            return INTIMATE_LINES[chain]
        return fallback

    def idle_clip(self, known_names: Any) -> str | None:
        """按心情返回一个素材库里有的待机 clip 名。"""
        candidates = IDLE_CANDIDATES.get(self.mood, IDLE_CANDIDATES[MOOD_NORMAL])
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

    # ---------------------------------------------------------------- 持久化
    def to_dict(self) -> dict:
        return {
            "version": 1,
            "affinity": self.affinity,
            "seeking_count": self._seeking_count,
        }

    @classmethod
    def from_dict(cls, data: dict, *, clock=None, rng: Any = None) -> MoodMachine:
        m = cls(affinity=float(data.get("affinity", 0.0)), clock=clock, rng=rng)
        m._seeking_count = int(data.get("seeking_count", 0))
        return m

    def save(self, path: Path | str) -> bool:
        """原子写状态文件；返回是否成功（节流内返回 True 但不写）。"""
        now = self._clock()
        if now - self._last_save_at < SAVE_THROTTLE_S:
            return True
        self._last_save_at = now
        try:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
            return True
        except OSError:
            return False

    @classmethod
    def load(cls, path: Path | str, *, clock=None, rng: Any = None) -> MoodMachine:
        """从状态文件加载；文件不存在/损坏返回默认 0 亲和度的实例。"""
        try:
            p = Path(path)
            if not p.exists():
                return cls(clock=clock, rng=rng)
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1:
                return cls(clock=clock, rng=rng)
            return cls.from_dict(data, clock=clock, rng=rng)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return cls(clock=clock, rng=rng)


__all__ = [
    "AFFINITY_DECAY_PER_S", "AFFINITY_MAX", "EVENT_SCORES",
    "FLAG_DEFAULTS", "IDLE_CANDIDATES", "INTIMATE_LINES",
    "MOOD_FLAG_KEYS", "MOOD_HAPPY", "MOOD_NORMAL", "MOOD_SAD", "MOOD_SEEKING",
    "SAVE_THROTTLE_S", "THRESH_HAPPY", "THRESH_SAD",
    "MoodMachine", "flag_on", "mood_for", "pick_line",
]
