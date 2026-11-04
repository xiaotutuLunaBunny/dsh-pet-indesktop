# -*- coding: utf-8 -*-
"""小跟班「心心」的独立跟随透明小窗（两种拓扑共用一份呈现件）。

拓扑无关：谁持有主宠、主宠此刻在屏幕哪个位置，都由调用方（接线层）在每次
推进时喂进来。本模块只负责——

- 窗口形态与气泡跟随器同一口径：Tool + 透明背景 + 鼠标穿透 + 永不抢焦点
  （``WindowDoesNotAcceptFocus`` + ``WA_ShowWithoutActivating``），跟班绝不会
  从用户手里夺走焦点或挡住点击；
- 只在 ``paintEvent`` 里把当前跟班帧交给判据层的纯函数
  ``cute_companion.paint_companion``；本文件不含任何判据，换形象/改行为都在
  ``cute_companion.py``。

窗口版在 ``window_cute_extra.py``、overlay 版在 ``sprite_cute_extra.py`` 各自
建一份本窗，锚点分别取 ``PetWindow`` 位置与主 sprite 的全局位置。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from . import cute_companion

log = logging.getLogger(__name__)


class CompanionFollowWidget(QWidget):
    """跟随主宠的透明小窗：由 ``paint_cb`` 决定这一帧画什么。

    ``paint_cb(painter)``：接线层注入的绘制回调（通常闭包到判据层的
    ``paint_companion(painter, machine.state)``）。缺省不画任何东西。
    """

    def __init__(self, paint_cb: Callable[[Any], Any] | None = None) -> None:
        super().__init__(None)
        self._paint_cb = paint_cb if callable(paint_cb) else None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(cute_companion.COMPANION_SIZE, cute_companion.COMPANION_SIZE)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self._paint_cb is None:
            return
        painter = QPainter(self)
        try:
            self._paint_cb(painter)
        finally:
            painter.end()


class CompanionRunner:
    """小跟班的跟班窗推进器（跟班行为 + 独立透明小窗）。

    与渲染拓扑无关：主宠的全局中心与"是否在动"由 ``pet_tracker()`` 回调提供（
    返回 ``(cx, cy, moving)``）。一个 33ms 节拍推进弹簧插值并移动小窗，只在
    召唤后才建表/建窗（收起时都销掉）。行为判据全在 ``cute_companion.py``。

    ``config``：热读 ``cute_companion_enabled`` 的进程级配置（关掉自动收起）。
    """

    def __init__(self, config: Any, pet_tracker: Callable[[], tuple], *,
                 clock=None, rng: Any = None, interval_ms: int = 33) -> None:
        self._config = config
        self._pet_tracker = pet_tracker if callable(pet_tracker) else (lambda: (0.0, 0.0, False))
        self._clock = clock if callable(clock) else time.monotonic
        self._rng = rng
        self._machine: cute_companion.CompanionMachine | None = None
        self._widget: CompanionFollowWidget | None = None
        self._last = self._clock()
        self._timer = QTimer()
        self._timer.setInterval(int(interval_ms))
        self._timer.timeout.connect(self._on_tick)

    # ---------------------------------------------------------------- 开关
    def _enabled(self) -> bool:
        getter = getattr(self._config, "get", None)
        fallback = bool(cute_companion.FLAG_DEFAULTS.get("cute_companion_enabled", True))
        if not callable(getter):
            return fallback
        try:
            return bool(getter("cute_companion_enabled", fallback))
        except Exception:
            return fallback

    @property
    def active(self) -> bool:
        return self._widget is not None

    def toggle(self) -> None:
        if self._widget is not None:
            self.close()
            return
        if not self._enabled():
            return
        self._open()

    def _open(self) -> None:
        if self._machine is None:
            self._machine = cute_companion.CompanionMachine(
                clock=self._clock, rng=self._rng)
        try:
            self._widget = CompanionFollowWidget(self._paint)
            cx, cy, _moving = self._pet_tracker()
            self._widget.move(int(cx), int(cy))
            self._widget.show()
            self._last = self._clock()
            self._timer.start()
        except Exception:
            log.debug("跟班小窗创建失败", exc_info=True)
            self._widget = None

    def close(self) -> None:
        self._timer.stop()
        if self._widget is not None:
            try:
                self._widget.close()
            except Exception:
                pass
            self._widget = None

    # ---------------------------------------------------------------- 事件
    def on_pet_pat(self) -> None:
        if self._machine is not None and self._enabled():
            self._machine.on_pet_pat()

    def on_pet_thrown(self) -> None:
        if self._machine is not None and self._enabled():
            self._machine.on_pet_thrown()

    def on_pet_eating(self) -> None:
        if self._machine is not None and self._enabled():
            self._machine.on_pet_eating()

    # ---------------------------------------------------------------- 推进
    def _on_tick(self) -> None:
        if self._machine is None or self._widget is None:
            self._timer.stop()
            return
        if not self._enabled():
            self.close()
            return
        now = self._clock()
        dt = max(0.0, now - self._last)
        self._last = now
        cx, cy, moving = self._pet_tracker()
        self._machine.advance(dt, float(cx), float(cy), pet_moving=bool(moving))
        s = self._machine.state
        self._widget.move(int(s.x), int(s.y))
        self._widget.update()

    def _paint(self, painter) -> None:
        if self._machine is None:
            return
        cute_companion.paint_companion(painter, self._machine.state)


__all__ = ["CompanionFollowWidget", "CompanionRunner"]
