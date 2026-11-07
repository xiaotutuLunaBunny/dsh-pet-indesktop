# -*- coding: utf-8 -*-
"""记忆代谢治理（FSRS-5 遗忘曲线）——逐式平移源 ``src/memory-decay.js``。

给每条记忆单元（账本条目 ``ltm:`` / 存档消息 ``msg:`` / 日记 ``diary:``）算**牢固度
S / 难度 D / 可提取度 R**。没人提就按 FSRS-5 曲线往下淡；被想起一次（``good`` = 顺利、
``hard`` = 费劲）就把 R 拉回 1、并把 S 拉长。淡过冻结线（默认 ``R < 0.5``）算**冻结**：
不再自己冒出来、注入也不带——但原话永远不删，工具查到一次即解冻（复习一条即 R=1）。

与现有 ``pet/chat/memory_recall.py`` 的艾宾浩斯衰减（``0.5**(age/14)``）并存关系：本模块
是**可插拔的替代实现**，桌宠侧的接线（``decay`` 改调、命中调 ``review``）与总线上报都归
Phase 5 门控后再启用——``memory_brain`` 未注册前，检索默认行为逐字节不变。

设计约束（逐条对齐源规格）：

- 纯计算函数无依赖、可单独加载与单测（固定 clock 断言 S/R 演进，不靠墙钟）；
- 单元用 ID 记账，状态文件里**只有 ID 和数字，绝不落原文**；
- 没有复习记录的单元**不写盘**：R 由起点参数（meta）现算，第一次被想起才落一条记录；
- 所有公开方法自己兜异常，出错只告警 / 返回 ``None`` / ``False``，绝不抛回调用方；
- 状态文件原子写（临时文件 + ``os.replace``）、``mode 0600``、三层锁（照抄存档/记忆纪律），
  坏了当空状态、不拦住启动。
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QLockFile

from ..proactive.memory import (
    DEFAULT_LOCK_TIMEOUT_MS,
    _io_lock_for,
    _lock_for,
    lock_path_for,
)
from .ledger import cat_of, is_core

log = logging.getLogger(__name__)

DAY_MS = 86_400_000
HOUR_MS = 3_600_000

# ---------------------------------------------------------------- FSRS-5 默认参数（规格 §4）
#: F 取 19/81：``t == S`` 时恰好 ``R == 0.9``。
F = 19 / 81
W6 = 1.4604
W7 = 0.0046
W8 = 1.54575
W9 = 0.1192
W10 = 1.01925
W15 = 0.2315
#: 难度均值回归的目标值（评分「顺利」=4 时的 D0）。
D0_EASY = 7.1949 - math.exp(0.5345 * 3) + 1  # ≈ 3.2245
S_MIN = 0.5
S_MAX = 3650.0

DEFAULT_FREEZE_BELOW = 0.5
DEFAULT_COOLDOWN_MS = HOUR_MS
#: 单元 ID 前缀（与生活回路 / 存档 / 账本同一套键）。
ID_PREFIXES = ("ltm:", "msg:", "diary:")
#: "顺利想起"=自动/更新命中；"费劲想起"=工具查到的。
RATINGS = ("good", "hard")
#: 被视为"已了结"的约定状态（这些 pending 不再豁免淡忘）。
_CLOSED_STATUS = frozenset({"done", "closed", "resolved", "finished"})


def _clamp(x: float, a: float, b: float) -> float:
    if not math.isfinite(x):
        return a
    return max(a, min(b, x))


def _count(v: object) -> int:
    try:
        n = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return math.floor(n) if math.isfinite(n) and n > 0 else 0


def is_valid_unit_id(unit_id: object) -> bool:
    """单元 ID：字符串、1～200 字、三前缀之一。"""
    if not isinstance(unit_id, str):
        return False
    if not (1 <= len(unit_id) <= 200):
        return False
    return any(unit_id.startswith(prefix) for prefix in ID_PREFIXES)


# ---------------------------------------------------------------- 纯计算（逐式平移）
def retrievability(days: float, s: float) -> float:
    """可提取度 R：距上次复习（或创建）``t`` 天的保留概率。``t == S`` 时 ``R == 0.9``。"""
    t = days if math.isfinite(days) and days > 0 else 0.0
    st = s if math.isfinite(s) and s >= S_MIN else S_MIN
    return (1.0 + F * t / st) ** -0.5


def next_stability(s: float, d: float, r: float, rating: str) -> float:
    """想起一次之后的牢固度：``S' = S · (1 + e^W8·(11-D)·S^-W9·(e^(W10·(1-R))-1)·(费劲?W15:1))``。

    ``R == 1`` 时不增长（刚复习完又想起，没有额外收获）。夹到 ``[S_MIN, S_MAX]``。
    """
    st = s if math.isfinite(s) and s > 0 else S_MIN
    dd = _clamp(d, 1, 10) if math.isfinite(d) else 5.5
    rr = _clamp(r, 0, 1) if math.isfinite(r) else 1.0
    gain = (
        math.exp(W8)
        * (11 - dd)
        * st ** -W9
        * (math.exp(W10 * (1 - rr)) - 1)
        * (W15 if rating == "hard" else 1.0)
    )
    return _clamp(st * (1 + gain), S_MIN, S_MAX)


def next_difficulty(d: float, rating: str) -> float:
    """难度更新：评分 G = 费劲 2 / 顺利 3。顺利时 D 基本不动；费劲时 D 变大、以后淡得更快。

    最后向 D0_EASY 轻微回归，夹到 ``[1, 10]``。
    """
    dd = _clamp(d, 1, 10) if math.isfinite(d) else 5.5
    g = 2 if rating == "hard" else 3
    d1 = dd - (W6 * (g - 3) * (10 - dd)) / 9
    d2 = W7 * D0_EASY + (1 - W7) * d1
    return _clamp(d2, 1, 10)


def initial_stability(meta: dict | None) -> float:
    """起点牢固度 S0（天）：账本按类别、消息按显著度与情绪强度、日记 7。"""
    kind = (meta or {}).get("kind")
    if kind == "ltm":
        cat = (meta or {}).get("cat")
        if cat in ("pending", "event"):
            s = 14.0
        elif cat in ("note",):
            s = 3.0
        else:  # fact / trait / 未知
            s = 7.0
        return s * 1.5 if (meta or {}).get("owner") else s
    if kind == "msg":
        salience = (meta or {}).get("salience")
        intensity = (meta or {}).get("intensity")
        salience = float(salience) if isinstance(salience, (int, float)) else 0.3
        intensity = float(intensity) if isinstance(intensity, (int, float)) else 0.0
        return 3.0 + 27.0 * _clamp(0.7 * salience + 0.3 * intensity, 0, 1)
    return 7.0  # diary / 未知


def initial_difficulty(meta: dict | None) -> float:
    """起点难度 D0：日记 5；账本 / 消息看亲密度（越亲近越难淡），无关系数据时 5.5。"""
    kind = (meta or {}).get("kind")
    if kind == "diary":
        return 5.0
    if kind in ("ltm", "msg"):
        intimacy = (meta or {}).get("intimacy")
        if isinstance(intimacy, (int, float)) and math.isfinite(intimacy):
            return _clamp(8.0 - float(intimacy) / 15.0, 2, 8)
        return 5.5
    return 5.5


# ---------------------------------------------------------------- meta 构造（不落原文）
def ltm_meta(entry: dict, *, owner: bool = False, intimacy: object = None) -> dict:
    """账本条目 → meta。**不复制 text 或任何其它字段**：meta 会进状态文件的记账路径。

    ``exempt`` = 核心条目，或未了结的约定（``cat == pending`` 且状态非"已了结"）——
    豁免项不因淡忘被自动冻结（规格 M4）。
    """
    cat = cat_of(entry)
    status = str(entry.get("status", "open") or "open").strip().lower()
    pending_open = cat == "pending" and status not in _CLOSED_STATUS
    created = _to_ms(entry.get("created_at") or entry.get("updated_at"))
    return {
        "kind": "ltm",
        "createdAt": created,
        "cat": cat,
        "owner": bool(owner),
        "exempt": bool(is_core(entry)) or pending_open,
        "intimacy": _opt_number(intimacy),
    }


def msg_meta(row: dict, *, salience: object = None, intensity: object = None,
             intimacy: object = None) -> dict:
    """存档行 → meta。salience / intensity 来自情绪判读（Phase 4），没有就走默认。"""
    return {
        "kind": "msg",
        "createdAt": _to_ms(row.get("at")),
        "exempt": False,
        "salience": _opt_number(salience),
        "intensity": _opt_number(intensity),
        "intimacy": _opt_number(intimacy),
    }


def diary_meta(entry: dict) -> dict:
    """日记 → meta。"""
    created = entry.get("t")
    return {
        "kind": "diary",
        "createdAt": float(created) if isinstance(created, (int, float)) else None,
        "exempt": False,
    }


def _opt_number(v: object) -> float | None:
    """数值参数归一：None / 空串 / 非数字都给 None（调用方据此走默认值）。"""
    if v is None or v == "":
        return None
    try:
        n = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _to_ms(value: object) -> float | None:
    """ISO 时间字符串 / 数字毫秒 → 毫秒；解析失败给 None（state 里回退当前时刻）。"""
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return moment.timestamp() * 1000.0


# ---------------------------------------------------------------- 编排 + 持久化
class MemoryDecay:
    """FSRS-5 遗忘曲线的状态机：只认 ID 与数字，状态文件不落原文。"""

    def __init__(
        self,
        state_path,
        *,
        now: Callable[[], float] | None = None,
        freeze_below: float = DEFAULT_FREEZE_BELOW,
        review_cooldown_ms: int = DEFAULT_COOLDOWN_MS,
        lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
        emit: Callable[[str, dict], Any] | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self._path = Path(state_path)
        self._now = now or (lambda: datetime.now().timestamp() * 1000.0)
        self._freeze_below = (
            float(freeze_below)
            if isinstance(freeze_below, (int, float)) and 0 < float(freeze_below) < 1
            else DEFAULT_FREEZE_BELOW)
        self._cooldown = (
            int(review_cooldown_ms)
            if isinstance(review_cooldown_ms, (int, float)) and float(review_cooldown_ms) >= 0
            else DEFAULT_COOLDOWN_MS)
        self._lock_timeout_ms = max(1, int(lock_timeout_ms))
        self._emit = emit
        self._log = log_fn or log.warning
        self._units: dict[str, dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------ 时钟
    def _now_ms(self) -> float:
        try:
            t = float(self._now())
        except (TypeError, ValueError):
            return datetime.now().timestamp() * 1000.0
        return t if math.isfinite(t) else datetime.now().timestamp() * 1000.0

    # ------------------------------------------------------------ 读盘
    def _load(self) -> None:
        io_lock = _io_lock_for(self._path)
        with io_lock:
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return  # 不存在 / 坏 JSON：空状态，不拦住启动
        if not isinstance(raw, dict) or not isinstance(raw.get("units"), dict):
            return
        for unit_id, rec in raw["units"].items():
            if not is_valid_unit_id(unit_id) or not isinstance(rec, dict):
                continue
            # 单条记录坏了只丢这一条：其余照常读回。
            if not all(isinstance(rec.get(k), (int, float)) and math.isfinite(rec[k])
                       for k in ("S", "D", "last")):
                continue
            self._units[unit_id] = {
                "S": float(rec["S"]),
                "D": float(rec["D"]),
                "last": float(rec["last"]),
                "reps": _count(rec.get("reps")),
                "hard": _count(rec.get("hard")),
            }

    # ------------------------------------------------------------ 写盘（原子 + 600 + 跨进程锁）
    def _save(self) -> bool:
        empty = not self._units
        if empty and not self._path.is_file():
            return True  # 没有任何复习记录且本来没文件：不创建（规格 §3）
        wide = _lock_for(self._path)
        qlock = QLockFile(str(lock_path_for(self._path)))
        with wide:
            if not qlock.tryLock(self._lock_timeout_ms):
                self._log("代谢状态跨进程锁超时，本次不落盘（内存更新保留）")
                return False
            try:
                payload = json.dumps({"version": 1, "units": self._units},
                                     ensure_ascii=False, separators=(",", ":"))
                io_lock = _io_lock_for(self._path)
                with io_lock:
                    self._path.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(
                        dir=str(self._path.parent), prefix=self._path.name + ".", suffix=".tmp")
                    tmp_path = Path(tmp_name)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                            handle.write(payload)
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(tmp_path, self._path)
                        try:
                            os.chmod(self._path, 0o600)
                        except OSError:
                            pass
                    finally:
                        tmp_path.unlink(missing_ok=True)
                return True
            except OSError as exc:
                self._log(f"代谢状态写不进去（忽略）：{type(exc).__name__}")
                return False
            finally:
                qlock.unlock()

    # ------------------------------------------------------------ 状态
    def state(self, unit_id: str, meta: dict | None) -> dict | None:
        """算某单元当前的 ``{S, D, R, frozen, exempt, last, reps}``；ID 非法 / 出错返回 None。"""
        try:
            if not is_valid_unit_id(unit_id):
                return None
            rec = self._units.get(unit_id)
            if rec:
                s, d, last, reps = rec["S"], rec["D"], rec["last"], rec["reps"]
            else:
                s = initial_stability(meta)
                d = initial_difficulty(meta)
                created = (meta or {}).get("createdAt")
                last = float(created) if isinstance(created, (int, float)) and math.isfinite(created) else self._now_ms()
                reps = 0
            days = max(0.0, (self._now_ms() - last) / DAY_MS)
            r = retrievability(days, s)
            exempt = bool((meta or {}).get("exempt"))
            return {
                "S": s, "D": d, "R": r,
                "frozen": (not exempt) and r < self._freeze_below,
                "exempt": exempt, "last": last, "reps": reps,
            }
        except Exception as exc:  # noqa: BLE001 - 单单元出错只返回 None，绝不抛回调用方
            self._log(f"算代谢状态 {unit_id} 出错（忽略）：{type(exc).__name__}")
            return None

    def review(self, unit_id: str, meta: dict | None, rating: str) -> dict | bool:
        """想起一次：更新 S/D 并落盘。冷却内重复想起只算一次（返回 False）。

        成功返回复习后的新状态（R=1、不冻结 → 即"查到一次就解冻"）。
        """
        try:
            if rating not in RATINGS:
                return False
            if not is_valid_unit_id(unit_id):
                return False
            rec = self._units.get(unit_id)
            t = self._now_ms()
            # 冷却只看已有复习记录（规格 M2-b）：没记录过的单元第一次想起总是生效。
            if rec and t - rec["last"] < self._cooldown:
                return False
            cur = self.state(unit_id, meta)
            if cur is None:
                return False
            self._units[unit_id] = {
                "S": next_stability(cur["S"], cur["D"], cur["R"], rating),
                "D": next_difficulty(cur["D"], rating),
                "last": t,
                "reps": cur["reps"] + 1,
                "hard": (rec.get("hard", 0) if rec else 0) + (1 if rating == "hard" else 0),
            }
            self._save()
            self._safe_emit("decay.review", {
                "key": None, "nodes": [unit_id],
                "e": {"rating": rating, "reps": cur["reps"] + 1},
            })
            return self.state(unit_id, meta)
        except Exception as exc:  # noqa: BLE001 - 复习出错只返回 False，绝不抛回调用方
            self._log(f"复习代谢单元 {unit_id} 出错（忽略）：{type(exc).__name__}")
            return False

    def drop(self, unit_id: str) -> bool:
        """删除某单元的复习记录（记忆被真删时）；不存在 / 非法返回 False。"""
        try:
            if not is_valid_unit_id(unit_id):
                return False
            if unit_id not in self._units:
                return False
            del self._units[unit_id]
            self._save()
            self._safe_emit("forget", {"key": None, "nodes": [unit_id]})
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"删除代谢单元 {unit_id} 出错（忽略）：{type(exc).__name__}")
            return False

    def snapshot(self) -> dict:
        """脑图 / 报表用的计数（按 kind 分单元数）。"""
        by_kind = {"ltm": 0, "msg": 0, "diary": 0}
        ids = list(self._units)
        for unit_id in ids:
            for kind in by_kind:
                if unit_id.startswith(f"{kind}:"):
                    by_kind[kind] += 1
                    break
        return {"units": len(ids), "byKind": by_kind, "freezeBelow": self._freeze_below}

    def _safe_emit(self, event_type: str, payload: dict) -> None:
        if self._emit is None:
            return
        try:
            self._emit(event_type, payload)
        except Exception as exc:  # noqa: BLE001 - 旁路上报绝不抛回主逻辑
            self._log(f"代谢事件上报失败（已忽略）：{type(exc).__name__}")


__all__ = [
    "MemoryDecay",
    "diary_meta",
    "initial_difficulty",
    "initial_stability",
    "is_valid_unit_id",
    "ltm_meta",
    "msg_meta",
    "next_difficulty",
    "next_stability",
    "retrievability",
]
