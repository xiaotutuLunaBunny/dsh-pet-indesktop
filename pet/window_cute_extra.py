# -*- coding: utf-8 -*-
"""复杂互动增补的窗口侧接线（摸头 / 视线跟随 / 抛掷反应 / 喂食 / 跟班 / 心情）。

判据全在各 ``pet/cute_*.py`` 纯逻辑模块，本模块只做：
1. 把 PetWindow 的事件喂给判据层；
2. 用一个 1s 节拍推进 gaze / hunger / mood / companion（轻量级定时器）；
3. 在物理 tick 中转发 bounce/rest 给 flick 反应；
4. 呈现动画+台词经 ``_react`` 统一落口。

**不新增常驻高频定时器**：各链关掉时对应记账不启动（``sync_enabled`` 收口）。
"""
from __future__ import annotations

import logging
import time
from typing import Any

from PySide6.QtCore import QTimer

from . import (
    cute_companion,
    cute_companion_window,
    cute_feed,
    cute_flick,
    cute_gaze,
    cute_head_pat,
    cute_mood,
)

log = logging.getLogger(__name__)

# 统一节拍（所有秒级推进共用一个 1s 表，不另起新定时器）
TICK_MS = 1000


class CuteExtraController:
    """PetWindow 的复杂互动增补控制器。"""

    def __init__(self, win: Any, *, clock=None, rng: Any = None) -> None:
        self.win = win
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng

        # 子状态机
        self._gaze = cute_gaze.GazeFollow(clock=self._clock)
        self._flick = cute_flick.FlickReaction(clock=self._clock, rng=rng)
        self._hunger = cute_feed.HungerMachine(clock=self._clock)
        self._mood: cute_mood.MoodMachine | None = None  # 懒建（需 config_dir）
        self._companion: cute_companion.CompanionMachine | None = None
        self._companion_widget: Any = None

        self._last_tick = self._clock()
        self._timer = QTimer(win)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._on_tick)

    # ---------------------------------------------------------------- 配置热读
    def _flag(self, key: str) -> bool:
        cfg = getattr(self.win, "cfg", None)
        if cfg is None:
            from .cute_extra import EXTRA_FLAG_DEFAULTS
            return bool(EXTRA_FLAG_DEFAULTS.get(key, False))
        try:
            from .cute_extra import EXTRA_FLAG_DEFAULTS
            fallback = bool(EXTRA_FLAG_DEFAULTS.get(key, False))
            return bool(cfg.get(key, fallback))
        except Exception:
            return False

    # ---------------------------------------------------------------- 生命周期
    def sync_enabled(self) -> None:
        """按配置收口定时器和子状态。"""
        need_timer = (
            self._flag("cute_gaze_follow_enabled")
            or self._flag("cute_feed_enabled")
            or self._flag("cute_mood_enabled")
            or self._flag("cute_companion_enabled")
        )
        if need_timer and self.win.isVisible():
            self._last_tick = self._clock()
            self._timer.start()
        else:
            self._timer.stop()
        # gaze 忙判定
        if not self._flag("cute_gaze_follow_enabled"):
            self._gaze.reset()

    def on_hidden(self) -> None:
        self._timer.stop()

    def on_shown(self) -> None:
        self.sync_enabled()

    # ---------------------------------------------------------------- 摸头
    def on_click_head(self, local_x: float, local_y: float) -> bool:
        """点击热区判定：落在头顶时在普通点击反馈之上**追加**一次专属回应。

        恒返回 ``False``——普通点击反馈（Q 弹 + 点击动画 + 台词 + 音效）一字不改，
        与 overlay 世界（``sprite_cute_extra.on_sprite_clicked``）同一契约。
        由 ``_effects_consume_click`` 之后调用，传入窗口内局部坐标。
        """
        if not self._flag("cute_head_pat_enabled"):
            return False
        if self._busy():
            return False
        head_box = self._head_box()
        scale = float(getattr(self.win, "scale", 1.0))
        if not cute_head_pat.is_head_hit(local_x, local_y, scale, head_box):
            return False
        # 触发摸头回应（增量：不消费普通点击反馈）
        lines = self._mood_lines_for("head_pat", cute_head_pat.HEAD_PAT_LINES)
        self._react_head_pat(lines)
        self._mood_note("head_pat")
        self._companion_pat()
        return False

    def _head_box(self):
        from . import catalog
        cid = str(getattr(self.win, "cfg", None) and self.win.cfg.get("character", "") or "")
        lib = getattr(self.win, "lib", None)
        root = getattr(lib, "geometry_root", None) if lib else None
        try:
            return catalog.character_head_box(cid, root)
        except Exception:
            return None

    def _react_head_pat(self, lines) -> None:
        clip = cute_head_pat.clip_for(self._known_names())
        if clip:
            try:
                self.win.request_link_anim(clip)
            except Exception:
                log.debug("摸头动画播放失败", exc_info=True)
        text = cute_head_pat.pick_line(lines, rng=self._rng)
        if text:
            show = getattr(self.win, "_show_self_talk_text", None)
            if callable(show):
                show(text)

    # ---------------------------------------------------------------- 视线跟随
    def on_cursor_pos(self, cursor_x: float, cursor_y: float) -> None:
        """外部转发全局光标位置（由窗口 mouseMove 或全局 watcher 调用）。"""
        if not self._flag("cute_gaze_follow_enabled"):
            return
        self._gaze.note_activity()

    # ---------------------------------------------------------------- 抛掷反应
    def on_physics_enter(self) -> None:
        """进入抛掷物理时重置 FlickReaction。"""
        if not self._flag("cute_flick_react_enabled"):
            return
        self._flick.reset()
        self._companion_thrown()

    def on_physics_bounce(self, speed: float) -> None:
        """物理 tick 碰壁事件。"""
        if not self._flag("cute_flick_react_enabled"):
            return
        event = self._flick.on_bounce(speed)
        if event == "bounce_line":
            text = cute_flick.pick_line(self._flick.lines_for(event), rng=self._rng)
            if text:
                show = getattr(self.win, "_show_self_talk_text", None)
                if callable(show):
                    show(text)

    def on_physics_rest(self) -> None:
        """物理落地静止。"""
        if not self._flag("cute_flick_react_enabled"):
            return
        event = self._flick.on_rest()
        if event is None:
            return
        clip = cute_flick.clip_for(event, self._known_names())
        if clip:
            try:
                self.win.switch_clip(clip)
            except Exception:
                pass
        text = cute_flick.pick_line(self._flick.lines_for(event), rng=self._rng)
        if text:
            show = getattr(self.win, "_show_self_talk_text", None)
            if callable(show):
                show(text)
        # 心情：被猛甩 = 负向
        if self._flick._peak_speed >= cute_flick.SCARED_PEAK_SPEED:
            self._mood_note("throw_hard")

    # ---------------------------------------------------------------- 喂食
    def feed(self, food: str) -> None:
        """菜单投喂入口。"""
        if not self._flag("cute_feed_enabled"):
            return
        event_kind, line = cute_feed.offer(food, self._hunger, rng=self._rng)
        clip = cute_feed.clip_for(event_kind, self._known_names())
        if clip:
            try:
                self.win.request_link_anim(clip)
            except Exception:
                pass
        if line:
            show = getattr(self.win, "_show_self_talk_text", None)
            if callable(show):
                show(line)
        if event_kind in ("eat_normal", "eat_favorite"):
            self._mood_note("feed_eat")
            # 通知跟班
            if self._companion and self._flag("cute_companion_enabled"):
                self._companion.on_pet_eating()
        elif event_kind == "refuse_full":
            self._mood_note("feed_refuse")

    # ---------------------------------------------------------------- 跟班
    def toggle_companion(self) -> None:
        """召唤/收起小跟班。"""
        if not self._flag("cute_companion_enabled"):
            self._close_companion()
            return
        if self._companion_widget is not None:
            self._close_companion()
        else:
            self._open_companion()

    def is_companion_active(self) -> bool:
        """小跟班窗当前是否已召唤（菜单勾选态的真相来源）。"""
        return self._companion_widget is not None

    def _open_companion(self) -> None:
        if self._companion is None:
            self._companion = cute_companion.CompanionMachine(
                clock=self._clock, rng=self._rng)
        if self._companion_widget is not None:
            return
        try:
            self._companion_widget = cute_companion_window.CompanionFollowWidget(
                self.companion_paint)
            self._companion_widget.show()
        except Exception:
            log.debug("跟班小窗创建失败", exc_info=True)

    def _close_companion(self) -> None:
        if self._companion_widget is not None:
            try:
                self._companion_widget.close()
            except Exception:
                pass
            self._companion_widget = None

    def _advance_companion(self, dt: float) -> None:
        if self._companion is None or self._companion_widget is None:
            return
        win = self.win
        cx = win.x() + win.width() / 2.0
        cy = win.y() + win.height() / 2.0
        moving = bool(getattr(win, "_dragging", False)
                      or getattr(win, "_physics_mode", None) is not None)
        self._companion.advance(dt, cx, cy, pet_moving=moving)
        s = self._companion.state
        self._companion_widget.move(int(s.x), int(s.y))
        self._companion_widget.update()

    def companion_paint(self, painter) -> None:
        """由跟班小窗 paintEvent 调用。"""
        if self._companion is None:
            return
        cute_companion.paint_companion(painter, self._companion.state)

    def _companion_pat(self) -> None:
        if self._companion is not None and self._flag("cute_companion_enabled"):
            self._companion.on_pet_pat()

    def _companion_thrown(self) -> None:
        if self._companion is not None and self._flag("cute_companion_enabled"):
            self._companion.on_pet_thrown()

    # ---------------------------------------------------------------- 心情
    def _get_mood(self) -> cute_mood.MoodMachine | None:
        if not self._flag("cute_mood_enabled"):
            return None
        if self._mood is None:
            cfg = getattr(self.win, "cfg", None)
            config_dir = getattr(cfg, "dir", None) if cfg else None
            if config_dir is None:
                return None
            slot = getattr(cfg, "instance_id", "") or "0"
            path = str(config_dir) + f"/cute-mood-slot-{slot}.json"
            self._mood = cute_mood.MoodMachine.load(path, clock=self._clock, rng=self._rng)
        return self._mood

    def _mood_note(self, event: str) -> None:
        m = self._get_mood()
        if m is not None:
            m.note_event(event)

    def _mood_lines_for(self, chain: str, fallback: tuple[str, ...]) -> tuple[str, ...]:
        m = self._get_mood()
        if m is not None:
            return m.mood_lines_for(chain, fallback)
        return fallback

    # ---------------------------------------------------------------- 统一 tick
    def _on_tick(self) -> None:
        now = self._clock()
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now

        # 视线跟随
        if self._flag("cute_gaze_follow_enabled"):
            self._tick_gaze(dt)

        # 饥饿推进
        if self._flag("cute_feed_enabled"):
            self._tick_hunger(dt)

        # 心情推进 + 落盘
        if self._flag("cute_mood_enabled"):
            self._tick_mood(dt)

        # 跟班推进
        if self._flag("cute_companion_enabled"):
            self._advance_companion(dt)

    def _tick_gaze(self, dt: float) -> None:
        from PySide6.QtGui import QCursor
        cursor = QCursor.pos()
        win = self.win
        cx = win.x() + win.width() / 2.0
        busy = self._busy()
        self._gaze.set_busy(busy)
        result = self._gaze.tick(dt, float(cursor.x()), cx)
        if result is not None:
            offset_x, facing = result
            # 应用偏移（仅视觉层，不改变窗口位置 —— 通过 _draw_delta 微调）
            # 简化实现：暂存到窗口上供 paintEvent 消费
            win._gaze_offset = offset_x

    def _tick_hunger(self, dt: float) -> None:
        event = self._hunger.tick(dt)
        if event == "hint":
            text = cute_feed.hungry_hint_line(rng=self._rng)
            if text:
                show = getattr(self.win, "_show_self_talk_text", None)
                if callable(show):
                    show(text)
        elif event == "beg":
            text = cute_feed.begging_line(rng=self._rng)
            if text:
                show = getattr(self.win, "_show_self_talk_text", None)
                if callable(show):
                    show(text)

    def _tick_mood(self, dt: float) -> None:
        m = self._get_mood()
        if m is None:
            return
        m.tick(dt)
        # 节流落盘
        cfg = getattr(self.win, "cfg", None)
        config_dir = getattr(cfg, "dir", None) if cfg else None
        if config_dir:
            slot = getattr(cfg, "instance_id", "") or "0"
            path = str(config_dir) + f"/cute-mood-slot-{slot}.json"
            m.save(path)

    # ---------------------------------------------------------------- 公共工具
    def _busy(self) -> bool:
        if bool(getattr(self.win, "_music_sing_active", False)):
            return True
        if getattr(self.win, "_physics_mode", None) == "throw":
            return True
        return False

    def _known_names(self):
        fn = getattr(getattr(self.win, "lib", None), "names", None)
        if not callable(fn):
            return None
        try:
            return set(fn())
        except Exception:
            return None

    # ---------------------------------------------------------------- 关闭
    def shutdown(self) -> None:
        self._timer.stop()
        self._close_companion()
        # 最终落盘心情
        m = self._mood
        if m is not None:
            cfg = getattr(self.win, "cfg", None)
            config_dir = getattr(cfg, "dir", None) if cfg else None
            if config_dir:
                slot = getattr(cfg, "instance_id", "") or "0"
                path = str(config_dir) + f"/cute-mood-slot-{slot}.json"
                m._last_save_at = 0.0  # 强制绕过节流
                m.save(path)


__all__ = ["CuteExtraController", "TICK_MS"]
