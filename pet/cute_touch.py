# -*- coding: utf-8 -*-
"""可爱互动（抚摸 / 双击连击 / 犯困小憩）的判定层：与渲染拓扑无关的纯逻辑。

**为什么单独一个模块**：这三条链的判据都只是「采样进、事件出」——指针往复怎么
数、连击间隔算不算双击、闲了多久该打哈欠，跟宠物是 QMovie 窗口还是 overlay 里的
sprite 毫无关系。两种拓扑各有一份薄接线（``window_cute_touch`` /
``sprite_cute_touch``），判据只有一份，不会出现「窗口版摸着像摸头、overlay 版摸着
像拖走」的漂移。

三条链的语义（都是**加在既有交互之上**，不替换任何既有反馈）：

- **抚摸**：按住拖拽时指针在原地来回揉（往复次数达标、整体漂移很小）→ 松手后
  不再只是回待机，而是播一段「被撸」回应并冒一句撒娇台词。普通拖拽（一路搬走）
  与手抖都不算；
- **双击连击**：两次点击间隔足够短 → 第二下不再重播随机点击动画，而是给一个更
  热烈的专属回应。第一下的普通点击反馈原样保留；
- **犯困小憩**：长时间没有任何互动 → 先打个哈欠，再小憩一次；期间被碰一下就
  「惊醒」并给一句台词。刚醒有一段冷却，不会立刻又犯困。

时间一律由调用方给（注入时钟或显式 ``now``/``dt``），本模块绝不读墙钟、不起
定时器——这样 offscreen 测试能同步直调，不用 sleep 赌时序。
"""
from __future__ import annotations

import random
import time
from collections import deque
from typing import Any, Iterable

# ---------------------------------------------------------------- 抚摸判据
# 一次「来回」算两次方向翻转（向右→向左→向右 = 2 次），2 次即摸了一下下。
PAT_MIN_STROKES = 2
# 单程最小行程：小于它的手抖不配算一次抚摸。
PAT_STROKE_MIN_PX = 10.0
# 抚摸是在原地揉：参与判定的那串折点整体跨度超过它，说明用户是把宠物搬走了。
PAT_MAX_SPAN_PX = 140.0
# 节奏：相邻折点隔太久是「慢慢拖着看」，不是揉。
PAT_MAX_SEGMENT_S = 1.2
# 新鲜度：只认松手前这个窗口里的往复（摸完停顿一会儿再松手就不算在摸）。
PAT_WINDOW_S = 2.5

# ---------------------------------------------------------------- 双击判据
# 系统双击间隔通常在 0.25~0.5s；取 0.45 兼容 macOS 默认值。
DOUBLE_TAP_WINDOW_S = 0.45

# ---------------------------------------------------------------- 犯困判据
SLEEPY_YAWN_AFTER_S = 75.0
SLEEPY_NAP_AFTER_S = 120.0
# 惊醒后的冷却：刚被吓醒接着打哈欠像在演睡神，先清醒一阵。
SLEEPY_WAKE_COOLDOWN_S = 12.0

AWAKE = "awake"
YAWNED = "yawned"
NAPPING = "napping"

# ---------------------------------------------------------------- 开关默认值
#: 三个开关的配置默认值**唯一来源**：``Config._initial_data`` / ``normalize`` /
#: 运行期热读缺省 / 菜单勾选初值必须同一个口径，否则会出现「配置说开、控制器按关
#: 判」的漂移（轻量配置桩没有这些键时尤其容易踩）。
FLAG_DEFAULTS: dict[str, bool] = {
    "cute_pat_enabled": True,
    "cute_double_tap_enabled": True,
    "cute_sleepy_enabled": True,
}

CUTE_FLAG_KEYS = tuple(FLAG_DEFAULTS)


