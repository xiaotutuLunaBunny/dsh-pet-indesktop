# -*- coding: utf-8 -*-
"""喂食与饥饿判据层：投喂链、饱食度衰减与主动讨食。

纯逻辑、与渲染拓扑无关。时间由调用方给（注入时钟或显式 dt），
本模块不读墙钟、不起定时器。
"""
from __future__ import annotations

import random
import time
from typing import Any, Iterable

# ---------------------------------------------------------------- 开关默认值
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_feed_enabled": True,
}

FEED_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback


# ---------------------------------------------------------------- 食物定义
FISH = "小鱼干"
SNACK = "零食"
FRUIT = "水果"
MEAL = "正餐"

FOODS = (FISH, SNACK, FRUIT, MEAL)

# 偏好映射：食物 → 该类角色的喜好度加成（正=爱吃，负=挑食）
# 目前统一，后续可按角色扩展
FOOD_PREFERENCE: dict[str, int] = {
    FISH: 30,
    SNACK: 20,
    FRUIT: 5,
    MEAL: 15,
}

# ---------------------------------------------------------------- 饥饿阈值
FULL_SATIETY = 85.0       # 饱食度高于此值 → 拒绝
HUNGRY_HINT_S = 60.0      # 距上次进食超过此值 → 冒"想吃"提示
BEGGING_S = 240.0          # 距上次进食超过此值 → 主动讨一次
DECAY_PER_S = 0.15         # 饱食度每秒衰减值（100 → 约 11 分钟耗尽）

# ---------------------------------------------------------------- 素材候选
CLIP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "eat_normal": ("吃早餐", "吃西瓜", "大口吃零食"),
    "eat_favorite": ("偷吃零食被抓住", "大口吃零食"),
    "refuse_full": ("点击回应-傲娇生气",),
}

# ---------------------------------------------------------------- 台词池
EAT_NORMAL_LINES: tuple[str, ...] = (
    "啊呜…好好次！",
    "谢谢投喂！今天也是元气满满的一天",
    "嚼嚼嚼…（开心摇尾巴）",
    "嗷呜！还有吗还有吗？",
)

EAT_FAVORITE_LINES: tuple[str, ...] = (
    "是零食！！我最爱的！！",
    "嘿嘿…被我发现了好吃的",
    "这个味道…是幸福的味道",
    "我要把这个藏起来慢慢吃！",
)

REFUSE_LINES: tuple[str, ...] = (
    "不…吃不下了啦…肚子要圆了",
    "我已经很饱了…你确定不是在喂猪？",
    "呜呜…真的吃不下了…",
)

HUNGRY_HINT_LINES: tuple[str, ...] = (
    "肚子有点饿了…（盯着你手里的食物）",
    "今天的便当准备好了吗？",
    "有好吃的吗？没有的话…我等会儿再问",
)

BEGGING_LINES: tuple[str, ...] = (
    "我真的好饿好饿好饿…给一点点嘛",
    "你已经三小时没理我的胃了！",
    "小鱼干…你在哪里…我闻不到…",
)

_DEFAULT_RNG = random.Random()


def clip_for(kind: str, known_names: Any) -> str | None:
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


class HungerMachine:
    """饱食度状态机：tick 推进衰减、判定是否该提示/讨食。"""

    def __init__(self, *, initial_satiety: float = 50.0, clock=None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self.satiety = float(initial_satiety)
        self._last_fed_at: float = self._clock()
        self._hint_shown = False
        self._beg_shown = False

    def reset(self) -> None:
        self.satiety = 50.0
        self._last_fed_at = self._clock()
        self._hint_shown = False
        self._beg_shown = False

    def feed(self, amount: float = 25.0) -> None:
        """投喂：增加饱食度，重置提示/讨食旗标。"""
        self.satiety = min(100.0, self.satiety + max(0.0, float(amount)))
        self._last_fed_at = self._clock()
        self._hint_shown = False
        self._beg_shown = False

    def tick(self, dt: float) -> str | None:
        """推进衰减；返回 ``"hint"`` / ``"beg"`` / None。"""
        self.satiety = max(0.0, self.satiety - DECAY_PER_S * max(0.0, float(dt)))
        idle = self._clock() - self._last_fed_at
        if not self._beg_shown and idle >= BEGGING_S:
            self._beg_shown = True
            return "beg"
        if not self._hint_shown and idle >= HUNGRY_HINT_S:
            self._hint_shown = True
            return "hint"
        return None


def offer(food: str, hunger: HungerMachine, *, rng: Any = None) -> tuple[str, str]:
    """投喂判定：返回 ``(event_kind, line)`` 或 ``(None, "")``。

    event_kind:
      - "eat_normal"：正常进食
      - "eat_favorite"：吃了最爱的
      - "refuse_full"：饱腹拒绝
    """
    if hunger.satiety >= FULL_SATIETY:
        line = pick_line(REFUSE_LINES, rng=rng)
        return "refuse_full", line
    hunger.feed()
    pref = FOOD_PREFERENCE.get(food, 0)
    if pref >= 20:
        line = pick_line(EAT_FAVORITE_LINES, rng=rng)
        return "eat_favorite", line
    line = pick_line(EAT_NORMAL_LINES, rng=rng)
    return "eat_normal", line


def hungry_hint_line(*, rng: Any = None) -> str:
    return pick_line(HUNGRY_HINT_LINES, rng=rng)


def begging_line(*, rng: Any = None) -> str:
    return pick_line(BEGGING_LINES, rng=rng)


__all__ = [
    "BEGGING_LINES", "BEGGING_S", "CLIP_CANDIDATES", "DECAY_PER_S",
    "EAT_FAVORITE_LINES", "EAT_NORMAL_LINES", "FEED_FLAG_KEYS",
    "FLAG_DEFAULTS", "FOODS", "FOOD_PREFERENCE", "FRUIT", "FULL_SATIETY",
    "FISH", "HUNGRY_HINT_LINES", "HUNGRY_HINT_S", "MEAL", "REFUSE_LINES",
    "SNACK", "HungerMachine", "begging_line", "clip_for", "flag_on",
    "hungry_hint_line", "offer", "pick_line",
]
