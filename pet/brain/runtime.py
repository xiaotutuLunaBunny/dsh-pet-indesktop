# -*- coding: utf-8 -*-
"""记忆脑运行时编排器（Phase 5 接线）：把 Phase 0-4 的构件在门控后接入主路径。

本模块是**唯一**允许把 brain 各服务连到桌宠主路径的地方。它只在
``feature_activation.is_active("memory_brain")`` 为真时由 :func:`get_runtime` 构造
（门控挡在构造之前：不激活就没有这个对象、没有线程、没有定时器、没有对
``memory_recall`` 的接缝注册）。未激活时主路径完全走原逻辑，逐字节不变。

线程纪律（与 Qt / SQLite 一致，避免跨线程共享连接）：

- **GUI 线程**：``BrainRuntime.__init__`` 里构造 Qt 桥（``_BrainBridge``）与低频
  ``QTimer``；注册 ``memory_recall`` 的路由装配器与命中观察者；每轮 recall 只让
  路由装配器做**纯内存**判定（pending 路），绝不在 GUI 线程发网络 / 读 SQLite /
  落盘。
- **后台线程**（单飞 daemon）：存档 → 提炼 → 情绪判读 → FSRS 代谢复习 → 图谱/向量
  建索引，全部在这一条线程上用**各自的** SQLite 连接执行；写盘/网络都在这条线上，
  永不阻塞对话。产出的生活回路线文案经 ``_BrainBridge`` 的 queued 信号回到 GUI 投递。

每一步旁路都整体兜底（``try/except`` 只记日志），绝不把异常抛回对话或 GUI 路径——
沿用源项目「只读旁路、连不上即降级」的纪律。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

#: 后台线程被唤醒处理一批旁路任务的最小间隔（去抖：连续多轮回复不重复存档/提炼）。
_REPLY_DEBOUNCE_SECONDS = 20.0
#: 生活回路低频定时器间隔（到期约定扫描）。低频，避免常态开销。
_LIFE_TICK_MS = 5 * 60 * 1000
#: 后台 worker 有界 join 的超时（退出收口）。
_WORKER_JOIN_TIMEOUT = 2.0


def _now_ms() -> float:
    return datetime.now().timestamp() * 1000.0


class _BrainBridge:
    """GUI 线程 Qt 桥：把后台产出（生活回路文案）经 queued 信号送回 GUI 投递。

    单独一个 QObject 持有 ``QTimer`` 与信号，保证定时器/信号都挂在构造它的 GUI
    线程上；worker 线程只 ``emit``（跨线程自动 queued），绝不直接触碰 GUI 对象。
    """

    def __init__(self, deliver: Callable[[str], Any]) -> None:
        from PySide6.QtCore import QObject, QTimer, Signal

        class _Bridge(QObject):
            lineReady = Signal(str)

        self._q = _Bridge()
        self._q.lineReady.connect(self._on_line)
        self._deliver = deliver
        self._timer = QTimer(self._q)
        self._timer.setInterval(_LIFE_TICK_MS)
        self._timer.timeout.connect(lambda: None)  # 默认空槽，start_life 时替换
        self._tick_cb: Callable[[], None] | None = None

    def _on_line(self, line: str) -> None:
        try:
            self._deliver(line)
        except Exception:  # noqa: BLE001 - 投递失败绝不影响后台线程
            log.debug("记忆脑文案投递失败（已忽略）", exc_info=True)

    def post_line(self, line: str) -> None:
        """后台线程调用：把一行投递回 GUI（queued）。"""
        try:
            self._q.lineReady.emit(str(line))
        except Exception:  # noqa: BLE001
            log.debug("记忆脑投递信号发射失败（已忽略）", exc_info=True)

    def start_life(self, tick_cb: Callable[[], None]) -> None:
        self._tick_cb = tick_cb
        try:
            self._timer.timeout.disconnect()
        except (RuntimeError, TypeError):
            pass
        self._timer.timeout.connect(lambda: (self._tick_cb or (lambda: None))())
        self._timer.start()

    def stop_life(self) -> None:
        try:
            self._timer.stop()
        except Exception:  # noqa: BLE001
            pass


class BrainRuntime:
    """记忆脑编排器：装配各服务、注册检索/命中接缝、驱动后台旁路与生活回路。"""

    def __init__(
        self,
        *,
        config: Any,
        config_dir: Path | str,
        instance_id: str = "",
        current_character: Callable[[], str],
        deliver: Callable[[str], Any],
        complete: Callable[[list[dict[str, str]]], str] | None = None,
        is_quiet: Callable[[], bool] | None = None,
    ) -> None:
        self._config = config
        self._config_dir = Path(config_dir)
        self._instance_id = str(instance_id or "")
        self._current_character = current_character
        self._complete = complete
        self._is_quiet = is_quiet
        brain_dir = self._config_dir / "brain"
        brain_dir.mkdir(parents=True, exist_ok=True)
        self._brain_dir = brain_dir

        # 事件总线（进程级单例，GUI 线程构造）：所有服务的 emit 接缝统一指向它。
        from .bus import get_bus
        self._bus = get_bus(brain_dir)
        emit = self._bus.emit

        # 记忆读取（按当前角色）：路由装配 / 生活回路素材都走它。
        from ..chat.memory import ChatMemory, memory_path

        def _memory() -> ChatMemory:
            cid = str(self._current_character() or "")
            return ChatMemory(memory_path(self._config_dir, self._instance_id, cid))

        self._memory = _memory

        # 各服务的“路径/工厂”，真正实例延后到后台线程首次使用时构造（连接绑定该线程）。
        self._vectors_path = brain_dir / "vectors.db"
        self._graph_path = brain_dir / "graph.db"
        self._decay_path = brain_dir / "memory-decay.json"
        self._emotion_path = brain_dir / "emotion.json"
        self._life_path = brain_dir / "life-loop.json"
        self._emit = emit
        self._embedder = self._build_embedder()

        # GUI 线程桥 + 定时器（只在构造，即 memory_brain 已激活时才存在）。
        self._bridge = _BrainBridge(deliver)

        # 后台单飞 worker。
        self._lock = threading.Lock()
        self._work = threading.Condition(self._lock)
        self._reply_due = 0.0
        self._life_due = False
        self._decay_ids: set[str] = set()
        self._stop = False
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="brain-runtime-worker")
        self._thread.start()

        # 惰性后台服务句柄（首次后台使用时建）。
        self._bg_decay = None
        self._bg_emotion = None
        self._bg_graph = None
        self._bg_vectors = None
        self._bg_archiver = None
        self._bg_distiller = None
        self._bg_life = None

        # 注册主路径接缝（五路 recall 的 routes builder + 命中观察者）。
        from ..chat import memory_recall
        memory_recall.set_routes_builder(self._routes_builder)
        memory_recall.set_hit_observer(self._note_hit_ids)

        # 生活回路定时器：仅在子开关打开时挂上（低频，扫描到期约定）。
        if self._life_enabled():
            self._bridge.start_life(lambda: self._schedule_life_tick())

    # ------------------------------------------------------------ 配置解析
    def _brain_data(self) -> dict:
        raw = self._config.get("memory_brain", {})
        return raw if isinstance(raw, dict) else {}

    def _life_enabled(self) -> bool:
        return bool(self._brain_data().get("life_loop_enabled", True))

    def _emotion_mode(self) -> str:
        # 默认关：影子/注入都是用户显式打开的可选项（memory_brain_emotion_mode）。
        return str(self._brain_data().get("emotion_mode", "off") or "off")

    def _distill_wanted(self) -> bool:
        # 话题提炼会发小模型请求，属"默认关闭的可选增强"：即便 memory_brain 已激活，
        # 也只有用户显式打开 ``distill_enabled`` 才付这笔网络/成本，否则仅本地切块。
        return bool(self._brain_data().get("distill_enabled", False))

    def _build_embedder(self):
        """embedding 未配置 → None（语义路不可用、不发任何请求）。"""
        data = self._brain_data()
        base = str(data.get("embedding_base_url", "") or "").strip()
        model = str(data.get("embedding_model", "") or "").strip()
        if not base or not model:
            return None
        try:
            from .vectors import ApiEmbedder
            return ApiEmbedder(base, model, api_key=str(data.get("embedding_api_key", "") or ""),
                               timeout=float(data.get("embedding_timeout", 8.0)))
        except Exception:  # noqa: BLE001 - 配置不合法即退回无向量
            log.debug("记忆脑 embedding 配置不可用，语义路关闭", exc_info=True)
            return None

    # ------------------------------------------------------------ GUI 线程接缝
    def _routes_builder(self, query: str, entries: list) -> dict:
        """每轮 recall 的额外路装配器（GUI 线程）：只做纯内存判定，不发网络 / 不碰磁盘。

        第一期只装配 ``pending`` 路（把未了结的约定条目喂进 RRF）；向量 / 图谱 / 摘要
        等需要 SQLite / 网络的路线在后台线程服务于生活回路与建索引，不在 GUI 每轮付费。
        """
        try:
            from .ledger import cat_of
            pending_ids = [
                str(e.get("id", "")) for e in (entries or [])
                if str(e.get("id", "") or "") and (cat_of(e) == "pending" or e.get("due"))
            ]
            routes: dict[str, Any] = {}
            if pending_ids:
                routes["pending"] = pending_ids
            return routes
        except Exception:  # noqa: BLE001 - 装配失败退回空路（recall_fused 退化为 BM25 单路）
            return {}

    def _note_hit_ids(self, hit_ids: list[str]) -> None:
        """命中观察者（GUI 线程）：只把条目 id 并入待复习集合，绝不做磁盘 / 网络。"""
        if not hit_ids:
            return
        with self._lock:
            for entry_id in hit_ids:
                if str(entry_id):
                    self._decay_ids.add(str(entry_id))

    def on_reply(self, reply_text: str) -> None:
        """回复完成（GUI 线程，来自 ``_on_global_chat_finished``）：唤醒后台旁路（去抖）。"""
        with self._lock:
            if self._stop:
                return
            self._reply_due = time.monotonic() + _REPLY_DEBOUNCE_SECONDS
            self._work.notify_all()

    def _schedule_life_tick(self) -> None:
        with self._lock:
            if self._stop:
                return
            self._life_due = True
            self._work.notify_all()

    # ------------------------------------------------------------ 后台服务惰性构造
    def _get_decay(self):
        if self._bg_decay is None:
            from .decay import MemoryDecay
            self._bg_decay = MemoryDecay(self._decay_path, emit=self._emit,
                                         log_fn=lambda m: log.debug(m))
        return self._bg_decay

    def _get_graph(self):
        if self._bg_graph is None:
            from .graph import EntityGraph
            self._bg_graph = EntityGraph(self._graph_path)
        return self._bg_graph

    def _get_vectors(self):
        if self._bg_vectors is None:
            from .vectors import VectorIndex, VectorStore
            store = VectorStore(self._vectors_path)
            self._bg_vectors = VectorIndex(store, self._embedder, log_fn=lambda m: log.debug(m))
        return self._bg_vectors

    def _get_archiver(self):
        if self._bg_archiver is None:
            from .archive import ChatArchiver
            self._bg_archiver = ChatArchiver(self._config_dir, self._instance_id, emit=self._emit)
        return self._bg_archiver

    def _get_distiller(self):
        if self._bg_distiller is None:
            from .distill import ChunkDistiller
            # 未开 ``distill_enabled`` 时 ``complete=None`` → 只本地切块、不发网络（默认零成本）。
            complete = self._complete if self._distill_wanted() else None
            self._bg_distiller = ChunkDistiller(
                self._config_dir, self._instance_id,
                archiver=self._get_archiver(), complete=complete, emit=self._emit)
        return self._bg_distiller

    def _get_emotion(self):
        if self._bg_emotion is None:
            from .emotion import PersonaEmotion
            self._bg_emotion = PersonaEmotion(
                self._emotion_path, mode=self._emotion_mode(), complete=self._complete,
                emit=self._emit, log_fn=lambda m: log.debug(m))
        return self._bg_emotion

    def _get_life(self):
        if self._bg_life is None:
            from .life_loop import LifeLoop, due_promise_groups
            data = self._brain_data()
            options = {
                "recall_per_day": data.get("recall_per_day", 2),
                "cooldown_days": data.get("cooldown_days", 7),
                "quiet": data.get("quiet_hours", [3, 8]),
                "promise_enabled": bool(data.get("life_loop_enabled", True)),
            }

            def _promise_source(t: float) -> list[dict]:
                return due_promise_groups(self._memory().load(), now_ms=t)

            def _recall_pool(t: float) -> list[dict]:
                from .decay import ltm_meta
                out: list[dict] = []
                for entry in self._memory().load():
                    eid = str(entry.get("id", "") or "")
                    if not eid:
                        continue
                    out.append({
                        "cand_id": eid, "text": str(entry.get("text", "") or ""),
                        "salience": 0.6, "source": "ltm",
                        "created_at": _entry_created_ms(entry),
                        "meta": ltm_meta(entry),
                    })
                return out

            # LifeLoop 以 ``is_quiet_cb(ms)``（带时间戳参数）调用免打扰探针；本编排器的
            # ``self._is_quiet`` 是桌宠注入的 0 参谓词，这里包一层丢弃时间戳参数。
            quiet_probe = self._is_quiet
            is_quiet_cb = (lambda _ms: bool(quiet_probe())) if quiet_probe is not None else None
            self._bg_life = LifeLoop(
                self._life_path, options=options, promise_source=_promise_source,
                recall_pool=_recall_pool, decay=self._get_decay(),
                is_quiet=is_quiet_cb,
                deliver=lambda key, text: self._bridge.post_line(text),
                emit=self._emit, log_fn=lambda m: log.debug(m))
        return self._bg_life

    # ------------------------------------------------------------ 后台主循环
    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._stop and not self._ready_locked():
                    self._work.wait(30.0)
                if self._stop:
                    return
                do_reply = self._reply_due is not None and time.monotonic() >= self._reply_due
                if do_reply:
                    self._reply_due = None
                do_life = self._life_due
                self._life_due = False
                decay_ids = self._decay_ids
                self._decay_ids = set()
            if decay_ids:
                self._safe(self._drain_decay, decay_ids)
            if do_reply:
                self._safe(self._process_reply)
            if do_life:
                self._safe(self._process_life)

    def _ready_locked(self) -> bool:
        # 持有 self._lock 时调用。
        if self._decay_ids:
            return True
        if self._life_due:
            return True
        return self._reply_due is not None and time.monotonic() >= self._reply_due

    def _safe(self, fn: Callable[..., Any], *args: Any) -> None:
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 - 任一后台旁路失败都不得掀翻 worker
            log.debug("记忆脑后台任务失败（已忽略）：%s", getattr(fn, "__name__", fn),
                      exc_info=True)

    def _process_reply(self) -> None:
        cid = str(self._current_character() or "")
        if not cid:
            return
        # ① 存档本地对话（永久只读原料）。
        try:
            self._get_archiver().archive_character(cid)
        except Exception:  # noqa: BLE001
            log.debug("记忆脑存档失败", exc_info=True)
        # ② 话题切块 + 提炼（有 complete 才发请求，否则仅切块）。
        try:
            self._get_distiller().distill_character(cid)
        except Exception:  # noqa: BLE001
            log.debug("记忆脑提炼失败", exc_info=True)
        # ③ 图谱建索引（本地读 chunks，无网络；向量路留待有消费方时再接）。
        try:
            self._index_material(cid)
        except Exception:  # noqa: BLE001
            log.debug("记忆脑索引失败", exc_info=True)
        # ④ 情绪判读（模式 off 时 appraise 自身 no-op，不发网络）。
        try:
            mode = self._emotion_mode()
            if mode != "off":
                last_user = self._last_user_text()
                if last_user:
                    self._get_emotion().appraise(last_user, key=f"char:{cid}", directed=False)
        except Exception:  # noqa: BLE001
            log.debug("记忆脑情绪判读失败", exc_info=True)

    def _index_material(self, cid: str) -> None:
        """把话题块灌进实体图谱（纯本地，不发网络）。

        向量索引本期待不接：当前 GUI 每轮 recall 只装配 ``pending`` 路，没有已接线的
        消费方去查语义路，提前建向量只会白付 embedding 网络成本。配置了 embedding
        也不在这里自动开启。将来把向量路接入 ``_routes_builder`` 时再补建索引。
        """
        chunks = self._get_distiller()._load_store(cid).get("chunks") or {}
        if chunks:
            from .graph import build_from_chunks
            build_from_chunks(self._get_graph(), chunks)

    def _last_user_text(self) -> str:
        try:
            records = self._get_archiver().iter_records(str(self._current_character() or ""))
        except Exception:  # noqa: BLE001
            return ""
        for rec in reversed(records or []):
            if str(rec.get("role", "")) == "user":
                return str(rec.get("text", "") or "")
        return ""

    def _drain_decay(self, ids: set[str]) -> None:
        decay = self._get_decay()
        from .decay import ltm_meta
        entries = {str(e.get("id", "")): e for e in self._memory().load()}
        for entry_id in ids:
            entry = entries.get(entry_id)
            if entry is None:
                continue
            try:
                decay.review(entry_id, ltm_meta(entry), "good")
            except Exception:  # noqa: BLE001 - 单条复习失败只跳过这条
                continue

    def _process_life(self) -> None:
        if not self._life_enabled():
            return
        life = self._get_life()
        t = _now_ms()
        try:
            life.tick(t)
        except Exception:  # noqa: BLE001
            log.debug("生活回路 tick 失败", exc_info=True)

    # ------------------------------------------------------------ 收口
    def close(self) -> None:
        try:
            self._bridge.stop_life()
        except Exception:  # noqa: BLE001
            pass
        try:
            from ..chat import memory_recall
            memory_recall.set_routes_builder(None)
            memory_recall.set_hit_observer(None)
        except Exception:  # noqa: BLE001
            pass
        with self._lock:
            self._stop = True
            self._work.notify_all()
        try:
            self._thread.join(timeout=_WORKER_JOIN_TIMEOUT)
        except Exception:  # noqa: BLE001
            pass
        for handle in (self._bg_vectors, self._bg_graph):
            try:
                if handle is not None:
                    closer = getattr(handle, "close", None)
                    if callable(closer):
                        closer()
            except Exception:  # noqa: BLE001
                pass


def _entry_created_ms(entry: dict) -> float:
    raw = entry.get("created_at") or entry.get("updated_at")
    try:
        return datetime.fromisoformat(str(raw)).timestamp() * 1000.0
    except (TypeError, ValueError):
        return _now_ms()


# ---------------------------------------------------------------- 进程级单例
_runtime: BrainRuntime | None = None
_runtime_lock = threading.Lock()


def get_runtime(**kwargs) -> BrainRuntime:
    """返回进程级 ``BrainRuntime``（首次调用构造；调用方必须先过 ``is_active`` 门）。"""
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = BrainRuntime(**kwargs)
        return _runtime


def reset_runtime_for_tests() -> None:
    """测试专用：收口并解除单例，让下一个用例重新构造。"""
    global _runtime
    with _runtime_lock:
        if _runtime is not None:
            try:
                _runtime.close()
            except Exception:  # noqa: BLE001
                pass
        _runtime = None