def flag_on(config: Any, key: str) -> bool:
    """热读一个可爱互动开关：每次判定现读配置，热改即时生效。

    读不到配置对象、或取值抛异常 → 回落**本模块声明的配置默认值**，而不是静默变关：
    默认值只有一个口径，异常路径也不能把它改成第二个。
    """
    fallback = bool(FLAG_DEFAULTS.get(key, False))
    getter = getattr(config, "get", None)
    if not callable(getter):
        return fallback
    try:
        return bool(getter(key, fallback))
    except Exception:
        return fallback

# 每条链的素材候选（按优先级）：角色包不一定都有，取**第一个素材库里存在的**；
# 一个都没有就只出台词不出动画（见 clip_for）。名字是素材库的显示名
# （= ``videos/**/*.webm`` 去掉后缀），不是 catalog 池常量。
CLIP_CANDIDATES: dict[str, tuple[str, ...]] = {
    "pat": ("撸猫", "点击回应-挠痒咯咯笑", "原地敲击桌面互动"),
    "double_tap": ("点击回应-元气挥手", "原地跳跃抓碎头顶物品", "可爱宅舞"),
    "yawn": ("哈欠连天", "超大伸懒腰"),
    "nap": ("原地小憩沉眠",),
    "wake": ("打瞌睡被惊醒", "被吓一跳（炸毛）"),
}

PAT_LINES = (
    "喵呜～再摸一下下就好",
    "头发要被揉乱啦…但是很舒服",
    "呼噜呼噜…（眯起眼睛）",
    "再摸就要收钱啦，一次一根小鱼干",
    "被摸到的工作动力会翻倍哦",
)

DOUBLE_TAP_LINES = (    "哇！被突袭了！",
    "连点两下…是想抱抱我吗？",
    "在的在的，这么急找我呀？",
    "嘿嘿，戳到痒处了",
)

WAKE_LINES = (
    "呀！我睡着了吗？",
    "刚刚明明在工作！真的！",
    "呜…梦到吃小鱼干了",
    "被你发现了…我就眯了一小会儿",
)

#: 打哈欠的**兜底**台词：困意本是无声表演（冒泡反而吵到用户），所以只有在这个角色
#: 没有哈欠素材、演出无从发生时才用一句台词顶上——与本模块「缺素材只出台词」的降级
#: 口径一致，否则第一步在多数角色包上是**完全看不见**的。
YAWN_LINES = (
    "呼啊……有点困了",
    "眼睛有点打架…就一小会儿",
    "我先眯一下下，有事叫我",
)

_DEFAULT_RNG = random.Random()


def _rng_choice(rng: Any, values: list) -> Any:
    """rng 可以是模块、Random 实例或任何带 ``choice`` 的对象；坏了我兜住。"""
    chooser = getattr(rng, "choice", None)
    if not callable(chooser):
        return values[0]
    try:
        return chooser(values)
    except Exception:
        return values[0]


def pick_line(lines: Iterable[str], *, rng: Any = None) -> str:
    """随机一条台词；空池返回空串（调用方据此不出气泡）。"""
    values = [str(line) for line in (lines or ()) if str(line)]
    if not values:
        return ""
    return str(_rng_choice(rng if rng is not None else _DEFAULT_RNG, values))


def clip_for(kind: str, known_names: Any) -> str | None:
    """按候选优先级挑一个**素材库里真的有的**动画名。

    ``known_names`` = ``MovieLibrary.names()`` 的结果（set/list 均可）；None 表示
    这个库没暴露 ``names()``（轻量测试桩），此时按首选名放行，交给播放侧的
    「名字不在库里就失败」守卫兜底。一个候选都不在库里时返回 None：调用方只出
    台词、绝不绑一个不存在的 clip。
    """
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


