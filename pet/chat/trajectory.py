# -*- coding: utf-8 -*-
"""对话轨迹派生：把本地会话记录折算成「时长 / 轮次 / 调用 / 子调用」视图所需的数据。

**纯逻辑、无 Qt、无副作用**：只读 ``session.messages``（``ChatMessage`` 的
``created_at`` / ``reasoning`` / ``activity``），不改动任何持久化格式。

口径对齐既有实现：

- 时间解析复用 :func:`pet.chat.prompt._local_time`，与对话「时间感知」同一套
  解析（naive 视为本地、无法解析返回 ``None``），这里不另造解析器。
- 时长只有「消息级」时间戳可用：单轮时长 = 助手 ``created_at`` − 用户
  ``created_at``（覆盖思考 + 流式 + 打字机的整段生成）。子调用（``activity``
  行）当前**不带逐条时间戳**，故只作为列表呈现、不臆造单条时长。
- 任何缺时间戳 / 时间戳不可解析 / 出现负值（时钟异常）的情况一律降级为
  ``None``，界面显示「—」，绝不猜 0。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .prompt import _local_time

INPUT = "input"
MODEL = "model"


@dataclass(frozen=True)
class TrajectoryTurn:
    """一个轮次：一条用户输入 +（可选）一条助手回复。

    ``user_msg`` / ``assistant_msg`` 直接引用原始 ``ChatMessage``，供详情面板读取
    正文 / 思考 / 检索明细（不复制文本，避免与源数据漂移）。孤立消息时另一端为
    ``None``：只有用户没回复 → ``assistant_msg is None``；只有助手没用户 →
    ``user_msg is None``。
    """

    index: int
    user_msg: object | None
    assistant_msg: object | None
    duration_s: float | None
    sub_calls: list[str] = field(default_factory=list)
    has_reasoning: bool = False


@dataclass(frozen=True)
class TrajectoryData:
    """整段会话的轨迹视图数据。"""

    turns: list[TrajectoryTurn]
    total_duration_s: float | None
    call_count: int
    sub_call_count: int
    empty: bool


@dataclass(frozen=True)
class TimelineSegment:
    """时间线里的一段：``kind`` 为 :data:`INPUT` / :data:`MODEL`，起止为相对会话
    起点的秒数（``input`` 是瞬时点，``start_s == end_s``）。"""

    kind: str
    start_s: float
    end_s: float
    turn_index: int


def _duration(start_iso: object, end_iso: object) -> float | None:
    """两个 created_at 字符串间的秒数；任一端不可解析或为负 → ``None``。"""
    a = _local_time(start_iso)
    b = _local_time(end_iso)
    if a is None or b is None:
        return None
    delta = (b - a).total_seconds()
    return delta if delta >= 0 else None


def build_trajectory(session: object) -> TrajectoryData:
    """把会话消息配对成轮次并汇总时长 / 调用 / 子调用计数。

    配对规则：以用户消息开一轮，其后紧跟的第一条助手消息收尾；连续多条用户
    （上一条没等到回复）各自单独成轮；先于任何用户出现的助手 = 孤立助手轮。
    """
    messages = list(getattr(session, "messages", []) or [])
    turns: list[TrajectoryTurn] = []
    pending_user: object | None = None
    index = 0

    for message in messages:
        role = str(getattr(message, "role", "") or "")
        if role == "user":
            if pending_user is not None:
                # 上一条用户没等到助手回复：单独成轮（无时长、无子调用）。
                index += 1
                turns.append(TrajectoryTurn(index, pending_user, None, None, [], False))
            pending_user = message
        elif role == "assistant":
            index += 1
            user = pending_user
            pending_user = None
            duration = (
                _duration(getattr(user, "created_at", ""), getattr(message, "created_at", ""))
                if user is not None else None
            )
            activity = getattr(message, "activity", None) or []
            sub_calls = [str(x) for x in activity]
            has_reasoning = bool(str(getattr(message, "reasoning", "") or ""))
            turns.append(TrajectoryTurn(index, user, message, duration, sub_calls, has_reasoning))
        # 其它角色（理论不出现）忽略，不污染轮次。

    if pending_user is not None:
        # 收尾仍挂着一条没等到回复的用户消息。
        index += 1
        turns.append(TrajectoryTurn(index, pending_user, None, None, [], False))

    call_count = sum(1 for m in messages if str(getattr(m, "role", "") or "") == "assistant")
    sub_call_count = sum(len(t.sub_calls) for t in turns)
    total_duration_s = _total_duration(messages)
    return TrajectoryData(turns, total_duration_s, call_count, sub_call_count, not messages)


def _total_duration(messages: list) -> float | None:
    """会话总时长 = 末条 − 首条；任一端不可解析或为负 → ``None``。"""
    if len(messages) < 2:
        return None
    return _duration(getattr(messages[0], "created_at", ""), getattr(messages[-1], "created_at", ""))


def _session_start(messages: list):
    """时间线原点：第一条可解析的 created_at；全不可解析返回 None。"""
    for message in messages:
        dt = _local_time(getattr(message, "created_at", ""))
        if dt is not None:
            return dt
    return None


def timeline_segments(session: object, data: TrajectoryData | None = None) -> list[TimelineSegment]:
    """把轮次折算成时间线段（仅 input / model 两类，真实时间戳）。

    ``data`` 可传入已构建结果避免重复配对；不传则就地 :func:`build_trajectory`。
    孤立助手（无用户起点）画不出 model 段，跳过；原点不可解析则整体返回空。
    """
    if data is None:
        data = build_trajectory(session)
    messages = list(getattr(session, "messages", []) or [])
    start = _session_start(messages)
    if start is None:
        return []

    segments: list[TimelineSegment] = []
    for turn in data.turns:
        user_dt = _local_time(getattr(turn.user_msg, "created_at", "")) if turn.user_msg is not None else None
        assist_dt = _local_time(getattr(turn.assistant_msg, "created_at", "")) if turn.assistant_msg is not None else None
        if user_dt is not None:
            offset = max(0.0, (user_dt - start).total_seconds())
            segments.append(TimelineSegment(INPUT, offset, offset, turn.index))
        if user_dt is not None and assist_dt is not None and assist_dt >= user_dt:
            segments.append(TimelineSegment(
                MODEL,
                max(0.0, (user_dt - start).total_seconds()),
                (assist_dt - start).total_seconds(),
                turn.index,
            ))
    return segments


def format_duration(seconds: float | None) -> str:
    """把秒数格式化成中文时长；``None`` → 「—」（不猜 0）。

    小于 1 分钟用「秒」补足 :func:`format_elapsed` 的分钟粒度（轨迹里一轮常以
    秒计，只显示「0 分钟」没有信息量）。
    """
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{int(round(seconds))} 秒"
    from .prompt import format_elapsed
    return format_elapsed(seconds)
