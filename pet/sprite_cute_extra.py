# -*- coding: utf-8 -*-
"""复杂互动增补的 overlay/sprite 接线：摸头 / 视线跟随 / 抛掷反应 / 喂食 / 心情。

判据全在各 ``pet/cute_*.py`` 纯逻辑模块（与渲染拓扑无关），legacy 窗口版在
``pet/window_cute_extra.py``——本模块是同一批判据在 sprite 世界的第二份薄接线，
两条拓扑共用一套语义。**小跟班「心心」的呈现窗由壳层用
``cute_companion_window.CompanionRunner`` 单独装配**（一张独立跟随透明窗），
本世界只在关键事件上通过注入的 ``notify`` 回调通知它（被摸 / 被甩 / 进食）。

与窗口版的三处刻意差异（都是 sprite 世界没有对应物）：

1. **节拍挂在 tick 链上**，不新建 QTimer：``host.extras`` 每帧被调一次，本世界
   把「距上一帧的墙钟差」喂给各状态机推进（gaze / hunger / mood / flick 观测）。
2. **不打断 = 跳过，不是排队**：sprite 世界没有 ``request_link_anim`` 队列，忙时
   （唱歌 / 联动在播 / 飞行 / 被拎着）直接不演，判据照常推进、不会演第二遍。
3. **抛掷事件双路取数**：碰壁由 ``ThrowPhysicsController.on_bounce`` 结算时即时回调
   （物理积分那一帧就发生）；进入/落地静止则在本世界 tick 里比对
   ``interaction_state`` 的 normal↔thrown 变迁观测（extras 恒在物理之后跑一帧）。

出演与台词都经注入的 ``play`` / ``say`` 回调落到壳层；素材缺失 ``clip_for`` 返回
None 只出台词、绝不硬绑。几何与素材名也全部经注入回调取（offscreen 可测）。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

from . import cute_feed, cute_flick, cute_gaze, cute_head_pat, cute_mood
from .pet_sprite import INTERACTION_NORMAL, INTERACTION_THROWN

log = logging.getLogger(__name__)


class SpriteCuteExtraWorld:
    """一组 sprite 的复杂互动增补世界：``tick(sprites, dt)`` 推进，事件入口记账。"""

    def __init__(self, config: Any, *, clock=None, rng: Any = None,
                 play: Callable[[Any, str], Any] | None = None,
                 say: Callable[[Any, str], Any] | None = None,
                 busy: Callable[[Any], bool] | None = None,
                 known_names: Callable[[Any], Any] | None = None,
                 head_box: Callable[[Any], Any] | None = None,
                 scale_of: Callable[[Any], float] | None = None,
                 cursor_x: Callable[[], float] | None = None,
                 pet_center_x: Callable[[Any], float] | None = None,
                 state_path: Callable[[Any], Any] | None = None,
                 notify: Callable[[str], Any] | None = None) -> None:
        self._config = config
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self._play_fn = play if callable(play) else None
        self._say_fn = say if callable(say) else None
        self._busy_fn = busy if callable(busy) else None
        self._known_fn = known_names if callable(known_names) else None
        self._head_box_fn = head_box if callable(head_box) else None
        self._scale_fn = scale_of if callable(scale_of) else None
        self._cursor_x_fn = cursor_x if callable(cursor_x) else None
        self._center_x_fn = pet_center_x if callable(pet_center_x) else None
        self._state_path_fn = state_path if callable(state_path) else None
        self._notify = notify if callable(notify) else None

        # 每只 sprite 一份子状态：只给真的在用这条链的 sprite 建条目。
        self._flick: dict = {}
        self._hunger: dict = {}
        self._mood: dict = {}
        self._was_thrown: dict = {}
        # 视线跟随：进程级一份（跟随光标对主宠做微调）。
        self._gaze = cute_gaze.GazeFollow(clock=self._clock)
        self._last_tick_at = self._clock()
        self._hidden = False

    # ---------------------------------------------------------------- 配置
    def _flag(self, key: str) -> bool:
        from .cute_extra import EXTRA_FLAG_DEFAULTS
        fallback = bool(EXTRA_FLAG_DEFAULTS.get(key, False))
        getter = getattr(self._config, "get", None)
        if not callable(getter):
            return fallback
        try:
            return bool(getter(key, fallback))
        except Exception:
            log.debug("[增补互动] 读取 %s 失败", key, exc_info=True)
            return fallback

    # ---------------------------------------------------------------- 摸头
    def on_sprite_clicked(self, sprite: Any, local_x: float, local_y: float) -> bool:
        """点击落在头顶：在既有点击反馈之上**追加**一次摸头回应，不消费这一下。

        恒返回 False——普通点击反馈（Q 弹 + 点击动画 + 台词 + 音效）一字不改。
        ``local_x/local_y`` 是点击相对该 sprite 左上角的局部坐标。
        """
        if not self._flag("cute_head_pat_enabled"):
            return False
        if self._busy(sprite):
            return False
        box = self._head_box_of(sprite)
        scale = self._scale_of(sprite)
        if not cute_head_pat.is_head_hit(float(local_x), float(local_y), scale, box):
            return False
        lines = self._mood_lines_for(sprite, "head_pat", cute_head_pat.HEAD_PAT_LINES)
        self._play(sprite, cute_head_pat.clip_for(self._known_of(sprite)))
        self._say(sprite, cute_head_pat.pick_line(lines, rng=self._rng))
        self._mood_note(sprite, "head_pat")
        self._emit("pat")
        return False

    # ---------------------------------------------------------------- 抛掷反应
    def on_physics_bounce(self, sprite: Any, speed: float) -> None:
        """物理碰壁即时回调（来自 ``ThrowPhysicsController.on_bounce``）。"""
        if not self._flag("cute_flick_react_enabled"):
            return
        reaction = self._flick.get(sprite)
        if reaction is None:
            return
        event = reaction.on_bounce(float(speed))
        if event != "bounce_line" or self._performance_busy(sprite):
            return
        self._say(sprite, cute_flick.pick_line(
            reaction.lines_for(event), rng=self._rng))

    def _performance_busy(self, sprite: Any) -> bool:
        """只在**外部演出**（唱歌 / 联动在播）时让位——不含飞行本身。

        抛掷吐槽必然发生在飞行途中（``interaction_state`` 就是 thrown），若沿用
        全量 :meth:`_busy`（把飞行 / 被拎都算忙）则 overlay 的这条链永远放不出来。
        窗口版的 ``on_physics_bounce`` 也无此闸门，两拓扑据此对齐。
        """
        if self._busy_fn is None:
            return False
        try:
            return bool(self._busy_fn(sprite))
        except Exception:
            return False

    def _observe_flick(self, sprite: Any) -> None:
        """在 tick 里比对 thrown 变迁：起飞即重置、落地静止出演。"""
        if not self._flag("cute_flick_react_enabled"):
            self._flick.pop(sprite, None)
            self._was_thrown.pop(sprite, None)
            return
        thrown = getattr(sprite, "interaction_state", INTERACTION_NORMAL) == INTERACTION_THROWN
        was = self._was_thrown.get(sprite, False)
        if thrown and not was:
            self._flick[sprite] = cute_flick.FlickReaction(
                clock=self._clock, rng=self._rng)
            self._emit("throw")
        elif was and not thrown:
            reaction = self._flick.pop(sprite, None)
            if reaction is not None:
                self._react_rest(sprite, reaction)
        self._was_thrown[sprite] = thrown

    def _react_rest(self, sprite: Any, reaction: Any) -> None:
        event = reaction.on_rest()
        if event is not None and not self._busy(sprite):
            self._play(sprite, cute_flick.clip_for(event, self._known_of(sprite)))
            self._say(sprite, cute_flick.pick_line(
                reaction.lines_for(event), rng=self._rng))
        # 被猛甩 = 负向心情（无论是否出演都记账）
        if reaction._peak_speed >= cute_flick.SCARED_PEAK_SPEED:
            self._mood_note(sprite, "throw_hard")

    # ---------------------------------------------------------------- 喂食
    def feed(self, food: str, sprite: Any) -> None:
        """投喂入口（壳层菜单命令转发）：开关关、无对象或忙时 no-op。"""
        if sprite is None or not self._flag("cute_feed_enabled"):
            return
        if self._busy(sprite):
            return
        hunger = self._hunger.get(sprite)
        if hunger is None:
            hunger = self._hunger[sprite] = cute_feed.HungerMachine(clock=self._clock)
        event_kind, line = cute_feed.offer(food, hunger, rng=self._rng)
        self._play(sprite, cute_feed.clip_for(event_kind, self._known_of(sprite)))
        self._say(sprite, line)
        if event_kind in ("eat_normal", "eat_favorite"):
            self._mood_note(sprite, "feed_eat")
            self._emit("eating")
        elif event_kind == "refuse_full":
            self._mood_note(sprite, "feed_refuse")

    # ---------------------------------------------------------------- 心情
    def _mood_of(self, sprite: Any) -> Any:
        if not self._flag("cute_mood_enabled"):
            return None
        machine = self._mood.get(sprite)
        if machine is None:
            path = self._path_of(sprite)
            if path is None:
                return None
            machine = self._mood[sprite] = cute_mood.MoodMachine.load(
                path, clock=self._clock, rng=self._rng)
        return machine

    def _mood_note(self, sprite: Any, event: str) -> None:
        m = self._mood_of(sprite)
        if m is not None:
            m.note_event(event)

    def _mood_lines_for(self, sprite: Any, chain: str, fallback) -> tuple:
        m = self._mood_of(sprite)
        if m is not None:
            return m.mood_lines_for(chain, fallback)
        return fallback

    # ---------------------------------------------------------------- tick
    def tick(self, sprites, dt: float) -> None:
        """推进一帧：gaze / hunger / mood / flick 观测（用注入时钟的实际流逝）。"""
        del dt  # dt 不参与：时间基是注入时钟，同探头世界口径
        if self._hidden:
            self._last_tick_at = self._clock()
            return
        now = self._clock()
        elapsed = max(0.0, now - self._last_tick_at)
        self._last_tick_at = now

        if self._flag("cute_gaze_follow_enabled"):
            self._tick_gaze(sprites, elapsed)
        else:
            self._gaze.reset()

        for sprite in list(sprites):
            self._observe_flick(sprite)
            if elapsed <= 0.0:
                continue
            if self._flag("cute_feed_enabled"):
                self._tick_hunger(sprite, elapsed)
            if self._flag("cute_mood_enabled"):
                self._tick_mood(sprite, elapsed)

    def _tick_gaze(self, sprites, dt: float) -> None:
        if self._cursor_x_fn is None or self._center_x_fn is None:
            return
        primary = self._primary_sprite(sprites)
        if primary is None:
            return
        self._gaze.set_busy(self._busy(primary))
        result = self._gaze.tick(
            dt, float(self._cursor_x_fn()), float(self._center_x_fn(primary)))
        if result is not None:
            offset_x, _facing = result
            try:
                primary.gaze_offset = offset_x
            except Exception:
                pass

    @staticmethod
    def _primary_sprite(sprites):
        lst = list(sprites)
        for s in lst:
            if getattr(s, "is_main", True):
                return s
        return lst[0] if lst else None

    def _tick_hunger(self, sprite: Any, dt: float) -> None:
        hunger = self._hunger.get(sprite)
        if hunger is None:
            hunger = self._hunger[sprite] = cute_feed.HungerMachine(clock=self._clock)
        if self._busy(sprite):
            return
        event = hunger.tick(dt)
        if event == "hint":
            self._say(sprite, cute_feed.hungry_hint_line(rng=self._rng))
        elif event == "beg":
            self._say(sprite, cute_feed.begging_line(rng=self._rng))

    def _tick_mood(self, sprite: Any, dt: float) -> None:
        m = self._mood_of(sprite)
        if m is None:
            return
        m.tick(dt)
        path = self._path_of(sprite)
        if path is not None:
            m.save(path)

    # ---------------------------------------------------------------- 生命周期
    def pause(self) -> None:
        self._hidden = True

    def resume(self) -> None:
        self._hidden = False
        self._last_tick_at = self._clock()

    def forget(self, sprite: Any) -> None:
        for table in (self._flick, self._hunger, self._mood, self._was_thrown):
            table.pop(sprite, None)

    def clear_all(self) -> None:
        for table in (self._flick, self._hunger, self._mood, self._was_thrown):
            table.clear()
        self._gaze.reset()

    def shutdown(self) -> None:
        """退出：把每只有状态的心情强制落盘（绕过节流）。"""
        for sprite, m in list(self._mood.items()):
            path = self._path_of(sprite)
            if path is not None:
                m._last_save_at = 0.0
                m.save(path)

    # ---------------------------------------------------------------- 内部面
    def _emit(self, event_name: str) -> None:
        if self._notify is not None:
            try:
                self._notify(event_name)
            except Exception:
                log.debug("[增补互动] 跟班通知失败", exc_info=True)

    def _play(self, sprite: Any, clip) -> None:
        if not clip or self._play_fn is None:
            return
        try:
            self._play_fn(sprite, clip)
        except Exception:
            log.debug("[增补互动] 播放失败 %s", clip, exc_info=True)

    def _say(self, sprite: Any, text: str) -> None:
        if not text or self._say_fn is None:
            return
        try:
            self._say_fn(sprite, text)
        except Exception:
            log.debug("[增补互动] 台词失败", exc_info=True)

    def _busy(self, sprite: Any) -> bool:
        if getattr(sprite, "dragging", False):
            return True
        if getattr(sprite, "interaction_state", INTERACTION_NORMAL) != INTERACTION_NORMAL:
            return True
        if self._busy_fn is None:
            return False
        try:
            return bool(self._busy_fn(sprite))
        except Exception:
            return False

    def _known_of(self, sprite: Any):
        if self._known_fn is None:
            return None
        try:
            return self._known_fn(sprite)
        except Exception:
            return None

    def _head_box_of(self, sprite: Any):
        if self._head_box_fn is None:
            return None
        try:
            return self._head_box_fn(sprite)
        except Exception:
            return None

    def _scale_of(self, sprite: Any) -> float:
        if self._scale_fn is not None:
            try:
                return float(self._scale_fn(sprite))
            except Exception:
                return 1.0
        return float(getattr(sprite, "scale", 1.0) or 1.0)

    def _path_of(self, sprite: Any):
        if self._state_path_fn is None:
            return None
        try:
            return self._state_path_fn(sprite)
        except Exception:
            return None


def create_cute_extra_world(config: Any, **kwargs) -> SpriteCuteExtraWorld:
    """工厂函数（壳层接线入口，与探头/彩蛋/可爱互动世界同构）。"""
    return SpriteCuteExtraWorld(config, **kwargs)


__all__ = ["SpriteCuteExtraWorld", "create_cute_extra_world"]
