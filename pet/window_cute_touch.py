# -*- coding: utf-8 -*-
"""可爱互动（抚摸 / 双击连击 / 犯困小憩）的窗口侧接线。

判据全在 ``pet/cute_touch.py``（纯逻辑、可同步直调），本模块只做三件事：
把 PetWindow 的鼠标采样点/松手/点击喂给判据层、按配置决定要不要出声出演、
用一个 1s 单发节拍推进困意。**不新增常驻高频定时器**：犯困开关关掉时表根本不
启动（``sync_enabled`` 收口），抚摸与双击都是事件驱动的零成本记账。

接线面由 ``WindowFeatureGateMixin`` 的既有 ``_effects_*`` 钩子转发（边缘探头/黄金
回旋同一手法），窗口文件只多两处采样调用；三种拓扑语义在
``pet/sprite_cute_touch.py`` 有对应的 overlay 实现，两边共用同一份判据。
"""
from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtCore import QTimer

from . import cute_touch

log = logging.getLogger(__name__)

# 困意推进的节拍：1s 足够（阈值本身是几十秒量级），不追求帧级精度。
SLEEPY_TICK_MS = 1000


class CuteTouchController:
    """PetWindow 的可爱互动控制器（不是 QObject，定时器由窗口持有）。"""

    def __init__(self, win: Any, *, clock=None, rng: Any = None) -> None:
        self.win = win
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self._pat = cute_touch.PatStrokeTracker()
        self._taps = cute_touch.DoubleTapGate()
        self._sleepy = cute_touch.SleepyMachine(enabled=False)
        self._last_tick = 0.0
        self._seen_activity: Any = None
        self._timer = QTimer(win)
        self._timer.setInterval(SLEEPY_TICK_MS)
        self._timer.timeout.connect(self._on_tick)

    # ---------------------------------------------------------------- 配置
    @property
    def sleepy_enabled(self) -> bool:
        """犯困小憩当前是否启用（设置页/菜单与测试的只读观察面）。"""
        return bool(self._sleepy.enabled)

    def _flag(self, key: str) -> bool:
        """热读开关：每次判定现读配置，设置页/菜单改完即时生效（同边缘探头口径）。

        缺省口径取自 ``cute_touch.FLAG_DEFAULTS``（配置默认值 = 运行期缺省，一个来源）：
        读不到配置不能静默判成关。
        """
        fallback = bool(cute_touch.FLAG_DEFAULTS.get(key, False))
        cfg = getattr(self.win, "cfg", None)
        if cfg is None:
            return fallback
        try:
            return bool(cfg.get(key, fallback))
        except Exception:
            return fallback

    def sync_enabled(self) -> None:
        """按配置收口：犯困关了就不留定时器（抚摸/双击是事件驱动，无需装配）。"""
        self._sleepy.set_enabled(self._flag("cute_sleepy_enabled"))
        self._pat.reset()
        self._taps.reset()
        self._sync_timer()

    def _sync_timer(self) -> None:
        if self._sleepy.enabled and self.win.isVisible():
            self._last_tick = self._clock()
            self._seen_activity = getattr(self.win, "_last_activity_ts", None)
            self._timer.start()
        else:
            self._timer.stop()

    def on_hidden(self) -> None:
        """隐藏期间不推进困意（看不见的情绪表演是纯耗电）。"""
        self._timer.stop()

    def on_shown(self) -> None:
        self._sync_timer()

    # ---------------------------------------------------------------- 输入
    def on_press(self) -> None:
        """按下开新一轮会话：上一把的往复不许累积成这一把的抚摸。"""
        self._pat.reset()

    def on_motion(self, x: float) -> None:
        """拖拽期间的指针采样（水平坐标）：只有开了抚摸才记账。"""
        if self._flag("cute_pat_enabled"):
            self._pat.record(float(x), self._clock())

    def on_release(self, was_dragging: bool) -> None:
        """松手：在原地揉过几下就给一次「被撸」回应，否则一切照旧。"""
        try:
            if not was_dragging or not self._flag("cute_pat_enabled"):
                return
            if not self._pat.is_petting(self._clock()):
                return
            if self._busy():
                return
            self._react("pat", cute_touch.PAT_LINES)
        finally:
            self._pat.reset()

    def on_click(self) -> bool:
        """点击路由：返回 True = 这一下是双击的第二下，已由可爱互动消费。

        第一下一律返回 False——普通点击反馈（Q 弹 + 点击动画 + 台词）一字不改，
        用户原本能看到的交互不会因为新开关而变少。

        「点击触发黄金回旋」是用户**显式开启**的功能，连续点击在它那里是累计圈数：
        双击惊喜必须让位，否则开了回旋的人连点两下会被抢走第二下、少转一圈。
        """
        if not self._flag("cute_double_tap_enabled"):
            self._taps.reset()
            return False
        if self._flag("golden_spin_on_click"):
            self._taps.reset()
            return False
        if self._busy():
            return False
        if not self._taps.tap(self._clock()):
            return False
        self._react("double_tap", cute_touch.DOUBLE_TAP_LINES,
                    interrupt=True, squash=True)
        return True

    # ---------------------------------------------------------------- 困意
    def _on_tick(self) -> None:
        if not self._sleepy.enabled:
            self._timer.stop()
            return
        now = self._clock()
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        activity = getattr(self.win, "_last_activity_ts", None)
        if self._seen_activity is None:
            self._seen_activity = activity
        if activity != self._seen_activity:
            self._seen_activity = activity
            if self._sleepy.note_activity() == "wake" and not self._busy():
                # 惊醒必须**当场**：它排在还在播的小憩动画后面等 4 秒才弹，
                # 那不是被吓醒，是延迟抽搐。
                self._react("wake", cute_touch.WAKE_LINES, interrupt=True)
            return
        event = self._sleepy.tick(dt)
        if event is None:
            return
        if self._busy() or self._held():
            return
        # 台词默认只给「惊醒」：打哈欠与小憩是无声的表演，冒泡反而把人吵醒。
        # 没有哈欠素材的角色上第一步会完全看不见，所以演不成时才用一句台词顶上
        # （quiet_if_played：演成了照旧闭嘴）。
        # 演出方式：Agent 正在用这只宠（联动动画在播）就排队不打断；否则当场切——
        # 困意是"此刻"的状态，排在一段随机动作后面会变成几十秒后的突然哈欠。
        self._react(event,
                    {"wake": cute_touch.WAKE_LINES,
                     "yawn": cute_touch.YAWN_LINES}.get(event, ()),
                    interrupt=self._link_anim_idle(),
                    quiet_if_played=True)
        # 自己触发的 request_link_anim 会刷新活跃锚点——把它认成"用户碰了我"就会
        # 在刚躺下的那一刻立刻惊醒，所以这里把锚点重新对齐。
        self._seen_activity = getattr(self.win, "_last_activity_ts", None)

    # ---------------------------------------------------------------- 呈现
    def _busy(self) -> bool:
        """正在唱歌 / 抛掷飞行 / 甩出待机切换中：不打断既有表演的既定语义。"""
        if bool(getattr(self.win, "_music_sing_active", False)):
            return True
        if getattr(self.win, "_physics_mode", None) == "throw":
            return True
        return False

    def _link_anim_idle(self) -> bool:
        """没有联动动画在播/在排队（此时可爱互动可以当场切动画，不必排队）。"""
        return (getattr(self.win, "_link_anim_current", None) is None
                and getattr(self.win, "_pending_link_anim", None) is None)

    def _held(self) -> bool:
        """鼠标还按在宠物身上（含正在摸）：这时候自己打哈欠像是被按出来的。"""
        return getattr(self.win, "_press_global", None) is not None

    def _known_names(self):
        fn = getattr(getattr(self.win, "lib", None), "names", None)
        if not callable(fn):
            return None
        try:
            return set(fn())
        except Exception:
            return None

    def _react(self, kind: str, lines, *, interrupt: bool = False,
               squash: bool = False, quiet_if_played: bool = False) -> None:
        """出演：一段一次性动画 + 一句台词，任一素材缺失都只降级、绝不硬绑。

        ``quiet_if_played``：演成了就闭嘴（困意的无声语义），没演成才退回台词面。
        """
        clip = cute_touch.clip_for(kind, self._known_names())
        played = False
        if clip:
            try:
                if interrupt:
                    self.win.switch_clip(clip)
                else:
                    self.win.request_link_anim(clip)
                played = True
            except Exception:
                log.debug("可爱互动动画播放失败 kind=%s", kind, exc_info=True)
        if squash:
            start_squash = getattr(self.win, "_start_squash", None)
            if callable(start_squash):
                start_squash()
        text = ("" if quiet_if_played and played
                else cute_touch.pick_line(lines, rng=self._rng))
        if text:
            show = getattr(self.win, "_show_self_talk_text", None)
            if callable(show):
                show(text)


__all__ = ["CuteTouchController", "SLEEPY_TICK_MS"]
