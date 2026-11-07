# -*- coding: utf-8 -*-
"""生活回路：到期约定主动提醒 + "忽然想起"旧事——逐式平移源 ``src/life-loop.js`` 的
限频 / 冷却 / 安静时段 / 遗忘曲线加权骨架。

桌宠的"自己的生活"：低频唤醒时脑子里会冒出旧事、答应过的事会自己想起来。本模块只做
**调度与限频决策**，是一个可注入时钟 / 随机源 / 数据源的**纯编排类**——

- **不起 QTimer**：低频定时回路的构造 / 停止由 Phase 5 门控（``memory_brain`` 激活时
  才起、关闭时停），本模块只在被调用 ``tick`` / ``compose_own_life`` 时算一次；
- **数据源注入**：到期约定（``promise_source``）与忽然想起素材池（``recall_pool``）都是
  可调用，Phase 5 从本地主人对话 / 公开账本 / 自己日记里拼；素材原文只进内存返回值，
  状态文件只留编号 + 来源 + 一条 ≤20 字预览；
- **遗忘曲线可选接入**：传入 :class:`pet.brain.decay.MemoryDecay` 时，已淡忘（``frozen``）
  的素材不进池、按"快忘了的程度"加权（越快忘越易冒出）、抽中后记一次"顺利想起"
  （``review(..., "good")``）解冻回满；不传则退回按陈旧度加权；
- **安静时段**：``quiet`` 时间区间（默认不合法回退 3:00–8:00）内不投递到期提醒；另留
  ``is_quiet`` 钩子，Phase 5 可把项目的 :class:`pet.quiet_mode.QuietState` 免打扰接进来。

限频口径（逐条对齐规格 §6）：每次唤醒最多 1 条忽然想起、每活动日最多 ``recall_per_day``
条、同一条 ``cooldown_days`` 天内不重复；到期提醒每人每天 ≤1、全局每天 ≤ ``max_per_day``。
所有公开方法自己兜异常，出错只告警 / 返回空值，绝不抛回调用方；状态文件原子写 + ``0600``
+ 三层锁（照抄 :mod:`pet.brain.decay` 纪律），坏了当空状态。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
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
from .ledger import cat_of, due_state, is_archived, person_of

log = logging.getLogger(__name__)

MINUTE_MS = 60_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000
HISTORY_MAX = 30

#: 默认限频 / 冷却 / 安静时段（对齐源 ``options`` 缺省）。
DEFAULT_OPTIONS: dict[str, Any] = {
    "recall_per_day": 2,
    "cooldown_days": 7,
    "quiet": (3, 8),
    "promise_enabled": True,
    "promise_at": "10:00",
    "promise_max_per_day": 5,
}


def _clamp(x: float, a: float, b: float) -> float:
    if not math.isfinite(x):
        return a
    return max(a, min(b, x))


def _day_key(ms: float) -> str:
    moment = datetime.fromtimestamp(ms / 1000.0)
    return f"{moment.year}-{moment.month:02d}-{moment.day:02d}"


def _mmdd(ms: float) -> str:
    moment = datetime.fromtimestamp(ms / 1000.0)
    return f"{moment.month:02d}-{moment.day:02d}"


def _hhmm(ms: float) -> str:
    moment = datetime.fromtimestamp(ms / 1000.0)
    return f"{moment.hour:02d}:{moment.minute:02d}"


def _valid_hhmm(value: object) -> bool:
    return bool(re.fullmatch(r"\d{2}:\d{2}", str(value or "")))


def _normalize_quiet(raw: object) -> tuple[int, int]:
    """活动日安静区间只支持 ``from < to``，不合法回退 3:00–8:00（对齐源 ``normalizeQuiet``）。"""
    try:
        frm, to = int(raw[0]), int(raw[1])  # type: ignore[index]
    except (TypeError, ValueError, IndexError, KeyError):
        return (3, 8)
    if 0 <= frm < to <= 24:
        return (frm, to)
    return (3, 8)


def _clip(text: object, n: int) -> str:
    return "".join(list(str(text or ""))[:n])


# ---------------------------------------------------------------- 账本 → 到期约定（Phase 5 数据源之一）
def due_promise_groups(entries: list[dict], *, now_ms: float,
                       visible_to: Callable[[dict], bool] | None = None) -> list[dict]:
    """把账本条目里**今天到期、仍未了结**的 ``pending`` 按归属人分组。

    供 Phase 5 作为 ``promise_source`` 传入（也可单测）。到期判定用
    :func:`pet.brain.ledger.due_state`；``by`` 缺省按"约定"。
    """
    now_dt = datetime.fromtimestamp(now_ms / 1000.0)
    groups: dict[str, dict] = {}
    for entry in entries or []:
        if cat_of(entry) != "pending" or is_archived(entry):
            continue
        if str(entry.get("status", "open") or "open").strip().lower() in ("done", "closed", "resolved", "finished"):
            continue
        if due_state(entry, now_dt) != "due":
            continue
        if visible_to is not None and not visible_to(entry):
            continue
        person = person_of(entry)
        group = groups.setdefault(person, {"user_id": person, "items": []})
        group["items"].append({
            "id": str(entry.get("id") or ""),
            "text": str(entry.get("text") or ""),
            "by": str(entry.get("by") or ""),
        })
    return list(groups.values())


class LifeLoop:
    """生活回路的调度与限频核心（不起线程 / 不起定时器）。"""

    def __init__(self, state_path, *,
                 now: Callable[[], float] | None = None,
                 rng: Callable[[], float] | None = None,
                 options: dict | None = None,
                 promise_source: Callable[[float], list[dict]] | None = None,
                 recall_pool: Callable[[float], list[dict]] | None = None,
                 deliver: Callable[[str, str], Any] | None = None,
                 is_quiet: Callable[[float], bool] | None = None,
                 decay: Any | None = None,
                 owner_key: str = "char:owner",
                 lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
                 emit: Callable[[str, dict], Any] | None = None,
                 log_fn: Callable[[str], None] | None = None) -> None:
        self._path = Path(state_path)
        self._now = now or (lambda: datetime.now().timestamp() * 1000.0)
        self._rng = rng or (lambda: (datetime.now().microsecond % 1000) / 1000.0)
        opts = {**DEFAULT_OPTIONS, **(options or {})}
        self._recall_per_day = max(0, int(_num(opts["recall_per_day"], 2)))
        self._cooldown_days = max(0, int(_num(opts["cooldown_days"], 7)))
        self._quiet = _normalize_quiet(opts.get("quiet"))
        self._promise_enabled = bool(opts.get("promise_enabled", True))
        self._promise_at = str(opts.get("promise_at", "10:00"))
        if not _valid_hhmm(self._promise_at):
            self._promise_at = "10:00"
        self._promise_max = max(0, int(_num(opts["promise_max_per_day"], 5)))
        self._promise_source = promise_source
        self._recall_pool = recall_pool
        self._deliver = deliver
        self._is_quiet_cb = is_quiet
        self._decay = decay
        self._owner_key = owner_key
        self._lock_timeout_ms = max(1, int(lock_timeout_ms))
        self._emit = emit
        self._log = log_fn or log.warning
        self._state = self._empty_state()
        self._load()

    # ------------------------------------------------------------ 时钟
    def _now_ms(self) -> float:
        try:
            t = float(self._now())
        except (TypeError, ValueError):
            t = datetime.now().timestamp() * 1000.0
        return t if math.isfinite(t) else datetime.now().timestamp() * 1000.0

    @staticmethod
    def _empty_state() -> dict:
        return {"recall": {}, "recall_day": "", "recall_today": 0,
                "promise_wakes": {"day": "", "users": []}, "history": []}

    # ------------------------------------------------------------ 安静时段
    def _in_quiet(self, ms: float) -> bool:
        if self._is_quiet_cb is not None:
            try:
                if self._is_quiet_cb(ms):
                    return True
            except Exception as exc:  # noqa: BLE001 - 免打扰查询出错不因它拦住投递判定，继续走时间区间
                self._log(f"免打扰查询失败（忽略）：{type(exc).__name__}")
        hour = datetime.fromtimestamp(ms / 1000.0).hour
        return self._quiet[0] <= hour < self._quiet[1]

    def _activity_day(self, ms: float) -> str:
        """活动日：``00:00～quiet[0]:00`` 归前一天（对齐源 ``activityDay``）。"""
        return _day_key(ms - self._quiet[0] * HOUR_MS)

    # ------------------------------------------------------------ 读盘 / 写盘
    def _load(self) -> None:
        io_lock = _io_lock_for(self._path)
        with io_lock:
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
        if not isinstance(raw, dict):
            return
        merged = {**self._empty_state(), **raw}
        recall = merged.get("recall")
        self._state["recall"] = recall if isinstance(recall, dict) else {}
        self._state["recall_day"] = str(merged.get("recall_day", ""))
        self._state["recall_today"] = int(_num(merged.get("recall_today"), 0))
        pw = merged.get("promise_wakes")
        pw = pw if isinstance(pw, dict) else {}
        users = pw.get("users") if isinstance(pw.get("users"), list) else []
        self._state["promise_wakes"] = {"day": str(pw.get("day", "")), "users": [str(u) for u in users]}
        history = merged.get("history")
        self._state["history"] = [h for h in history if isinstance(h, dict)][-HISTORY_MAX:] if isinstance(history, list) else []

    def _save(self) -> bool:
        wide = _lock_for(self._path)
        qlock = QLockFile(str(lock_path_for(self._path)))
        with wide:
            if not qlock.tryLock(self._lock_timeout_ms):
                self._log("生活回路状态跨进程锁超时，本次不落盘（内存更新保留）")
                return False
            try:
                self._state["history"] = self._state["history"][-HISTORY_MAX:]
                payload = json.dumps(self._state, ensure_ascii=False, separators=(",", ":"))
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
                self._log(f"生活回路状态写不进去（忽略）：{type(exc).__name__}")
                return False
            finally:
                qlock.unlock()

    # ------------------------------------------------------------ 忽然想起：候选过滤 + 加权
    def _candidates(self, t: float) -> list[dict]:
        """素材池 → 冷却 / 冻结过滤后的候选（同一条 ``cooldown_days`` 天内不再抽）。"""
        if self._recall_pool is None:
            return []
        try:
            pool = self._recall_pool(t) or []
        except Exception as exc:  # noqa: BLE001 - 素材池构建失败只当空池
            self._log(f"素材池构建失败（忽略）：{type(exc).__name__}")
            return []
        out = []
        seen = set()
        for cand in pool:
            if not isinstance(cand, dict):
                continue
            cand_id = str(cand.get("cand_id") or "")
            if not cand_id or cand_id in seen:
                continue
            last = int(_num(self._state["recall"].get(cand_id, {}).get("lastAt"), 0))
            if last and t - last < self._cooldown_days * DAY_MS:
                continue
            if self._decay is not None:
                meta = cand.get("meta")
                try:
                    st = self._decay.state(cand_id, meta)
                except Exception:  # noqa: BLE001 - 假实现 / 未来改动不该把整个池弄空
                    st = None
                if st and st.get("frozen"):
                    continue
                cand = {**cand, "_R": st.get("R") if st else None, "_meta": meta}
            seen.add(cand_id)
            out.append(cand)
        return out

    def _weight_of(self, cand: dict, t: float) -> float:
        """权重 = 显著度 ×（遗忘接近程度 或 陈旧度）× 亲密度（对齐源 ``weightOf``）。"""
        salience = _num(cand.get("salience"), 0)
        if self._decay is not None:
            r = cand.get("_R")
            if isinstance(r, (int, float)) and math.isfinite(r):
                freeze_below = _num(getattr(self._decay, "_freeze_below", None),
                                    _num(getattr(self._decay, "freeze_below", 0.5), 0.5))
                if not (0 < freeze_below < 1):
                    freeze_below = 0.5
                forgetting = _clamp((1 - r) / (1 - freeze_below), 0.05, 1)
                return max(0.0, salience * forgetting)
        last = int(_num(self._state["recall"].get(cand["cand_id"], {}).get("lastAt"), 0))
        since = last or _num(cand.get("created_at"), t)
        staleness = _clamp((t - since) / (14 * DAY_MS), 0.2, 1)
        return max(0.0, salience * staleness)

    def _weighted_pick(self, pool: list[dict], t: float) -> dict | None:
        if not pool:
            return None
        weights = [self._weight_of(c, t) for c in pool]
        total = sum(weights)
        if not total > 0:
            return None
        r = self._rng() * total
        for cand, w in zip(pool, weights):
            r -= w
            if r < 0:
                return cand
        return pool[-1]

    def recall_line(self, t: float, slots: int) -> str:
        """一次唤醒的"忽然想起"一行：本活动日额度 / 概率收工闸门 / 冷却 / 加权挑一。"""
        dirty = False
        day = self._activity_day(t)
        if self._state["recall_day"] != day:
            self._state["recall_day"] = day
            self._state["recall_today"] = 0
            dirty = True
        quota = self._recall_per_day - int(self._state.get("recall_today", 0))
        if quota <= 0:
            if dirty:
                self._save()
            return ""
        # 越接近本活动日收工（remainingSlots 小），越容易现在抽——回忆不会被前几次一次用光。
        if not self._rng() < quota / max(1, slots):
            if dirty:
                self._save()
            return ""
        pick = self._weighted_pick(self._candidates(t), t)
        if pick is None:
            if dirty:
                self._save()
            return ""
        cand_id = str(pick["cand_id"])
        prev = self._state["recall"].get(cand_id, {})
        self._state["recall"][cand_id] = {"lastAt": t, "count": int(_num(prev.get("count"), 0)) + 1}
        self._state["recall_today"] = int(self._state.get("recall_today", 0)) + 1
        self._state["history"].append({"at": t, "kind": "recall", "source": str(pick.get("source", "")),
                                       "cand_id": cand_id, "preview": _clip(pick.get("text"), 20)})
        self._save()
        if self._decay is not None and pick.get("_meta") is not None:
            try:
                self._decay.review(cand_id, pick["_meta"], "good")  # 顺利想起一次：回满牢固度
            except Exception as exc:  # noqa: BLE001 - 复习记录失败不影响返回文案
                self._log(f"忽然想起复习记录失败（忽略）：{type(exc).__name__}")
        self._safe_emit("life.recall", {"key": self._owner_key, "nodes": [cand_id]})
        return (f"【忽然想起】{pick.get('text', '')}\n"
                "只是脑子里冒出来的旧事：想跟他聊就自然地提一句，不想就当想想。别说「我想起了一条记忆」这种话。")

    def compose_own_life(self, *, kind: str = "", now: float | None = None,
                         remaining_slots: int = 1) -> str:
        """唤醒时补的文案：目前是"忽然想起"一行（日记行 Phase 5 接桌宠日记后补）。"""
        try:
            t = float(now) if isinstance(now, (int, float)) else self._now_ms()
            slots = max(1, int(_num(remaining_slots, 1)))
            self._safe_emit("life.ownLife", {
                "key": self._owner_key, "n": {"remainingSlots": slots}, "e": {"kind": str(kind or "")}})
            return self.recall_line(t, slots)
        except Exception as exc:  # noqa: BLE001 - 编排失败只返回空文案
            self._log(f"compose_own_life 失败（忽略）：{type(exc).__name__}")
            return ""

    # ------------------------------------------------------------ 到期约定提醒
    def tick(self, now: float | None = None) -> list[str]:
        """扫今天到期的约定，按限频 / 安静时段主动提醒；返回已投递的 ``user_id`` 列表。"""
        delivered: list[str] = []
        try:
            if not self._promise_enabled or self._promise_source is None:
                return delivered
            t = float(now) if isinstance(now, (int, float)) else self._now_ms()
            today = _day_key(t)
            if self._state["promise_wakes"]["day"] != today:
                self._state["promise_wakes"] = {"day": today, "users": []}
                self._save()
            if _hhmm(t) < self._promise_at:
                return delivered
            if self._in_quiet(t):
                return delivered
            groups = self._promise_source(t) or []
            for entry in sorted(groups, key=lambda g: str(g.get("user_id", ""))):
                user_id = str(entry.get("user_id", ""))
                items = entry.get("items") or []
                if not user_id or not items:
                    continue
                if user_id in self._state["promise_wakes"]["users"]:
                    continue  # 每人每天 ≤1
                if len(self._state["promise_wakes"]["users"]) >= self._promise_max:
                    break  # 全局每天上限
                # 先记后投：投递失败也不重试（至多一次），免得每次唤醒刷屏。
                self._state["promise_wakes"]["users"].append(user_id)
                self._save()
                key = f"char:{user_id}" if user_id else self._owner_key
                text = self._promise_text(entry)
                for it in items:
                    self._safe_emit("life.promiseDue", {
                        "key": key, "nodes": [f"ltm:{it.get('id', '')}"]})
                try:
                    if self._deliver is not None:
                        self._deliver(key, text)
                    delivered.append(user_id)
                    self._state["history"].append({"at": t, "kind": "promise-wake",
                                                    "user_id": user_id, "items": len(items)})
                    self._save()
                except Exception as exc:  # noqa: BLE001 - 投递失败只记日志，不抛出
                    self._log(f"到期唤醒投递失败：{type(exc).__name__}")
            return delivered
        except Exception as exc:  # noqa: BLE001 - tick 整体兜底
            self._log(f"tick 失败（忽略）：{type(exc).__name__}")
            return delivered

    @staticmethod
    def _promise_text(entry: dict) -> str:
        name = str(entry.get("name") or entry.get("user_id") or "")
        lines = []
        for it in entry.get("items") or []:
            by = {"me": "你答应的", "them": "他答应的"}.get(str(it.get("by", "")), "约定")
            lines.append(f"- {it.get('text', '')}（{by}）〔{it.get('id', '')}〕")
        return "\n".join([
            f"【到期的约定】今天是你和{name}说好的日子：",
            *lines,
            "想提就自然地提一句（别像闹钟一样念），也可以等对方来找你再说。",
        ])

    def snapshot(self) -> dict:
        """限频计数快照（脑图 / 报表用，不落素材原文）。"""
        return {
            "recallDay": self._state["recall_day"],
            "recallToday": int(self._state.get("recall_today", 0)),
            "recallPerDay": self._recall_per_day,
            "cooldownDays": self._cooldown_days,
            "quiet": list(self._quiet),
            "promiseAt": self._promise_at,
            "promiseMaxPerDay": self._promise_max,
            "promiseWakes": list(self._state["promise_wakes"]["users"]),
            "history": self._state["history"][-10:],
        }

    def _safe_emit(self, event_type: str, payload: dict) -> None:
        if self._emit is None:
            return
        try:
            self._emit(event_type, payload)
        except Exception as exc:  # noqa: BLE001 - 旁路上报绝不抛回生活回路主逻辑
            self._log(f"生活回路事件上报失败（已忽略）：{type(exc).__name__}")


def _num(value: object, default: float = 0.0) -> float:
    try:
        n = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return n if math.isfinite(n) else default


__all__ = ["DEFAULT_OPTIONS", "LifeLoop", "due_promise_groups"]
