# -*- coding: utf-8 -*-
"""记忆脑图的事件总线（只读旁路）——对齐源 ``src/brain-feed.js``。

这条通道是**只读**的旁路：桌宠每用到一个记忆模块，就 ``emit`` 一个事件。为了让
主路径零影响，纪律与源项目一致：

- ``emit`` 同步、不抛、不 await；挂点自己出错只告警一次；
- 没有脑图窗口连着时不组装原文（``payload['data']`` 可以是函数，只有
  ``active()`` 为真时才调用）；
- 原文只在内存（环形缓冲 + 实时订阅者）；**落盘的轨迹只有编号和数字**，写入前
  过显式白名单（:func:`filter_trace_record`，测试直接测它）。删存档时自然删不到
  原文副本——因为根本没有副本。

与源项目的差异（本项目是桌面 Qt 应用，没有 HTTP/SSE）：

- 实时投递不走 SSE，而是把事件交给一个由 :mod:`pet.brain.bus` 注册的
  ``sink``（Qt queued 信号）；``active()`` 由"有没有连着窗口"决定；
- 会话 key 放宽到标识符（见 :data:`pet.brain.constants.KEY_RE`）。

本模块禁止 import Qt。
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .constants import (
    BUFFER_SIZE,
    EVENT_TYPES,
    KEY_RE,
    NODE_RE,
    ORIGINS,
    REGION_IDS,
    RETENTION_DAYS,
    is_valid_event_type,
    region_for,
)

DAY_MS = 86400000.0

#: 数值字段白名单（只落这些数字键，对齐源 ``N_KEYS``）。
_N_KEYS = frozenset({
    "ms", "items", "chars", "added", "total", "remainingSlots", "score",
    "tau", "intensity", "salience", "R0", "R1", "S0", "S1", "rank",
})
#: 枚举字段白名单（只落这些枚举/布尔键，对齐源 ``E_KEYS``）。
_E_KEYS = frozenset({
    "src", "semantic", "rating", "kind", "reason", "dir", "source", "inject",
    "pass", "status", "tool", "recall", "suggest",
})
_ENUM_RE_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789._-")


def clean_nodes(nodes: Any) -> list[str]:
    """编号列表：只留合法编号、去重、≤ 50 个（对齐源 ``cleanNodes``）。"""
    out: list[str] = []
    if not isinstance(nodes, (list, tuple)):
        return out
    for raw in nodes:
        if not isinstance(raw, str) or not NODE_RE.match(raw) or raw in out:
            continue
        out.append(raw)
        if len(out) >= 50:
            break
    return out


def _valid_enum(value: Any) -> bool:
    if not isinstance(value, str) or not (1 <= len(value) <= 32):
        return False
    return all(ch in _ENUM_RE_CHARS for ch in value)


def filter_trace_record(rec: Any) -> dict | None:
    """轨迹行的显式白名单过滤（对齐源 ``filterTraceRecord``）。

    不合规的字段一律丢掉；顶层缺 ``id`` / ``at`` / ``type`` 必需项时整行丢掉
    （返回 None）。``msg.in`` / ``msg.out`` 不写轨迹（回放直接读存档），这里也
    返回 None。
    """
    if not isinstance(rec, dict):
        return None
    if not isinstance(rec.get("id"), int) or not isinstance(rec.get("at"), int):
        return None
    etype = rec.get("type")
    if not isinstance(etype, str) or not is_valid_event_type(etype):
        return None
    if etype in ("msg.in", "msg.out"):
        return None
    out: dict[str, Any] = {"id": rec["id"], "at": rec["at"], "type": etype}
    key = rec.get("key")
    out["key"] = key if isinstance(key, str) and KEY_RE.match(key) else None
    if rec.get("origin") in ORIGINS:
        out["origin"] = rec["origin"]
    out["nodes"] = clean_nodes(rec.get("nodes"))
    n_raw = rec.get("n")
    if isinstance(n_raw, dict):
        n: dict[str, Any] = {}
        for name, value in n_raw.items():
            if name not in _N_KEYS:
                continue
            if name == "rank":
                if (isinstance(value, (list, tuple)) and len(value) <= 50
                        and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                and x == x for x in value)):
                    n["rank"] = list(value)
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value:
                n[name] = value
        if n:
            out["n"] = n
    e_raw = rec.get("e")
    if isinstance(e_raw, dict):
        e: dict[str, Any] = {}
        for name, value in e_raw.items():
            if name not in _E_KEYS:
                continue
            if isinstance(value, bool) or _valid_enum(value):
                e[name] = value
        if e:
            out["e"] = e
    if isinstance(rec.get("shadow"), bool):
        out["shadow"] = rec["shadow"]
    return out


def local_day(ts_ms: float) -> str:
    """本地日期 YYYY-MM-DD（对齐源 ``localDay``）。"""
    d = datetime.fromtimestamp(ts_ms / 1000.0)
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d}"


def _shift_day(ts_ms: float, delta: int) -> str:
    d = datetime.fromtimestamp(ts_ms / 1000.0)
    return local_day(time.mktime((d.year, d.month, d.day + delta, 0, 0, 0, 0, 0, -1)) * 1000.0)


def _clip_chars(text: str, limit: int) -> str:
    chars = list(str(text or ""))
    return "".join(chars[:limit]) if len(chars) > limit else "".join(chars)


def _clip_data(value: Any, redact: Callable[[str], Any], depth: int = 0) -> Any:
    """面板载荷：字符串截到 300 字并去令牌；深度与数组长度有上限（对齐源
    ``clipData``）。返回 ``_DROP`` 表示该键应被剔除。"""
    if isinstance(value, str):
        text = value
        try:
            text = str(redact(text))
        except Exception:  # noqa: BLE001 - redact 只是纵深防御，出错用原样
            pass
        return _clip_chars(text, 300)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return None if value != value else value  # NaN → None
    if value is _DROP or isinstance(value, (bytes, bytearray)):
        return _DROP
    if depth > 5:
        return None
    if isinstance(value, (list, tuple)):
        mapped = [_clip_data(v, redact, depth + 1) for v in list(value)[:100]]
        return [None if m is _DROP else m for m in mapped]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            clipped = _clip_data(v, redact, depth + 1)
            if clipped is not _DROP:
                out[str(k)] = clipped
        return out
    return _DROP


class _Drop:
    pass


_DROP = _Drop()


class BrainFeed:
    """只读事件总线。纯 stdlib、无 Qt；线程安全。

    参数（都可注入，便于测试）：
    - ``state_dir``：落轨迹的根目录（``state_dir/brain/trace/<date>.jsonl``）；
      None = 不落盘（仅内存）。
    - ``is_active``：本次运行是否允许发事件（功能门控 / 开关）；返回 False 时
      ``emit`` 直接返回 None、不写轨迹。
    - ``has_viewer``：有没有连着脑图窗口——决定 ``active()``（是否组装原文）。
    - ``redact``：写原文进内存/投递前对字符串做脱敏（纵深防御）。
    - ``sink``：实时投递回调（由 bus 注册）；只有 ``active()`` 为真时被调用。
    """

    def __init__(
        self,
        *,
        state_dir: Path | str | None = None,
        is_active: Callable[[], bool] = lambda: True,
        has_viewer: Callable[[], bool] = lambda: True,
        redact: Callable[[str], Any] = lambda s: s,
        now: Callable[[], float] = None,
        buffer_size: int = BUFFER_SIZE,
        retention_days: int = RETENTION_DAYS,
        log: Callable[[str], None] = lambda msg: None,
    ) -> None:
        self._is_active = is_active
        self._has_viewer = has_viewer
        self._redact = redact
        self._now = now if callable(now) else (lambda: time.time() * 1000.0)
        self._buffer_size = max(1, int(buffer_size))
        self._retention_days = max(1, int(retention_days))
        self._log = log
        self._trace_dir = Path(state_dir) / "brain" / "trace" if state_dir else None
        self._sink: Callable[[dict], None] | None = None
        self._lock = threading.Lock()
        self._seq = 0
        self._buffer: list[dict] = []
        # 今天各脑区事件数（快照用）；启动时从今天的轨迹补一次。
        self._counts_day = ""
        self._counts: dict[str, int] = {}
        self._warned: set[str] = set()

    # ------------------------------------------------------------ 装配
    def set_sink(self, sink: Callable[[dict], None] | None) -> None:
        """注册/注销实时投递回调（由 :mod:`pet.brain.bus` 调用）。"""
        with self._lock:
            self._sink = sink

    def _enabled(self) -> bool:
        try:
            return self._is_active() is not False
        except Exception:  # noqa: BLE001 - 门控读失败按关闭处理
            return False

    def active(self) -> bool:
        """是否有连着窗口且开关允许——决定是否组装/投递原文。"""
        try:
            return self._enabled() and bool(self._has_viewer())
        except Exception:  # noqa: BLE001
            return False

    def _warn_once(self, tag: str, error: BaseException) -> None:
        if tag in self._warned:
            return
        self._warned.add(tag)
        try:
            # 只写类别：错误信息可能带路径，但绝不带原文（原文从不进这条路径）。
            self._log(f"[brain] {tag}失败（只提示一次）：{type(error).__name__}")
        except Exception:  # noqa: BLE001 - 日志也坏了就算了
            pass

    def _now_ms(self) -> float:
        try:
            value = float(self._now())
            return value if value == value else (time.time() * 1000.0)
        except Exception:  # noqa: BLE001
            return time.time() * 1000.0

    # ------------------------------------------------------------ 计数
    def _bump(self, region: str, at_ms: float) -> None:
        day = local_day(at_ms)
        if day != self._counts_day:
            self._counts_day = day
            self._counts = {}
        self._counts[region] = self._counts.get(region, 0) + 1

    def region_counts(self) -> dict[str, int]:
        """今天各脑区事件数（快照用）；未知脑区补 0。"""
        today = local_day(self._now_ms())
        with self._lock:
            if today != self._counts_day:
                self._counts_day = today
                self._counts = {}
            return {rid: self._counts.get(rid, 0) for rid in REGION_IDS}

    def load_today_counts(self) -> None:
        """启动时从今天的轨迹补一次各脑区计数（``msg.*`` 不写轨迹，只数其它）。"""
        try:
            at = self._now_ms()
            with self._lock:
                self._counts_day = local_day(at)
                self._counts = {}
            if not self._trace_dir:
                return
            path = self._trace_dir / f"{self._counts_day}.jsonl"
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                return
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict) or not is_valid_event_type(rec.get("type")):
                    continue
                region = region_for(rec["type"], (rec.get("e") or {}).get("tool"))
                with self._lock:
                    self._counts[region] = self._counts.get(region, 0) + 1
        except Exception as error:  # noqa: BLE001
            self._warn_once("读今天的轨迹计数", error)

    # ------------------------------------------------------------ 轨迹落盘
    def _write_trace(self, rec: dict) -> None:
        if not self._trace_dir:
            return
        clean = filter_trace_record(rec)
        if clean is None:
            return
        try:
            self._trace_dir.mkdir(parents=True, exist_ok=True)
            line = json.dumps(clean, ensure_ascii=False) + "\n"
            path = self._trace_dir / f"{local_day(clean['at'])}.jsonl"
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception as error:  # noqa: BLE001
            self._warn_once("写轨迹", error)

    def cleanup_trace(self) -> int:
        """删掉更早的轨迹：只留今天和往前 ``retention_days-1`` 天。"""
        if not self._trace_dir:
            return 0
        removed = 0
        try:
            oldest = _shift_day(self._now_ms(), -(self._retention_days - 1))
            try:
                names = list(self._trace_dir.iterdir())
            except OSError:
                return 0
            for entry in names:
                name = entry.name
                if len(name) != len("0000-00-00.jsonl") or not name.endswith(".jsonl"):
                    continue
                day = name[: len("0000-00-00")]
                if day >= oldest:
                    continue
                try:
                    entry.unlink()
                    removed += 1
                except OSError as error:
                    self._warn_once("清理轨迹", error)
        except Exception as error:  # noqa: BLE001
            self._warn_once("清理轨迹", error)
        return removed

    # ------------------------------------------------------------ 发事件
    def emit(self, event_type: str, payload: dict | None = None) -> int | None:
        """发一个事件。返回事件 id；关着 / 非法类型 / 出错返回 None。绝不抛。

        ``payload`` 键：``key`` / ``origin`` / ``nodes`` / ``n`` / ``e`` /
        ``shadow`` / ``tool`` / ``data``（``data`` 可以是函数，只有连着窗口时才调用）。
        """
        try:
            if not self._enabled():
                return None
            if not is_valid_event_type(event_type):
                return None
            data_payload = payload if isinstance(payload, dict) else {}
            at_ms = self._now_ms()
            at = int(round(at_ms))
            key = data_payload.get("key")
            if not (isinstance(key, str) and KEY_RE.match(key)):
                key = None
            origin = data_payload.get("origin")
            if origin not in ORIGINS:
                origin = "bridge"
            nodes = clean_nodes(data_payload.get("nodes"))
            tool_name = str(data_payload.get("tool") or "") if event_type == "tool" else None
            region = region_for(event_type, tool_name)
            shadow = data_payload.get("shadow") is True
            with self._lock:
                self._seq += 1
                ident = self._seq
            self._write_trace({
                "id": ident, "at": at, "type": event_type, "key": key,
                "origin": origin, "nodes": nodes, "n": data_payload.get("n"),
                "e": data_payload.get("e"), **({"shadow": True} if shadow else {}),
            })
            with self._lock:
                self._bump(region, at_ms)
            if not self.active():
                return ident
            # 只有连着窗口时才组装原文（redact 后、截断到 300 字/深度上限）。
            raw_data = data_payload.get("data")
            try:
                resolved = raw_data() if callable(raw_data) else raw_data
                clipped = _clip_data(resolved if resolved is not None else {}, self._redact)
                data = clipped if isinstance(clipped, dict) else {}
            except Exception as error:  # noqa: BLE001
                self._warn_once(f"组装 {event_type} 载荷", error)
                data = {}
            event = {
                "id": ident, "at": at, "type": event_type, "key": key,
                "origin": origin, "region": region, "nodes": nodes, "data": data,
            }
            if shadow:
                event["shadow"] = True
            sink = None
            with self._lock:
                self._buffer.append(event)
                while len(self._buffer) > self._buffer_size:
                    self._buffer.pop(0)
                sink = self._sink
            if sink is not None:
                try:
                    sink(dict(event))
                except Exception as error:  # noqa: BLE001 - 投递出错只告警
                    self._warn_once("投递事件", error)
            return ident
        except Exception as error:  # noqa: BLE001 - 发事件绝不抛给主路径
            self._warn_once("发事件", error)
            return None

    # ------------------------------------------------------------ 缓冲 / 删除跟随
    def buffered_events(self, since_id: int | None = None, key: str | None = None) -> list[dict]:
        """取缓冲事件（对齐源 ``bufferedEvents`` + SSE 的 ``lastEventId`` 补发）。"""
        with self._lock:
            snapshot = list(self._buffer)
        if since_id is not None:
            snapshot = [ev for ev in snapshot if ev["id"] > int(since_id)]
        if key:
            snapshot = [ev for ev in snapshot if ev.get("key") in (None, key)]
        return snapshot

    def drop(self, nodes: Any = None, key: str | None = None, reload: bool = False) -> None:
        """删除跟随：从环形缓冲删掉含这些编号的事件；``reload`` 且给了 key 时，
        该会话的 ``msg.*`` / ``search`` / ``persona.appraisal`` 全删（对齐源
        ``drop``）。再通知 sink 一次 drop（sink 未注册则忽略）。"""
        try:
            ids = set(clean_nodes(nodes))
            valid_key = key if isinstance(key, str) and KEY_RE.match(key) else None
            reload_types = {"msg.in", "msg.out", "search", "persona.appraisal"}
            with self._lock:
                kept: list[dict] = []
                for ev in self._buffer:
                    hit = any(node in ids for node in ev.get("nodes", []))
                    wipe = reload and valid_key and ev.get("key") == valid_key and ev.get("type") in reload_types
                    if hit or wipe:
                        continue
                    kept.append(ev)
                self._buffer = kept
                sink = self._sink
            if sink is not None:
                sink({"drop": True, "nodes": list(ids), "key": valid_key, "reload": bool(reload)})
        except Exception as error:  # noqa: BLE001
            self._warn_once("删除跟随", error)

    def last_id(self) -> int:
        with self._lock:
            return self._seq

    def close(self) -> None:
        self.set_sink(None)


__all__ = [
    "BrainFeed",
    "EVENT_TYPES",
    "clean_nodes",
    "filter_trace_record",
    "local_day",
]
