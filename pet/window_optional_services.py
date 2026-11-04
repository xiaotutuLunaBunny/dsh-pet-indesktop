# -*- coding: utf-8 -*-
"""PetWindow 可选后台服务/效果控制器的懒装配 mixin（Phase 1 门控）。

把主动识屏 / Agent 联动 / 文件投喂 / 黄金回旋 / 边缘探头等“配置关闭就不构造”
的生命周期逻辑从 window.py 拆出，避免继续撑大 window.py（架构红线：行数预算）。
"""
from __future__ import annotations

import logging
from typing import Any

import shiboken6

from . import feature_activation
from .window_effects import (
    begin_rotation,
    end_rotation,
    unrotate_point,
)


class WindowFeatureGateMixin:
    """供 PetWindow 混入的可选服务/效果懒装配能力。"""

    cfg: Any
    proactive_watcher: Any = None
    agent_link_manager: Any = None
    _file_eater: Any = None
    _file_interpret: Any = None
    # 桌宠隐藏时的气泡改道面（AppShell 注入 → 灵动岛反馈气泡），见
    # window_alerts.redirect_hidden_bubble；None = 维持原丢弃行为。
    hidden_bubble_redirect: Any = None
    # 桌宠隐藏期间灵动岛反馈面是否可用（AppShell 注入 → _island_chat_available）。
    island_feedback_available: Any = None

    def pause_agent_link_for_hide(self) -> None:
        """桌宠隐藏时的联动监视器处置（_pause_activity 委托）。

        灵动岛反馈面可用（hidden_chat 开 + 岛在）时**不暂停**：隐藏期间岛是
        交互面，DSH 联动事件仍需实时驱动岛反馈气泡（气泡经
        hidden_bubble_redirect 改道）。否则照旧 pause() 省电（原行为）。"""
        manager = getattr(self, "agent_link_manager", None)
        if manager is None:
            return
        island_feedback = getattr(self, "island_feedback_available", None)
        if callable(island_feedback):
            try:
                if island_feedback():
                    return
            except Exception:
                pass
        manager.pause()
    _broker_facade: Any = None
    _golden_spin: Any = None
    _edge_probe: Any = None
    _throw_egg: Any = None
    _cute: Any = None
    _cute_extra: Any = None
    _music_lyric: Any = None

    # ------------------------------------------------------------ 判定
    def _proactive_wanted(self) -> bool:
        """行为开关 ∧ 模块激活：主动识屏停用后，即使 ``proactive_screen.enabled``
        还开着也不建对象、不起 8s 心跳与两条 worker 线程。"""
        if not feature_activation.is_active("proactive"):
            return False
        raw = self.cfg.get("proactive_screen", {})
        return bool((raw or {}).get("enabled", False))

    def _agent_link_wanted(self) -> bool:
        if not feature_activation.is_active("agent_link"):
            # 模块未激活：legacy 懒创建路径一个管理器都不许建（构造即
            # apply_config → 起监视器线程）；共享容器那条路径同理不构造。
            return False
        raw = self.cfg.get("agent_link", {})
        if not isinstance(raw, dict):
            return False
        for key in ("dsh", "claude", "cursor", "opencode"):
            if bool(raw.get(key, False)):
                return True
        return bool(raw.get("custom_agents"))

    # ------------------------------------------------------------ 懒创建
    def _ensure_proactive_watcher(self):
        """首次启用主动识屏时懒创建观察器；已存在则原样返回。

        主动识屏模块停用：**构造前挡**，返回 None。构造即 ``apply_config``，
        一旦建出来就是一条 8s 心跳 + 可能的 worker 线程——停用不能靠"建完再停"。
        """
        if not feature_activation.is_active("proactive"):
            return None
        if self.proactive_watcher is None:
            from .proactive import ProactiveScreenWatcher
            self.proactive_watcher = ProactiveScreenWatcher(self, self.cfg)
        return self.proactive_watcher

    def _ensure_agent_link_manager(self):
        """首次启用 Agent 联动时懒创建管理器；已存在则原样返回。

        模块未激活：返回 None，一个管理器都不构造（``AgentLinkManager.__init__``
        末尾就是 ``apply_config``，构造即起监视器线程）。调用方全部按 None 降级。
        """
        if not feature_activation.is_active("agent_link"):
            return None
        if self.agent_link_manager is None:
            from .agent_link import AgentLinkManager
            self.agent_link_manager = AgentLinkManager(self, self.cfg)
        return self.agent_link_manager

    # ------------------------------------------------------------ 文件投喂
    def install_file_eater(self):
        """挂载“吃垃圾文件”拖放处理器（幂等，只对 PetWindow 实例调用）。"""
        if self._file_eater is None:
            from .file_interpret.eater import FileEaterDropHandler
            self._file_eater = FileEaterDropHandler(self)
        return self._file_eater

    # ------------------------------------------------------------ 文件解读
    def install_file_interpreter(self):
        """挂载拖文件解读控制器（幂等）并与投喂处理器互相接线。

        启用与否不再走 sync：offer() 每次实时读 file_interpret.enabled，
        设置页改动即时生效且无需同步钩子。

        文件解读模块未激活（含硬依赖 chat 缺失）：**不构造控制器、不接管缝**，
        ``interpret_offer`` 保持 None（拖文件只播吃动画与统计）。模块闸在接线处
        而不是 offer()：控制器构造即持有 ChatService/SessionStore，停用后连
        这两个对象都不该出现。
        """
        if not feature_activation.is_active("file_interpret"):
            self.install_file_eater().interpret_offer = None
            return self._file_interpret
        if self._file_interpret is None:
            from .file_interpret import FileInterpretController
            self._file_interpret = FileInterpretController(self)
        self.install_file_eater().interpret_offer = self._file_interpret.offer
        return self._file_interpret

    # ------------------------------------------------------------ 黄金回旋/边缘探头
    def _install_effect_services(self):
        """安装效果控制器（幂等）。PetWindow 构造末尾调用一次。"""
        if self._edge_probe is None:
            from .edge_probe import EdgeProbeController
            self._edge_probe = EdgeProbeController(self)
        if self._golden_spin is None:
            from .golden_spin import GoldenSpinController
            self._golden_spin = GoldenSpinController(self)
        if self._throw_egg is None:
            from .throw_egg import ThrowEggController
            self._throw_egg = ThrowEggController(self)
        if self._cute is None:
            from .window_cute_touch import CuteTouchController
            self._cute = CuteTouchController(self)
            self._cute.sync_enabled()
        if self._cute_extra is None:
            from .window_cute_extra import CuteExtraController
            self._cute_extra = CuteExtraController(self)
            self._cute_extra.sync_enabled()
        return self

    # ------------------------------------------------------------ 歌词显示
    def install_music_lyric(self):
        """安装歌词显示控制器（幂等）。

        音乐模块未激活：返回 None，一个控制器都不构造（1s 轮询、取词线程、
        常驻 SMTC 采样线程都随之不存在）。调用方全部按 None 降级。
        """
        if not feature_activation.is_active("music"):
            return None
        if self._music_lyric is None:
            from .music.lyric_controller import MusicLyricController
            self._music_lyric = MusicLyricController(self)
        return self._music_lyric

    def set_instrumental_playing(self, on: bool) -> None:
        """标记"当前放的是纯音乐"，让音乐自动唱歌不再触发。

        纯音乐没有可唱的句子。这里只置标志，真正的判定在
        ``window_alerts.check_music_sing``——在那里拦一道，比让歌词控制器
        每拍去"停止唱歌"要干净：否则两边一个关一个开，会持续打架。
        """
        self._instrumental_playing = bool(on)
        if on:
            self._music_sing_active = False

    def sync_music_lyric(self) -> None:
        """按配置启停歌词显示。

        不在这里判断窗口可见性：隐藏/显示是随时发生的，而控制器每次轮询都会
        自行检查可见性并空转。放在这里判断反而会漏掉"配置写入时窗口恰好隐藏"
        的情况，导致功能再也起不来。
        """
        if not feature_activation.is_active("music"):
            # 音乐模块未激活：已装的控制器走既有 shutdown 收口并置 None
            # （不起 1s 轮询、不取词、不拉 SMTC 采样线程）
            self.shutdown_music_lyric()
            self._music_lyric = None
            return
        enabled = bool(self.cfg.get("music_lyric_enabled", False))
        if not enabled and self._music_lyric is None:
            return  # 从未启用过：不为一个关着的功能白养一个定时器
        controller = self.install_music_lyric()
        controller.apply_lead()  # 提前量可能刚在设置里改过，先同步再启停
        controller.sync_enabled(enabled)

    def pause_music_lyric(self) -> None:
        """窗口隐藏：停掉歌词的 1s 轮询（`_effects_on_hidden` 调用）。

        控制器只停表不复位：``_on_tick`` 本就在不可见时短路，隐藏期间进度基准
        同样不推进，"停表"与"继续空转"的观感一致；复位反而会顺带清掉纯音乐
        标志。显示时由 ``_effects_on_shown`` → ``sync_music_lyric`` 按配置恢复。
        """
        controller = getattr(self, "_music_lyric", None)
        if controller is not None:
            controller.pause()

    def shutdown_music_lyric(self) -> None:
        """窗口关闭/会话结束：停掉歌词轮询（与 agent_link.shutdown 同处收口）。

        关闭后 ``win.close()`` 只隐藏不销毁，残留的 QTimer 会继续对半销毁
        窗口触发；会话结束（关机/注销）路径上更不该再每秒起一次
        ``asyncio.run`` + WinRT SMTC 调用（issue #111 的纪律）。
        """
        controller = getattr(self, "_music_lyric", None)
        if controller is not None:
            controller.shutdown()

    def trigger_golden_spin(self) -> None:
        """右键菜单入口：立即开始黄金回旋（边缘探头激活时不叠加）。"""
        self._install_effect_services()
        if self._edge_probe.active:
            return
        self._golden_spin.cancel_pending()
        self._golden_spin.start()

    def set_edge_probe_enabled(self, on: bool) -> None:
        """右键菜单/设置开关：写配置并同步控制器。"""
        self._install_effect_services()
        on = bool(on)
        self.cfg.set("edge_probe_enabled", on)
        self.cfg.save()
        self._edge_probe.set_enabled(on)

    # ------------------------------------------------------------ 可爱互动开关
    def _set_cute_flag(self, key: str, on: bool) -> None:
        """可爱互动三开关的共同写入口：写配置 + 落盘 + 同步控制器。

        控制器是**每次判定现读配置**的（热改即时生效），这里的 sync 只负责
        「犯困关掉时把 1s 表停掉」这一件有常驻成本的事。
        """
        self._install_effect_services()
        self.cfg.set(key, bool(on))
        self.cfg.save()
        self._cute.sync_enabled()

    def set_cute_pat_enabled(self, on: bool) -> None:
        self._set_cute_flag("cute_pat_enabled", on)

    def set_cute_double_tap_enabled(self, on: bool) -> None:
        self._set_cute_flag("cute_double_tap_enabled", on)

    def set_cute_sleepy_enabled(self, on: bool) -> None:
        self._set_cute_flag("cute_sleepy_enabled", on)

    # ------------------------------------------------------------ 复杂互动增补六开关
    def _set_cute_extra_flag(self, key: str, on: bool) -> None:
        """复杂互动增补六开关的共同写入口：写配置 + 落盘 + 同步控制器。

        与 ``_set_cute_flag`` 同一手法：各链判定都是**现读配置**（热改即时生效），
        这里的 sync 只负责「全部关掉时把 1s 节拍停掉」这一件有常驻成本的事。
        """
        self._install_effect_services()
        self.cfg.set(key, bool(on))
        self.cfg.save()
        self._cute_extra.sync_enabled()

    def set_cute_head_pat_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_head_pat_enabled", on)

    def set_cute_gaze_follow_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_gaze_follow_enabled", on)

    def set_cute_flick_react_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_flick_react_enabled", on)

    def set_cute_feed_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_feed_enabled", on)

    def set_cute_companion_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_companion_enabled", on)

    def set_cute_mood_enabled(self, on: bool) -> None:
        self._set_cute_extra_flag("cute_mood_enabled", on)

    # ------------------------------------------------------------ 增补交互动作入口
    def feed_pet(self, food: str) -> None:
        """菜单投喂入口：转发到增补控制器（开关关时控制器自身 no-op）。"""
        self._install_effect_services()
        self._cute_extra.feed(food)

    def toggle_companion(self) -> None:
        """菜单召唤/收起小跟班入口。"""
        self._install_effect_services()
        self._cute_extra.toggle_companion()

    # -------------------------------------------------------- 菜单命令面（与 overlay facade 同名）
    # context_menus 的建造器按 on_feed / on_companion_toggle / companion_active 找宿主能力，
    # 两个拓扑（PetWindow / SpriteMenuFacade）都实现这一套同名面。
    def on_feed(self, food: str) -> None:
        self.feed_pet(food)

    def on_companion_toggle(self) -> None:
        self.toggle_companion()

    def companion_active(self) -> bool:
        """小跟班窗是否已召唤（菜单开关行的勾选态；未装配控制器 = 未召唤）。"""
        extra = getattr(self, "_cute_extra", None)
        return bool(extra.is_companion_active()) if extra is not None else False

    # ------------------------------------------------------------ 窗口钩子
    def _effects_probe_active(self) -> bool:
        return bool(getattr(self, "_edge_probe", None) and self._edge_probe.active)

    def _effects_current_angle(self) -> float:
        if self._effects_probe_active():
            return float(self._edge_probe.current_angle_deg())
        egg = getattr(self, "_throw_egg", None)
        if egg is not None and egg.active:
            return float(egg.current_angle_deg())
        spin = getattr(self, "_golden_spin", None)
        if spin is not None and spin.active:
            return float(spin.current_angle_deg())
        return 0.0

    def _effects_paint(self, painter, rect) -> None:
        """paintEvent / _sync_mask 共用：进入旋转坐标系。"""
        angle = self._effects_current_angle()
        if abs(angle) > 1e-6:
            begin_rotation(painter, rect, angle)

    def _effects_paint_end(self, painter, rect) -> None:
        angle = self._effects_current_angle()
        if abs(angle) > 1e-6:
            end_rotation(painter, angle)

    def _effects_untransform(self, point, rect):
        """命中测试逆变换：把窗口逻辑点映射回未旋转坐标系。"""
        return unrotate_point(point, rect, self._effects_current_angle())

    def _effects_filter_switch(self, name: str) -> str:
        """边缘探头/彩蛋飞行会话期间只允许待机/转向动画；其它请求降级到随机待机。"""
        if not self._effects_probe_active():
            egg = getattr(self, "_throw_egg", None)
            if egg is None or not egg.active:
                return name
        idles = list(getattr(self, "idles", ()) or ())
        turns = list(getattr(self, "turns", ()) or ())
        if name in idles or name in turns or not idles:
            return name
        return self._pick(idles)

    def _effects_consume_click(self, local_pos: Any = None) -> bool:
        """点击事件先给效果层消费；边缘探头点击返回 True（普通点击不再触发）。

        可爱互动的双击连击也在这里收口：第一下照常返回 False（Q 弹 + 点击动画 +
        点击台词一律不变），只有短间隔内的第二下被消费并换成双击专属回应。

        摸头热区是**增量**：落在头顶时只在普通点击反馈之上追加一次专属回应，
        绝不消费这一下（返回 False），原有 Q 弹/点击动画/点击台词一字不改。
        """
        if self._effects_probe_active():
            self._edge_probe.on_clicked()
            return True
        cute = getattr(self, "_cute", None)
        if cute is not None and cute.on_click():
            return True
        extra = getattr(self, "_cute_extra", None)
        if extra is not None and local_pos is not None:
            try:
                extra.on_click_head(float(local_pos.x()), float(local_pos.y()))
            except Exception:
                logging.getLogger(__name__).debug("摸头热区判定失败", exc_info=True)
        return False

    def _effects_on_press(self) -> None:
        """按下开新一轮抚摸会话（弹弓/取消等不走松手的路径也保证不残留）。"""
        cute = getattr(self, "_cute", None)
        if cute is not None:
            cute.on_press()

    def _effects_note_drag_motion(self, x) -> None:
        """拖拽期间的指针水平采样：只有按住拖动才喂，成本是一次减法。"""
        cute = getattr(self, "_cute", None)
        if cute is not None:
            cute.on_motion(x)

    def _effects_route_click_golden_spin(self) -> bool:
        """点击触发黄金回旋路由。

        - 直连模式（golden_spin_direct）或角色无点击素材时：立即 spin_direct()
          并返回 True，调用方不再播放 Q 弹/点击素材。
        - armed 模式（有点击素材且未开启直连）：arm_after_click() 并返回 False，
          调用方继续播点击动画，播完后由 _effects_on_click_anim_finished 接续。
        - 未开启“点击触发黄金回旋”时返回 False，调用方走普通点击链路。
        """
        if self._effects_probe_active():
            return False
        if not bool(self.cfg.get("golden_spin_on_click", False)):
            return False
        spin = getattr(self, "_golden_spin", None)
        if spin is None:
            return False
        direct = bool(self.cfg.get("golden_spin_direct", False))
        has_clips = bool(getattr(self, "clicks", None))
        if not direct and has_clips:
            spin.arm_after_click()
            return False
        spin.cancel_pending()
        spin.spin_direct()
        return True

    def _effects_on_click_anim_finished(self) -> None:
        spin = getattr(self, "_golden_spin", None)
        if spin is not None:
            spin.consume_click_finished()

    def _effects_on_drag_started(self) -> None:
        if self._effects_probe_active():
            self._edge_probe.on_drag_started()

    def _effects_on_release(self, was_dragging: bool) -> None:
        edge = getattr(self, "_edge_probe", None)
        if edge is not None:
            edge.on_release(bool(was_dragging))
        cute = getattr(self, "_cute", None)
        if cute is not None:
            cute.on_release(bool(was_dragging))

    def _effects_on_hidden(self) -> None:
        edge = getattr(self, "_edge_probe", None)
        if edge is not None:
            edge.pause()
        spin = getattr(self, "_golden_spin", None)
        if spin is not None:
            spin.cancel()
        cute = getattr(self, "_cute", None)
        if cute is not None:
            cute.on_hidden()
        extra = getattr(self, "_cute_extra", None)
        if extra is not None:
            extra.on_hidden()
        # 歌词轮询同属"不可见即零消耗"：隐藏期间停表，显示时由
        # _effects_on_shown → sync_music_lyric 按配置恢复。
        self.pause_music_lyric()

    def _effects_on_shown(self) -> None:
        edge = getattr(self, "_edge_probe", None)
        if edge is not None:
            edge.resume()
        cute = getattr(self, "_cute", None)
        if cute is not None:
            cute.on_shown()
        extra = getattr(self, "_cute_extra", None)
        if extra is not None:
            extra.on_shown()
        # 首次显示时若配置已开也在这里装上（sync_music_lyric 幂等）；
        # 隐藏期间用户可能刚改过开关，故恢复也要重读配置而不是无条件 start。
        self.sync_music_lyric()

    def match_shutdown(self) -> None:
        """会话结束（Windows 关机/注销）收口本窗（issue #111）。

        必须由 ``WM_QUERYENDSESSION`` 这一层触发、而不是等 ``closeEvent``：
        关机窗口期内本进程每多活一秒、动画链每多切一次，都可能 CreateProcess
        新的 ffmpeg；新进程在已拆除的会话里会以 0xc0000142 弹窗阻塞关机。

        步骤与理由（**顺序不可颠倒**）：
        1. 先 ``_pause_activity()``：停当前 reader、停全部活动 timer、
           ``pause_warm()``、清预测预热。必须**先**做——它自身在 ``_closing``
           置位后是短路 no-op（那是给「已关闭/会话结束后迟到的 hideEvent」用的），
           先置 ``_closing`` 会让停机一步都做不到；
        2. 再置 ``_closing``（closeEvent 同款生命周期守卫）——帧驱动的动画切换
           （_on_frame/移动/自动移动）、``_resume_activity`` 与预测预热都会据此
           短路，reader 自此不会被复活；
        3. ``shutdown_music_lyric()``：歌词的 1s 轮询会在 GUI 线程起
           ``asyncio.run`` + WinRT SMTC 调用，关机窗口期内同样不该再有生产者；
        4. ``detach_decode_sessions()`` 收尾本窗共享解码 broker 会话（发布/订阅
           钩子摘除），与 closeEvent 的收尾保持一致。

        不调 ``close()``：会话结束时进程随即退出，closeEvent 的写盘/销毁链既非
        必需又会拖长清理窗口。每步独立兜异常（半销毁窗口不得阻断其余收口）。
        """
        try:
            if not shiboken6.isValid(self):
                return  # C++ 侧已销毁的半死窗口：无可收口
        except Exception:
            pass
        # 与 hideEvent 同款置位「窗口不可见」暂停态：会话结束后没有任何可见效果，
        # 该标志还让 _on_frame/_on_switch_retry_timeout 等入口一并短路（双保险）。
        self._hidden_paused = True
        try:
            pause = getattr(self, "_pause_activity", None)
            if callable(pause):
                pause()
        except Exception:
            logging.getLogger(__name__).debug("会话结束时暂停窗口活动失败", exc_info=True)
        self._closing = True
        try:
            self.shutdown_music_lyric()
        except Exception:
            logging.getLogger(__name__).debug("会话结束时停止歌词轮询失败", exc_info=True)
        try:
            extra = getattr(self, "_cute_extra", None)
            if extra is not None:
                extra.shutdown()
        except Exception:
            logging.getLogger(__name__).debug("会话结束时收口复杂互动失败", exc_info=True)
        try:
            detach = getattr(self, "detach_decode_sessions", None)
            if callable(detach):
                detach()
        except Exception:
            logging.getLogger(__name__).debug("会话结束时收尾解码会话失败", exc_info=True)

    def _effects_skip_turn_facing(self) -> bool:
        return self._effects_probe_active()

    # ------------------------------------------------------------ 抛掷物理反应钩子
    def _effects_on_physics_enter(self) -> None:
        """进入抛掷物理：重置 FlickReaction 的墙冷却与峰速记账（窗口采样转发）。"""
        extra = getattr(self, "_cute_extra", None)
        if extra is not None:
            extra.on_physics_enter()

    def _effects_on_physics_bounce(self, speed: float) -> None:
        """物理 tick 碰壁（一次性新弹跳）：够格时吐槽一句。"""
        extra = getattr(self, "_cute_extra", None)
        if extra is not None:
            extra.on_physics_bounce(float(speed))

    def _effects_on_physics_rest(self) -> None:
        """物理落地静止：分档出演晕头/受惊反应。"""
        extra = getattr(self, "_cute_extra", None)
        if extra is not None:
            extra.on_physics_rest()

    # ------------------------------------------------------------ 同步
    def sync_optional_services(self) -> None:
        """设置刷新公共入口：按配置懒装配/同步主动识屏、Agent 联动与效果控制器。"""
        if self._proactive_wanted():
            self._ensure_proactive_watcher().apply_config()
        elif self.proactive_watcher is not None:
            self.proactive_watcher.apply_config()
        if self._agent_link_wanted():
            self._ensure_agent_link_manager().apply_config()
        elif self.agent_link_manager is not None:
            self.agent_link_manager.apply_config()
        self._install_effect_services()
        self._edge_probe.set_enabled(bool(self.cfg.get("edge_probe_enabled", False)))
        self._cute.sync_enabled()
        self._cute_extra.sync_enabled()
        self.sync_music_lyric()
