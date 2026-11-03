# -*- coding: utf-8 -*-
"""可爱互动（抚摸 / 双击连击 / 犯困小憩）的 overlay/sprite 接线。

判据全在 ``pet/cute_touch.py``（纯逻辑，与渲染拓扑无关），legacy 窗口版在
``pet/window_cute_touch.py``——本模块是同一份判据在 sprite 世界的第二份薄接线，
两条拓扑共用一套语义，不会出现「窗口版摸着像摸头、overlay 版摸着像拖走」。

与窗口版的三处刻意差异（都是 sprite 世界没有对应物，已在测试里固化）：

1. **困意节拍挂在 tick 链上**，不新建 QTimer：``host.extras`` 每帧被调一次，
   本世界只把「距上次 tick 的墙钟差」喂给 ``SleepyMachine``。**时间基仍是注入
   时钟**（同 ``sprite_edge_probe`` 口径），dt 形参不参与推进，测试可同步直调。
2. **惊醒在事件当场发生**：窗口版靠 1s 节拍比对活跃锚点，最晚晚 1 秒；sprite
   版按下就是按下，立刻给反应更贴近「被摸醒」。
3. **不打断 = 跳过，不是排队**：窗口版有 ``request_link_anim`` 队列可以把哈欠
   排在联动动画之后；sprite 世界的困意是「此刻」的状态，排在一段别的表演后面
   会变成几十秒后的突然哈欠，所以在忙（唱歌 / 联动在播 / 飞行 / 被拎着）时直接
   不演。状态机照常推进，因此也不会演第二遍。

出演与台词都经注入的 ``play`` / ``say`` 回调落到调用方（壳层）手上：本模块不
import overlay/shell，只读 sprite 的 ``interaction_state`` / ``dragging`` /
``library`` 三面，offscreen 可测。素材缺失时 ``clip_for`` 返回 None，只出台词。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

from . import cute_touch
from .pet_sprite import INTERACTION_NORMAL

log = logging.getLogger(__name__)


class SpriteCuteTouchWorld:
    """一组 sprite 的可爱互动世界：``tick(sprites, dt)`` 推进困意，事件入口记账。"""

    def __init__(self, config: Any, *, clock=None, rng: Any = None,
                 play: Callable[[Any, str], Any] | None = None,
                 say: Callable[[Any, str], Any] | None = None,
                 busy: Callable[[Any], bool] | None = None) -> None:
        self._config = config
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self._play = play if callable(play) else None
        self._say = say if callable(say) else None
        self._busy_fn = busy if callable(busy) else None
        # sprite -> 判据对象。**只给真的在用这条链的 sprite 建条目**：开关关着
        # 时三个表为空，tick 一次 config 取值即早退。
        self._pat: dict = {}
        self._taps: dict = {}
        self._sleepy: dict = {}
        self._last_tick_at = self._clock()
        self._hidden = False

    # ---------------------------------------------------------------- 查询
    def is_sleepy(self, sprite: Any) -> bool:
        machine = self._sleepy.get(sprite)
        return bool(machine is not None and machine.is_sleepy)

    def strokes_of(self, sprite: Any) -> int:
        """该 sprite 当前被认出的往复次数（只读，不为查询建条目）。"""
        tracker = self._pat.get(sprite)
        return 0 if tracker is None else tracker.strokes(self._clock())

    def state_size(self) -> int:
        """簿记条目总数（三条链的表加起来）；供测试与诊断确认「关着就不占」。"""
        return len(self._pat) + len(self._taps) + len(self._sleepy)

    # ---------------------------------------------------------------- 配置
    def _flag(self, key: str) -> bool:
        """热读开关：每次判定现读配置，设置页/菜单改完即时生效（同边缘探头口径）。

        缺省口径取自 ``cute_touch.FLAG_DEFAULTS``（配置默认值 = 运行期缺省，一个来源）：
        轻量配置桩没这些键时不能静默判成关。
        """
        fallback = bool(cute_touch.FLAG_DEFAULTS.get(key, False))
        getter = getattr(self._config, "get", None)
        if not callable(getter):
            return fallback
        try:
            return bool(getter(key, fallback))
        except Exception:  # 配置对象异常不拖垮 tick 链
            log.debug("[可爱互动] 读取 %s 失败", key, exc_info=True)
            return fallback

    # ---------------------------------------------------------------- 输入事件
    def on_sprite_pressed(self, sprite: Any) -> None:
        """按下：作废上一把的抚摸往复 + 认一次活跃（犯困时这就是一次惊醒）。"""
        tracker = self._pat.get(sprite)
        if tracker is not None:
            tracker.reset()
        self._note_activity(sprite)

    def on_sprite_motion(self, sprite: Any, x: float) -> None:
        """真拖拽期间的指针采样（全局水平坐标）：只有开了抚摸才记账。"""
        if not self._flag("cute_pat_enabled"):
            return
        tracker = self._pat.get(sprite)
        if tracker is None:
            tracker = self._pat[sprite] = cute_touch.PatStrokeTracker()
        tracker.record(float(x), self._clock())
        self._note_activity(sprite)

    def on_sprite_drag_released(self, sprite: Any) -> None:
        """真拖拽松手：在原地揉过几下就给一次「被撸」回应，否则一切照旧。"""
        tracker = self._pat.get(sprite)
        if tracker is None:
            return
        try:
            if not self._flag("cute_pat_enabled"):
                return
            if not tracker.is_petting(self._clock()):
                return
            if self._busy(sprite):
                return
            self._react(sprite, "pat", cute_touch.PAT_LINES)
        finally:
            tracker.reset()

    def on_sprite_clicked(self, sprite: Any, now: float | None = None) -> bool:
        """点击路由：返回 True = 这一下是双击的第二下，已由可爱互动消费。

        第一下一律返回 False——普通点击反馈（Q 弹 + 点击动画 + 台词 + 音效）一字
        不改，用户原本能看到的交互不会因为新开关而变少。

        「点击触发黄金回旋」是用户**显式开启**的功能，连续点击在它那里是累计圈数：
        双击惊喜必须让位，否则开了回旋的人连点两下会被抢走第二下、少转一圈。
        """
        if not self._flag("cute_double_tap_enabled") or self._flag("golden_spin_on_click"):
            gate = self._taps.get(sprite)
            if gate is not None:
                gate.reset()
            return False
        if self._busy(sprite):
            return False
        gate = self._taps.get(sprite)
        if gate is None:
            gate = self._taps[sprite] = cute_touch.DoubleTapGate()
        if not gate.tap(self._clock() if now is None else float(now)):
            return False
        self._react(sprite, "double_tap", cute_touch.DOUBLE_TAP_LINES, squash=True)
        return True

    def _note_activity(self, sprite: Any) -> None:
        """活跃锚点：犯困中被碰一下就当场惊醒（醒着则只把困意清零）。"""
        machine = self._sleepy.get(sprite)
        if machine is None or not self._flag("cute_sleepy_enabled"):
            return
        if machine.note_activity() != "wake" or self._busy(sprite):
            return
        self._react(sprite, "wake", cute_touch.WAKE_LINES)

    # ---------------------------------------------------------------- tick
    def tick(self, sprites, dt: float) -> None:
        """推进一帧困意（dt 不参与：时间基是注入时钟，同探头世界口径）。"""
        del dt
        now = self._clock()
        if self._hidden:
            return
        if not self._flag("cute_pat_enabled") and self._pat:
            self._pat.clear()
        if not self._flag("cute_double_tap_enabled") and self._taps:
            self._taps.clear()
        if not self._flag("cute_sleepy_enabled"):
            if self._sleepy:
                self._sleepy.clear()
            self._last_tick_at = now  # 关着的这段不欠困意，打开也不立刻补演
            return
        elapsed = max(0.0, now - self._last_tick_at)
        self._last_tick_at = now
        if elapsed <= 0.0:
            return
        for sprite in list(sprites):
            machine = self._sleepy.get(sprite)
            if machine is None:
                # 基线是**世界级**的 _last_tick_at（每帧无条件更新），所以刚上窗的
                # 这只最多只吃到"一帧"的流逝，不会把进程历史算成"闲在这里"。
                machine = self._sleepy[sprite] = cute_touch.SleepyMachine(enabled=True)
            if self._busy(sprite):
                continue
            event = machine.tick(elapsed)
            if event is None:
                continue
            # 困意默认是无声的表演（打哈欠冒泡反而会吵到用户）；但这个角色没有哈欠
            # 素材时，整条链的第一步就看不见了——按本模块的缺素材降级口径补一句台词。
            self._react(sprite, event,
                        cute_touch.YAWN_LINES if event == "yawn" else (),
                        quiet_if_played=True)

    # ---------------------------------------------------------------- 生命周期
    def pause(self) -> None:
        """整窗隐藏：不演看不见的情绪，隐藏时长也不计入围困意。"""
        self._hidden = True

    def resume(self) -> None:
        """显示：重新起算基线（隐藏期流逝一笔抹掉，同探头世界的冻结语义）。"""
        self._hidden = False
        self._last_tick_at = self._clock()

    def forget(self, sprite: Any) -> None:
        """sprite 移除：三条链的簿记一并摘掉（退出任意一只宠都要注销）。"""
        self._pat.pop(sprite, None)
        self._taps.pop(sprite, None)
        self._sleepy.pop(sprite, None)

    def clear_all(self) -> None:
        """角色切换/功能整体关闭的收口：全部簿记作废（幂等）。"""
        self._pat.clear()
        self._taps.clear()
        self._sleepy.clear()

    # ---------------------------------------------------------------- 呈现
    def _busy(self, sprite: Any) -> bool:
        """这只或这台机器正在忙：唱歌、联动动画在飞、抛掷飞行中、被拎着。

        可爱互动是**加在既有反馈之上的增量**，任何情况下都不该抢走正在演的戏。
        """
        if getattr(sprite, "dragging", False):
            return True
        if getattr(sprite, "interaction_state", INTERACTION_NORMAL) != INTERACTION_NORMAL:
            return True
        if self._busy_fn is None:
            return False
        try:
            return bool(self._busy_fn(sprite))
        except Exception:
            log.debug("[可爱互动] 忙判定回调失败", exc_info=True)
            return False

    def _known_names(self, sprite: Any):
        fn = getattr(getattr(sprite, "library", None), "names", None)
        if not callable(fn):
            return None
        try:
            return set(fn())
        except Exception:
            return None

    def _react(self, sprite: Any, kind: str, lines, *, squash: bool = False,
               quiet_if_played: bool = False) -> None:
        """出演：一段一次性动画 + 可选一句台词，素材缺失只降级、绝不硬绑。

        ``quiet_if_played``：演成了就闭嘴（困意的无声语义），没演成才退回台词面。
        """
        clip = cute_touch.clip_for(kind, self._known_names(sprite))
        played = False
        if clip and self._play is not None:
            try:
                played = bool(self._play(sprite, clip))
            except Exception:
                log.debug("[可爱互动] 播放失败 kind=%s", kind, exc_info=True)
        if squash:
            # 双击消费掉了这一下，普通点击分支的 Q 弹就不会发生——补上，
            # 让"更热烈的回应"至少不比一次普通点击缺少物理反馈。
            do_squash = getattr(sprite, "squash", None)
            if callable(do_squash):
                try:
                    do_squash()
                except Exception:
                    log.debug("[可爱互动] Q 弹失败", exc_info=True)
        text = "" if quiet_if_played and played else cute_touch.pick_line(lines, rng=self._rng)
        if text and self._say is not None:
            try:
                self._say(sprite, text)
            except Exception:
                log.debug("[可爱互动] 台词失败 kind=%s", kind, exc_info=True)


def create_cute_touch_world(config: Any, *, clock=None, rng=None, play=None, say=None,
                            busy=None) -> SpriteCuteTouchWorld:
    """工厂函数（壳层接线入口，与探头/彩蛋世界同构）。

    ``config``：进程级 Config（热读 ``cute_pat_enabled`` /
    ``cute_double_tap_enabled`` / ``cute_sleepy_enabled`` / ``golden_spin_on_click``）；
    ``play``/``say``/``busy``：壳注入的三面（播放、台词落点、忙判定），None 时对应
    效果静默降级。
    """
    return SpriteCuteTouchWorld(config, clock=clock, rng=rng, play=play, say=say, busy=busy)


__all__ = ["SpriteCuteTouchWorld", "create_cute_touch_world"]