class PatStrokeTracker:
    """把按住期间的水平指针采样折算成「来回揉了几下」。

    只吃 x：抚摸是左右揉，纵向（抬起/放下窗口）不该参与判定。折点在
    ``is_petting`` 时按新鲜度窗口、单程行程、整体跨度与节奏四道闸重新算，
    所以「先揉了两下再把宠物搬走」不会被误判成抚摸。
    """

    def __init__(self, *, clock=None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self.reset()

    def reset(self) -> None:
        """按下/松开一次会话后作废：上一把的往复不算这一把。"""
        self._turns: deque = deque()
        self._seeded = False
        self._anchor = 0.0
        self._extreme = 0.0
        self._extreme_t = 0.0
        self._last_x = 0.0
        self._dir = 0

    def record(self, x: float, t: float | None = None) -> None:
        """喂一个采样点（x = 指针水平坐标，t = 时刻）。"""
        x = float(x)
        now = float(self._clock() if t is None else t)
        self._last_x = x
        if not self._seeded:
            self._seeded = True
            self._anchor = self._extreme = x
            self._extreme_t = now
            return
        if self._dir == 0:
            if abs(x - self._anchor) < PAT_STROKE_MIN_PX:
                return  # 起手还没走出一程，方向无从谈起
            self._dir = 1 if x > self._anchor else -1
            self._extreme = x
            self._extreme_t = now
            return
        if (x - self._extreme) * self._dir > 0.0:
            self._extreme = x  # 仍在同向推进：刷新这一程的最远端
            self._extreme_t = now
            return
        if (self._extreme - x) * self._dir < PAT_STROKE_MIN_PX:
            return  # 回摆幅度不够：手抖，不算折点
        if abs(self._extreme - self._anchor) >= PAT_STROKE_MIN_PX:
            self._turns.append((self._extreme_t, self._extreme))
        # 无论这一程够不够长，方向就此反过来：短程只是被丢弃，不累积成假折点。
        self._dir = -self._dir
        self._anchor = self._extreme
        self._extreme = x
        self._extreme_t = now

    def strokes(self, now: float | None = None) -> int:
        """当前有效往复次数（方向翻转次数）：只数最近一段连续的小幅揉动。

        四道闸：新鲜度窗口（摸完停顿再松手不算在摸）、折点间距（慢吞吞地拖不算
        揉）、折点跨度（把宠物整体搬走不算揉）、**松手点必须还留在揉动的位置**
        （揉了两下再拖到屏幕那头，是拖拽不是抚摸）。
        """
        now = float(self._clock() if now is None else now)
        turns = [(t, x) for t, x in self._turns if now - t <= PAT_WINDOW_S]
        if not turns:
            return 0
        chain = [turns[-1]]
        if abs(self._last_x - chain[-1][1]) > PAT_MAX_SPAN_PX:
            return 0
        for t, x in reversed(turns[:-1]):
            prev_t, _prev_x = chain[-1]
            if prev_t - t > PAT_MAX_SEGMENT_S:
                break
            xs = [point[1] for point in chain] + [x]
            if max(xs) - min(xs) > PAT_MAX_SPAN_PX:
                break
            chain.append((t, x))
        return len(chain)

    def is_petting(self, now: float | None = None) -> bool:
        return self.strokes(now) >= PAT_MIN_STROKES


class DoubleTapGate:
    """两次点击间隔足够短 → 第二下算双击。

    成功即清空锚点：连点三下只出一次双击反应（否则第二、三下会连播两遍），
    第三下重新起起手算新一轮。
    """

    def __init__(self, *, window_s: float = DOUBLE_TAP_WINDOW_S, clock=None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self._window_s = float(window_s)
        self._last: float | None = None

    def reset(self) -> None:
        self._last = None

    def tap(self, now: float | None = None) -> bool:
        """登记一次点击；返回 True = 这次是双击的第二下。"""
        now = float(self._clock() if now is None else now)
        prev = self._last
        self._last = now
        if prev is not None and now - prev <= self._window_s:
            self._last = None
            return True
        return False


class SleepyMachine:
    """闲着不干的困意推进器：哈欠 → 小憩，碰一下就惊醒。

    ``tick(dt)`` 由接线层的周期驱动（窗口版一个 1s 定时器、overlay 版挂 extras
    每帧），返回该时刻要播的一次性动作事件；``note_activity()`` 返回 ``"wake"``
    表示这次互动该配一个惊醒反应。
    """

    def __init__(self, *, enabled: bool = False,
                 yawn_after_s: float = SLEEPY_YAWN_AFTER_S,
                 nap_after_s: float = SLEEPY_NAP_AFTER_S,
                 wake_cooldown_s: float = SLEEPY_WAKE_COOLDOWN_S,
                 clock=None) -> None:
        self._clock = clock if callable(clock) else time.monotonic
        self.yawn_after_s = max(1.0, float(yawn_after_s))
        # 小憩必须晚于哈欠：脏配置（nap<=yawn）钳到哈欠之后，避免同帧连出两段。
        self.nap_after_s = max(self.yawn_after_s + 1.0, float(nap_after_s))
        self.wake_cooldown_s = max(0.0, float(wake_cooldown_s))
        self.enabled = bool(enabled)
        self.state = AWAKE
        self._idle = 0.0
        self._cooldown = 0.0

    @property
    def is_sleepy(self) -> bool:
        return self.state in (YAWNED, NAPPING)

    def set_enabled(self, on: bool) -> None:
        """开关热改：关掉就彻底清醒（状态与计时一并作废）。"""
        self.enabled = bool(on)
        self.reset()

    def reset(self) -> None:
        self.state = AWAKE
        self._idle = 0.0
        self._cooldown = 0.0

    def note_activity(self) -> str | None:
        """用户/联动活跃：正在犯困 → 该给一次惊醒反应（并进入清醒冷却）。

        醒着时只是把困意清零；冷却期内被碰也不算惊醒（否则「醒→碰→再醒」会连成
        抽搐）。惊醒事件本身把冷却装上，下一轮哈欠要从冷却走完再开始累计。
        """
        was_sleepy = self.is_sleepy
        in_cooldown = self._cooldown > 0.0
        self.state = AWAKE
        self._idle = 0.0
        if not self.enabled or not was_sleepy or in_cooldown:
            return None
        self._cooldown = self.wake_cooldown_s
        return "wake"

    def tick(self, dt: float) -> str | None:
        """推进困意；返回 ``"yawn"`` / ``"nap"`` / None。

        一格可以跨过多个阈值（1s 表与测试的大步长都是这个形态），所以**先判睡**：
        同一格内既越过哈欠又越过小憩时直接进小憩，不会把两段动画挤在同一次返回里。
        """
        if not self.enabled:
            return None
        dt = max(0.0, float(dt))
        if self._cooldown > 0.0:
            self._cooldown = max(0.0, self._cooldown - dt)
            self._idle = 0.0
            return None
        self._idle += dt
        if self.state != NAPPING:
            if self._idle >= self.nap_after_s:
                self.state = NAPPING
                return "nap"
            if self.state == AWAKE and self._idle >= self.yawn_after_s:
                self.state = YAWNED
                return "yawn"
        return None


__all__ = [
    "AWAKE", "DOUBLE_TAP_LINES", "DOUBLE_TAP_WINDOW_S", "NAPPING",
    "PAT_LINES", "PAT_MAX_SEGMENT_S", "PAT_MAX_SPAN_PX", "PAT_MIN_STROKES",
    "PAT_STROKE_MIN_PX", "PAT_WINDOW_S", "SLEEPY_NAP_AFTER_S",
    "SLEEPY_WAKE_COOLDOWN_S", "SLEEPY_YAWN_AFTER_S", "WAKE_LINES", "YAWNED",
    "YAWN_LINES",
    "CLIP_CANDIDATES", "CUTE_FLAG_KEYS", "FLAG_DEFAULTS", "DoubleTapGate",
    "PatStrokeTracker", "SleepyMachine", "clip_for", "flag_on", "pick_line",
]
