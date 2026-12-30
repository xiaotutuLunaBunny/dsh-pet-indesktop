# -*- coding: utf-8 -*-
"""记忆脑（memory_brain）运行时与脑图窗的壳层接线（从 `pet/app.py` 拆出的职责模块）。

`AppShell` 经多继承持有这些方法，旧调用点（`AppShell.open_brain_map` 等）名字不变。
门控纪律：`feature_activation.is_active("memory_brain")` 假时，运行时与脑图窗都**在
构造/import 之前**早退——不 import `pet.brain`、不起后台线程、不注册 recall 接缝。
"""
from __future__ import annotations

import logging
from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from .. import catalog
from .. import feature_activation as feature_activation_mod


class BrainRuntimeAssembly:
    """AppShell 的记忆脑面：门控构造/退出收口/回复旁路/脑图窗单例。"""

    # ------------------------------------------------------------ 记忆脑（memory_brain）
    def _sync_brain_runtime(self) -> None:
        """门控构造进程级记忆脑运行时（激活才建；不激活则主路径逐字节不变）。

        门控挡在构造之前：``is_active("memory_brain")`` 假时连 ``pet.brain.runtime``
        都不 import——不起后台线程、不建 QTimer、不注册 ``memory_recall`` 接缝。
        chat 是它的硬依赖，chat 未激活时 ``is_active("memory_brain")`` 已判 False。
        """
        if not feature_activation_mod.is_active("memory_brain"):
            return
        if getattr(self, "_brain_runtime", None) is not None:
            return
        config_dir = getattr(self.config, "dir", None)
        if config_dir is None:
            return
        try:
            from ..brain.runtime import get_runtime
            self._brain_runtime = get_runtime(
                config=self.config,
                config_dir=config_dir,
                instance_id=str(getattr(self.config, "instance_id", "") or ""),
                current_character=lambda: str(
                    self._identity_config().get("character", catalog.DEFAULT_CHARACTER)),
                deliver=self._brain_deliver,
                complete=self._brain_complete_factory(),
                is_quiet=self._brain_is_quiet,
            )
        except Exception:
            logging.exception("记忆脑运行时接线失败（不影响对话）")
            self._brain_runtime = None

    def _close_brain_runtime(self) -> None:
        """退出收口：停 QTimer + 注销 ``memory_recall`` 接缝 + 停后台线程（幂等）。"""
        runtime = getattr(self, "_brain_runtime", None)
        if runtime is None:
            return
        self._brain_runtime = None
        try:
            runtime.close()
        except Exception:
            logging.exception("退出时收口记忆脑失败")
        try:
            from ..brain.runtime import reset_runtime_for_tests
            reset_runtime_for_tests()
        except Exception:
            logging.debug("解除记忆脑单例失败", exc_info=True)

    def _brain_deliver(self, line: str) -> None:
        """生活回路产出投递。

        生活回路给出的是**给模型的提示包装文案**（带“想提就自然地提一句”这类指令
        尾巴），直接上屏会把指令露给用户；它的正确消费者是主动对话引擎（把这条提示
        喂一次回复生成）。v1 接线默认**不上屏**（零打扰，与“打扰型默认关”一致），仅
        在用户显式打开 ``memory_brain.brain_utterance_enabled`` 时才作为气泡显示。
        """
        text = str(line or "").strip()
        if not text:
            return
        data = self.config.get("memory_brain", {})
        if not (isinstance(data, dict) and bool(data.get("brain_utterance_enabled", False))):
            logging.debug("记忆脑生活回路产出（默认不上屏，仅记录）：%s", text[:40])
            return
        overlay = getattr(self, "_overlay_shell", None)
        shower = getattr(overlay, "show_bubble", None) if overlay is not None else None
        if not callable(shower):
            win = getattr(self.instance, "win", None)
            shower = getattr(win, "show_bubble", None) if win is not None else None
        if callable(shower):
            try:
                shower(text, 8000)
            except Exception:
                logging.debug("记忆脑投递气泡失败", exc_info=True)

    def _brain_is_quiet(self) -> bool:
        """免打扰判定（生活回路安静时段之一）：复用 quiet_mode；取不到按 False。"""
        try:
            from .. import quiet_mode
            probe = getattr(quiet_mode, "is_quiet", None)
            if callable(probe):
                return bool(probe())
        except Exception:
            logging.debug("记忆脑免打扰查询失败", exc_info=True)
        return False

    def _brain_complete_factory(self):
        """构造 distill/emotion 复用的非流式补全闭包；无 key 时调用会抛→调用侧降级。

        复用既有网络层（``memory_extract._complete``），不新建网络栈。返回的闭包每次
        现读配置（改 key/模型即时生效）。
        """
        provider_holder: dict = {}
        config = self.config

        def _complete(messages):
            from ..chat.memory_extract import _complete as _mc_complete
            from ..chat.providers import OpenAICompatibleProvider
            provider = provider_holder.get("p")
            if provider is None:
                provider = OpenAICompatibleProvider()
                provider_holder["p"] = provider
            settings = config.chat_settings()
            pc = settings.active_config
            pc.api_key = config.resolve_api_key(pc)
            if not str(pc.api_key or "").strip():
                raise RuntimeError("no api key")
            return _mc_complete(provider, list(messages), pc)

        return _complete

    def open_brain_map(self) -> None:
        """打开「记忆脑图」窗（非模态单例；memory_brain 门控挡在任何 import/懒建之前）。

        与 :meth:`_sync_brain_runtime` 同口径：``is_active("memory_brain")`` 假时**直接
        return**——连 ``pet.brain`` 都不 import、不建窗口、不接 bus（未激活时主路径与
        常驻开销逐字节不变）。激活时才确保运行时已构造（幂等），从中复用进程级 bus，
        取不到再现取只读句柄（:func:`pet.brain.bus.get_bus` 本身是进程级单例）。
        """
        if not feature_activation_mod.is_active("memory_brain"):
            logging.info("记忆脑模块未激活，忽略「打开脑图」请求")
            return
        self._sync_brain_runtime()
        from ..brain.bus import get_bus
        from ..brain.map_window import BrainMapDialog

        config_dir = getattr(self.config, "dir", None)
        instance_id = str(getattr(self.config, "instance_id", "") or "")
        character = str(self._identity_config().get("character", catalog.DEFAULT_CHARACTER))
        runtime = getattr(self, "_brain_runtime", None)
        bus = getattr(runtime, "_bus", None) if runtime is not None else None
        if bus is None and config_dir is not None:
            bus = get_bus(Path(config_dir) / "brain")

        dialog = getattr(self, "brain_map_dialog", None)
        if dialog is not None and not shiboken6.isValid(dialog):
            dialog = None
            self.brain_map_dialog = None
        if dialog is None:
            # parent 必须是 QWidget：overlay 拓扑下 self.win 是 sprite 壳（QObject），
            # 直接当 parent 会在 QDialog 构造期 TypeError（同网络信息小窗）。
            parent = self.win
            dialog = BrainMapDialog(
                parent if isinstance(parent, QWidget) else None,
                config_dir=config_dir,
                instance_id=instance_id,
                character=character,
                bus=bus,
                is_active=feature_activation_mod.is_active,
            )
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            dialog.finished.connect(self._brain_map_finished)
            # 父窗销毁不一定发 finished，但一定发 destroyed：用带身份的收口兜住，
            # 避免单例长期指向失效对象（同 network_info）。
            dialog.destroyed.connect(
                lambda *_args, owner=self, target=dialog:
                    owner._brain_map_destroyed(target))
            self.brain_map_dialog = dialog
        inst = self.instance
        if inst is not None:
            inst._present_dialog(dialog)
        else:
            dialog.show()

    def _brain_map_finished(self, _result: int) -> None:
        """正常关闭：释放单例（必要时由 destroyed 再兜一次）。"""
        self.brain_map_dialog = None

    def _brain_map_destroyed(self, dialog) -> None:
        """脑图窗销毁时收口单例；**只认当前持有的那一个**（身份核对同 network_info）。"""
        if getattr(self, "brain_map_dialog", None) is dialog:
            self.brain_map_dialog = None
