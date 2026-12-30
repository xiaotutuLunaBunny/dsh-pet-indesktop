# -*- coding: utf-8 -*-
"""OverlayShell 的可爱互动/复杂互动壳侧面（从 `pet/overlay_shell.py` 拆出的 mixin）。

`OverlayShell` 经多继承持有这些方法；世界本体在 `sprite_cute_touch` /
`sprite_cute_extra`，这里只做壳侧取数（几何/素材名/状态路径/跟班事件）与菜单命令转发。
"""
from __future__ import annotations

import logging

from . import catalog
from .sprite_bubble import sprite_anchor_rect_global


class CuteShellHooks:
    """可爱互动（抚摸/双击/犯困）+ 复杂互动增补（摸头/视线/抛掷/喂食/心情/跟班）。"""

    # ---------------------------------------------------------- 可爱互动三面
    def _cute_of_sprite(self, sprite):
        """该 sprite 所在宿主的可爱互动世界（事件回调的取数面，同探头口径）。"""
        host = self._host_of(sprite) or self._main_host
        return None if host is None else host.cute

    def _on_sprite_pressed(self, sprite) -> None:
        """按下：抚摸会话开新一轮 + 认一次活跃（犯困中被点当场惊醒）。"""
        cute = self._cute_of_sprite(sprite)
        if cute is not None:
            cute.on_sprite_pressed(sprite)

    def _on_sprite_drag_motion(self, sprite, x: float) -> None:
        """真拖拽中的指针水平采样（全局 x）：世界自己按开关决定要不要记账。"""
        cute = self._cute_of_sprite(sprite)
        if cute is not None:
            cute.on_sprite_motion(sprite, float(x))

    def _cute_play(self, sprite, name: str) -> bool:
        """出演面：一次性动画落到**这只**的行为控制器（无世界/无素材都回 False）。

        ``play_once`` 自带「名字不在素材库就失败」守卫，所以素材缺失时只是不出演，
        世界那边照样只降不炸（见 ``sprite_cute_touch._react``）。
        """
        host = self.host_for_sprite(sprite)
        if host is None or not str(name or ""):
            return False
        try:
            return bool(host.behavior.play_once(sprite, str(name)))
        except Exception:
            logging.debug("overlay: 可爱互动播放失败 %s", name, exc_info=True)
            return False

    def _cute_say(self, sprite, text: str) -> bool:
        """台词面：走该 sprite 自己的自言自语落点（气泡门禁/时长/可点态一并继承）。

        主宠 = 壳自身，子宠 = 它的自言自语宿主；没有宿主（未建/已退出）就静默
        降级，不硬塞主宠的气泡——那是别宠头顶。
        """
        host = self._self_talk_host(sprite)
        if host is None:
            return False
        try:
            return bool(host._show_self_talk_text(str(text)))
        except Exception:
            logging.debug("overlay: 可爱互动台词失败", exc_info=True)
            return False

    def _cute_busy(self, sprite=None) -> bool:
        """忙判定：唱歌中、或联动动画在播/在排队——可爱互动不抢既有表演的画面。

        与 ``sprite_cute_touch._busy`` 里的 sprite 级判据（拖拽中/抛掷飞行中）互补：
        那两条世界自己看得到，音频与 Agent 联动只有壳知道。
        """
        del sprite  # 唱歌/联动是进程级呈现面，逐宠不各有一份
        if bool(getattr(self, "_music_sing_active", False)):
            return True
        if getattr(self, "_link_anim_current", None) or getattr(self, "_pending_link_anim", None):
            return True
        probe = getattr(self, "_link_anim_busy", None)
        return bool(probe()) if callable(probe) else False

    # ------------------------------------------------- 复杂互动增补：壳侧取数面
    # 下面这些方法都是给 ``sprite_cute_extra`` 世界当注入回调用的：几何 / 素材名 /
    # 状态路径 / 全局光标 / 跟班事件全部经本壳取（世界本体不 import shell/Qt widget）。
    def _sprite_known_names(self, sprite):
        """这只 sprite 在播库里的素材名集合（摸头/抛掷/喂食候选按它降级）。"""
        fn = getattr(getattr(sprite, "library", None), "names", None)
        if not callable(fn):
            return None
        try:
            return set(fn())
        except Exception:
            logging.debug("overlay: 取素材名集合失败", exc_info=True)
            return None

    def _sprite_head_box(self, sprite):
        """这只 sprite 的头顶热区框（**在播库**的素材根，同 body_box 口径）。"""
        lib = getattr(sprite, "library", None)
        if lib is None:
            return None
        cid = str(getattr(lib, "character_id", "") or "")
        try:
            return catalog.character_head_box(cid, getattr(lib, "geometry_root", None))
        except Exception:
            logging.debug("overlay: 取头顶热区失败", exc_info=True)
            return None

    def _cursor_global_x(self) -> float:
        """全局光标的 x（视线跟随采样用；取不到回 0.0，世界侧按开关决定是否记账）。"""
        try:
            from PySide6.QtGui import QCursor
            return float(QCursor.pos().x())
        except Exception:
            return 0.0

    def _sprite_center_global_x(self, sprite) -> float:
        """该 sprite 身体框全局中心的 x（视线跟随的“宠在哪”基准）。"""
        try:
            rect = sprite_anchor_rect_global(sprite, self._sprite_origin(sprite))
            return float(rect.center().x())
        except Exception:
            return 0.0

    def _sprite_state_path(self, sprite):
        """该 sprite 的心情持久化文件路径（逐 slot 一份；无目录 → None）。"""
        config_dir = self._spawn_config_dir()
        if not config_dir:
            return None
        slot = 0 if sprite is self.sprite else self._spawned_slots.get(sprite)
        if slot is None:
            slot = 0
        return f"{config_dir}/cute-mood-slot-{slot}.json"

    def _on_pet_event(self, event_name: str) -> None:
        """世界报上来的关键事件（被摸/被甩/进食）→ 转给小跟班推进器。"""
        runner = getattr(self, "_companion", None)
        if runner is None:
            return
        handler = {
            "pat": runner.on_pet_pat,
            "throw": runner.on_pet_thrown,
            "eating": runner.on_pet_eating,
        }.get(str(event_name))
        if not callable(handler):
            return
        try:
            handler()
        except Exception:
            logging.debug("overlay: 跟班事件失败 %s", event_name, exc_info=True)

    def _on_sprite_physics_bounce(self, sprite, speed: float) -> None:
        """物理碰壁即时回调 → 该 sprite 所在宿主的增补世界（抛掷反应判据）。"""
        host = self._host_of(sprite) or self._main_host
        extra = getattr(host, "cute_extra", None) if host is not None else None
        if extra is not None:
            extra.on_physics_bounce(sprite, float(speed))

    def _cute_extra_of_sprite(self, sprite):
        """该 sprite 所在宿主的增补互动世界（事件入口的取数面，同 ``_cute_of_sprite``）。"""
        host = self._host_of(sprite) or self._main_host
        return getattr(host, "cute_extra", None) if host is not None else None

    def _main_sprite_global_center(self):
        """主宠身体框全局中心与“是否在动”（小跟班弹簧跟随的锚点）。"""
        sprite = getattr(self, "sprite", None)
        if sprite is None:
            return (0.0, 0.0, False)
        try:
            rect = sprite_anchor_rect_global(sprite, self._sprite_origin(sprite))
            center = rect.center()
        except Exception:
            return (0.0, 0.0, False)
        moving = bool(self._dragging or self._physics_mode is not None)
        return (float(center.x()), float(center.y()), moving)

    # ------------------------------------------------- 复杂互动增补：菜单命令面
    def feed_pet(self, food: str) -> None:
        """投喂当前目标宠（菜单命令转发到它的增补世界；开关判据在世界侧）。"""
        sprite = self.alert_target_sprite() or getattr(self, "sprite", None)
        if sprite is None:
            return
        extra = self._cute_extra_of_sprite(sprite)
        if extra is not None:
            extra.feed(str(food), sprite)

    def toggle_companion(self) -> None:
        """召唤/收起小跟班「心心」（一张独立跟随透明小窗，懒建推进器）。"""
        from .cute_companion_window import CompanionRunner

        if self._companion is None:
            self._companion = CompanionRunner(
                self._config, self._main_sprite_global_center)
        self._companion.toggle()
        self._companion_active = bool(self._companion.active)
