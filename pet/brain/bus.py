# -*- coding: utf-8 -*-
"""记忆脑图的 Qt 事件总线 —— 把 :mod:`pet.brain.feed` 接成跨线程 queued 信号。

桌宠是 Qt 应用，脑图事件可能来自后台线程（对话提炼、存档、生活回路的定时器）。
按项目纪律「Qt 对象留在其 owning 线程、跨线程用 queued 信号」，本模块提供一个
进程级 ``BrainBus`` 单例：后台调用 ``emit`` → ``feed`` 落轨迹/入缓冲 →
``eventEmitted`` queued 信号投递到 GUI 线程的脑图 widget。

- ``has_viewer`` 由连着的窗口数（:meth:`attach` / :meth:`detach`）驱动：没有窗口
  连着时 ``feed`` 不组装原文，零额外成本；
- 主路径零影响：``emit`` 绝不抛（feed 内部已兜底），widget 出错也只告警；
- ``is_active`` 默认接 ``feature_activation.is_active("memory_brain")``（模块未
  注册或未激活时 feed 关闭）；未冻结快照时 ``is_active`` 恒 True，与既有门控口径一致。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .. import feature_activation as _fa
from .feed import BrainFeed
from .privacy import redact_tokens

log = logging.getLogger(__name__)


def wrap(obj: object, name: str, after, before=None) -> bool:
    """透明挂点包装器（对齐源 ``brain-feed.js`` 的 ``wrap``）。

    被包方法先原样调用（异常原样往外抛，不经过任何 catch），挂点自己 ``before``
    /``after`` 出错只告警。对返回值、异常、this、调用次数完全透明。返回是否
    成功包上（目标不存在 / 非函数 / 已包过 → False）。
    """
    original = getattr(obj, name, None)
    if not callable(original) or getattr(original, "__brainTapped", False):
        return False

    def wrapped(*args, **kwargs):
        pre = None
        if before is not None:
            try:
                pre = before(args, kwargs)
            except Exception as error:  # noqa: BLE001 - 挂点前出错只告警
                log.warning("[brain] 挂点 %s before 失败：%s", name, error)
        result = original(*args, **kwargs)
        try:
            after(args, kwargs, result, pre)
        except Exception as error:  # noqa: BLE001 - 挂点后出错只告警，不改返回值
            log.warning("[brain] 挂点 %s after 失败：%s", name, error)
        return result

    try:
        setattr(wrapped, "__brainTapped", True)
        setattr(obj, name, wrapped)
    except (AttributeError, TypeError):
        return False
    return True


class BrainBus(QObject):
    """进程级脑图事件总线（QObject 单例，GUI 线程构造）。

    ``eventEmitted`` 携带 ``{drop, nodes, key, reload}`` 表示删除跟随，
    携带 ``{id, at, type, region, ...}`` 表示普通事件。
    """

    eventEmitted = Signal(dict)

    def __init__(
        self,
        state_dir: Path | str | None = None,
        *,
        feed: BrainFeed | None = None,
        is_active=None,
    ) -> None:
        super().__init__()
        self._viewers = 0
        self._viewers_lock = threading.Lock()
        # 门控接缝：默认接 feature_activation（memory_brain 注册前恒 True，无消费
        # 方构造即无副作用）；测试与 Phase 5 入口可注入显式谓词验证关闭契约。
        active_fn = is_active if is_active is not None else (lambda: _fa.is_active("memory_brain"))
        self._feed = feed if feed is not None else BrainFeed(
            state_dir=state_dir,
            is_active=active_fn,
            has_viewer=self._has_viewer,
            redact=redact_tokens,
            log=lambda msg: log.info(msg),
        )
        self._feed.set_sink(self._deliver)
        self._feed.load_today_counts()
        self._feed.cleanup_trace()

    # ------------------------------------------------------------ 窗口连接计数
    def _has_viewer(self) -> bool:
        with self._viewers_lock:
            return self._viewers > 0

    def attach(self) -> None:
        """脑图窗口打开时调用：计入连接数（此后 ``feed`` 开始组装原文）。"""
        with self._viewers_lock:
            self._viewers += 1

    def detach(self) -> None:
        """脑图窗口关闭时调用：减连接数（归零后 ``feed`` 不再组装原文）。"""
        with self._viewers_lock:
            self._viewers = max(0, self._viewers - 1)

    # ------------------------------------------------------------ 投递
    def _deliver(self, event: dict) -> None:
        # queued：从后台线程安全投递到本 QObject 所在线程的槽。
        try:
            self.eventEmitted.emit(dict(event))
        except Exception:  # noqa: BLE001 - 投递绝不抛回主路径
            log.warning("[brain] 信号投递失败", exc_info=True)

    # ------------------------------------------------------------ 事件 API
    def emit(self, event_type: str, payload: dict | None = None):
        """发一个脑图事件（透传给 ``feed``）；返回事件 id 或 None，绝不抛。"""
        return self._feed.emit(event_type, payload)

    def drop(self, nodes=None, key: str | None = None, reload: bool = False) -> None:
        self._feed.drop(nodes=nodes, key=key, reload=reload)

    # ------------------------------------------------------------ 只读访问器
    @property
    def feed(self) -> BrainFeed:
        return self._feed

    def buffered_events(self, since_id: int | None = None, key: str | None = None) -> list[dict]:
        return self._feed.buffered_events(since_id=since_id, key=key)

    def region_counts(self) -> dict[str, int]:
        return self._feed.region_counts()

    def close(self) -> None:
        self._feed.close()


# ---------------------------------------------------------------- 进程级单例
_bus: BrainBus | None = None
_bus_lock = threading.Lock()


def get_bus(state_dir: Path | str | None = None) -> BrainBus:
    """返回进程级 ``BrainBus``（首次调用时构造；后续忽略 ``state_dir``）。

    在 Qt ``QApplication`` 存在后由消费方（脑图 widget / 对话挂点）调用。
    """
    global _bus
    with _bus_lock:
        if _bus is None:
            _bus = BrainBus(state_dir=state_dir)
        return _bus


def reset_bus_for_tests() -> None:
    """测试专用：销毁并解除单例，让下一个用例重新构造。"""
    global _bus
    with _bus_lock:
        if _bus is not None:
            try:
                _bus.close()
            except Exception:  # noqa: BLE001
                pass
        _bus = None
