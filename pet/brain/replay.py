# -*- coding: utf-8 -*-
"""记忆脑图的历史回放——把「过去 7 天的某一天」从落盘轨迹 + 存档原料**现场拼回来**。

对齐源项目脑图页的「回放」：源里是一条 SSE 时间线，本项目落盘只有**编号与数字**
（见 :mod:`pet.brain.feed`：``msg.*`` 不写轨迹，正文只在内存），所以回放不能靠轨迹
单独复原原文——原文一律回到只读存档里现取：

- **轨迹**（``state_dir/brain/trace/<YYYY-MM-DD>.jsonl``）：只读那些"事件骨架"
  （类型、脑区、编号、数字、枚举）。读进来的每一行都**再过一遍**
  :func:`pet.brain.feed.filter_trace_record` 做**第二道白名单校验**——即便有人手改
  / 换版本把正文字段塞进了 jsonl，非白名单键也进不了回放视图（这是纵深防御，测试
  直接钉它）；
- **消息原文**：``msg:N`` 的正文来自注入的 ``messages_for_day``（生产接
  :class:`pet.brain.archive.ChatArchiver`，写盘时已脱敏）；
- **已删除**：事件里引用到、但存档里取不到的编号（被墓碑化或整会话被删）显示成
  ``【已删除】``——绝不把原文带出来，也不报错。

本模块禁止 import Qt：存档/账本的读取由调用方以可调用注入（``messages_for_day`` /
``resolve_node``），保持纯计算、可离线单测。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .constants import RETENTION_DAYS, region_for
from .feed import filter_trace_record, local_day

log = logging.getLogger(__name__)

#: 取不到原文的编号在回放里的占位（与 privacy.MASK 区分：这是"删了"，不是"抹了"）。
DELETED_MARK = "【已删除】"
#: 合法日期串（轨迹文件名）。
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def load_trace_lines(trace_dir: Path | str, day: str) -> tuple[list[dict], int]:
    """读某天的轨迹行并**逐行二次白名单校验**。

    返回 ``(合法事件列表, 被丢弃行数)``。丢弃行 = 坏 JSON / 缺必需字段 / 非法类型 /
    ``msg.*``（本就不该落轨迹）/ 非白名单字段——校验复用
    :func:`pet.brain.feed.filter_trace_record`，与写入端同一把尺子，绝不放宽。
    读不到文件按空（返回 ``([], 0)``）；目录级 IO 错误只告警。
    """
    directory = Path(trace_dir)
    path = directory / f"{day}.jsonl"
    events: list[dict] = []
    dropped = 0
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return events, dropped
    except OSError as exc:
        log.warning("[brain-replay] 读轨迹失败（%s）：%s", day, type(exc).__name__)
        return events, dropped
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            raw = json.loads(stripped)
        except ValueError:
            dropped += 1
            continue
        clean = filter_trace_record(raw)
        if clean is None:
            dropped += 1
            continue
        events.append(clean)
    events.sort(key=lambda rec: (_safe_int(rec.get("at")), _safe_int(rec.get("id"))))
    return events, dropped


def available_days(state_dir: Path | str, *, now_ms: float | None = None,
                   retention_days: int = RETENTION_DAYS) -> list[str]:
    """列出可回放的日期（今天往前 ``retention_days`` 天窗口内、且轨迹文件存在的）。

    只认形如 ``YYYY-MM-DD.jsonl`` 的文件名，且不早于窗口下界（更早的已被
    ``feed.cleanup_trace`` 删除，这里再兜一层，返回升序）。
    """
    directory = Path(state_dir) / "brain" / "trace"
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    today = local_day((now_ms if now_ms is not None else datetime.now().timestamp() * 1000.0))
    found: set[str] = set()
    for entry in entries:
        name = entry.name
        if not name.endswith(".jsonl"):
            continue
        candidate = name[: -len(".jsonl")]
        if _DAY_RE.match(candidate):
            found.add(candidate)
    window = _day_window(today, retention_days)
    return sorted(day for day in found if day in window)


def _day_window(today: str, retention_days: int) -> set[str]:
    """``[today-(n-1) .. today]`` 共 ``n`` 天的日期串集合（本地日历）。"""
    days: set[str] = set()
    try:
        base = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        return days
    for offset in range(max(1, int(retention_days))):
        days.add((base - timedelta(days=offset)).strftime("%Y-%m-%d"))
    return days


class MemoryReplay:
    """一个角色/一天的回放拼装器。

    - ``trace_dir``：轨迹目录（默认 ``state_dir/brain/trace``）；
    - ``messages_for_day``：``(day) -> [{id, at, role, text}]``，生产接存档；缺省
      不重建对话（只有事件骨架）；
    - ``resolve_node``：``(node_id) -> str | None``，把 ``ltm:`` 等编号解析成一句
      可展示文本；返回 None 视为已删除（显示 ``DELETED_MARK``）。缺省不解析。
    """

    def __init__(
        self,
        state_dir: Path | str,
        *,
        trace_dir: Path | str | None = None,
        messages_for_day: Callable[[str], list[dict]] | None = None,
        resolve_node: Callable[[str], "str | None"] | None = None,
        now: Callable[[], float] | None = None,
        retention_days: int = RETENTION_DAYS,
    ) -> None:
        self._state_dir = Path(state_dir)
        self._trace_dir = Path(trace_dir) if trace_dir else self._state_dir / "brain" / "trace"
        self._messages_for_day = messages_for_day
        self._resolve_node = resolve_node
        self._now = now or (lambda: datetime.now().timestamp() * 1000.0)
        self._retention_days = max(1, int(retention_days))

    # ------------------------------------------------------------ 可用日期
    def _now_ms(self) -> float:
        try:
            value = float(self._now())
        except (TypeError, ValueError):
            value = datetime.now().timestamp() * 1000.0
        return value if value == value else datetime.now().timestamp() * 1000.0

    def available_days(self) -> list[str]:
        return available_days(self._state_dir, now_ms=self._now_ms(),
                              retention_days=self._retention_days)

    # ------------------------------------------------------------ 主入口
    def replay(self, day: str) -> dict[str, Any]:
        """拼出某天的回放结构。

        返回 ``{"day", "valid", "events", "messages", "deleted", "dropped_lines",
        "region_counts", "timeline"}``：

        - ``valid``：日期串是否合法（不合法则其余为空，不抛）；
        - ``events``：二次校验后的事件骨架（只有编号/数字/枚举）；
        - ``messages``：该天存档消息（正文已脱敏）；
        - ``deleted``：事件引用到但取不到原文的编号列表；
        - ``timeline``：事件与消息按时间合并、每条附 ``region``/展示文本，供 UI 直接渲染。
        """
        if not (isinstance(day, str) and _DAY_RE.match(day)):
            return {"day": day, "valid": False, "events": [], "messages": [],
                    "deleted": [], "dropped_lines": 0, "region_counts": {},
                    "timeline": []}
        events, dropped = load_trace_lines(self._trace_dir, day)
        messages = self._load_messages(day)
        deleted = self._find_deleted(events, messages)
        region_counts: dict[str, int] = {}
        for rec in events:
            region = region_for(str(rec.get("type", "")), (rec.get("e") or {}).get("tool"))
            region_counts[region] = region_counts.get(region, 0) + 1
        timeline = self._build_timeline(events, messages, deleted)
        return {
            "day": day,
            "valid": True,
            "events": events,
            "messages": messages,
            "deleted": deleted,
            "dropped_lines": dropped,
            "region_counts": region_counts,
            "timeline": timeline,
        }

    # ------------------------------------------------------------ 原料
    def _load_messages(self, day: str) -> list[dict]:
        provider = self._messages_for_day
        if provider is None:
            return []
        try:
            raw = provider(day) or []
        except Exception:  # noqa: BLE001 - 取存档失败只丢对话，不拖垮事件回放
            log.warning("[brain-replay] 取当天存档失败（%s）", day, exc_info=True)
            return []
        out: list[dict] = []
        for rec in raw:
            if not isinstance(rec, dict) or rec.get("del"):
                continue
            ident = str(rec.get("id", "") or "").strip()
            if not ident:
                continue
            out.append({
                "id": f"msg:{ident}" if not ident.startswith("msg:") else ident,
                "raw_id": ident,
                "at": rec.get("at"),
                "role": str(rec.get("role", "") or ""),
                "text": str(rec.get("text", "") or ""),
            })
        return out

    def _find_deleted(self, events: list[dict], messages: list[dict]) -> list[str]:
        """事件引用了、但存档/解析取不到原文的编号 → 已删除。"""
        live_msg_ids = {m["id"] for m in messages} | {m["raw_id"] for m in messages}
        referenced: list[str] = []
        seen: set[str] = set()
        for rec in events:
            for node in rec.get("nodes", []) or []:
                if node in seen:
                    continue
                seen.add(node)
                referenced.append(node)
        deleted: list[str] = []
        for node in referenced:
            if node.startswith("msg:"):
                if node not in live_msg_ids:
                    deleted.append(node)
            elif node.startswith("ltm:"):
                text = self._resolve(node)
                if text is None:
                    deleted.append(node)
        return deleted

    def _resolve(self, node_id: str) -> "str | None":
        if self._resolve_node is None:
            # 没有解析器时：ltm 编号不判定为删除（未知 ≠ 已删），交 UI 显示编号即可。
            return node_id
        try:
            return self._resolve_node(node_id)
        except Exception:  # noqa: BLE001 - 解析失败当作取不到（已删除），不抛
            return None

    # ------------------------------------------------------------ 时间线
    def _build_timeline(self, events: list[dict], messages: list[dict],
                        deleted: list[str]) -> list[dict]:
        deleted_set = set(deleted)
        timeline: list[dict] = []
        for msg in messages:
            timeline.append({
                "kind": "message",
                "at": _to_ms(msg.get("at")),
                "id": msg["id"],
                "role": msg["role"],
                "text": msg["text"],
                "region": region_for("msg.in" if msg["role"] == "user" else "msg.out"),
            })
        for rec in events:
            nodes = [node for node in (rec.get("nodes") or [])]
            display_nodes = [
                (DELETED_MARK if node in deleted_set else (self._display_node(node)))
                for node in nodes
            ]
            timeline.append({
                "kind": "event",
                "at": _safe_int(rec.get("at")),
                "id": rec.get("id"),
                "type": rec.get("type"),
                "region": region_for(str(rec.get("type", "")), (rec.get("e") or {}).get("tool")),
                "key": rec.get("key"),
                "nodes": nodes,
                "display_nodes": display_nodes,
                "n": rec.get("n", {}),
                "e": rec.get("e", {}),
                "shadow": bool(rec.get("shadow")),
            })
        timeline.sort(key=lambda item: _safe_int(item.get("at")))
        return timeline

    def _display_node(self, node_id: str) -> str:
        """给非删除编号一句可展示文本（ltm 走解析器；其余只显示编号本身）。"""
        if node_id.startswith("ltm:") and self._resolve_node is not None:
            text = self._resolve(node_id)
            if text is not None:
                return text
        return node_id


def _to_ms(value: object) -> int:
    """存档 ISO 时间 / 数字毫秒 → 毫秒整数（解析失败给 0，排在最前不影响事件流）。"""
    if isinstance(value, (int, float)) and value == value:
        return int(value)
    try:
        return int(datetime.fromisoformat(str(value)).timestamp() * 1000)
    except (TypeError, ValueError):
        return 0


def render_timeline(replay_result: dict[str, Any]) -> str:
    """把一次 :meth:`MemoryReplay.replay` 结果渲染成纯文本时间线（UI/CLI 通用）。

    只吃已经过二次校验的数据：事件行是 ``时间 · 脑区 · 类型 · 展示编号``，消息行是
    ``时间 · 角色 · 正文``；已删除编号已替换成 ``DELETED_MARK``。无正文泄漏风险。
    """
    if not replay_result.get("valid"):
        return ""
    lines: list[str] = []
    for item in replay_result.get("timeline", []):
        stamp = _format_time(_safe_int(item.get("at")))
        region = item.get("region", "")
        if item.get("kind") == "message":
            lines.append(f"{stamp} [{region}] {item.get('role', '')}: {item.get('text', '')}")
        else:
            nodes = "、".join(item.get("display_nodes", [])) or "—"
            lines.append(f"{stamp} [{region}] {item.get('type', '')} {nodes}")
    return "\n".join(lines)


def _format_time(at_ms: int) -> str:
    if at_ms <= 0:
        return "--:--:--"
    moment = datetime.fromtimestamp(at_ms / 1000.0)
    return f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}"


__all__ = [
    "DELETED_MARK",
    "MemoryReplay",
    "available_days",
    "load_trace_lines",
    "render_timeline",
]
