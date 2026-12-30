# -*- coding: utf-8 -*-
"""对话轨迹派生（``pet/chat/trajectory.py``）的纯逻辑测试。

钉死「现有数据 → 轨迹视图」的折算契约：轮次配对、时长口径、调用/子调用计数、
脏数据降级（孤立消息 / 缺时间戳 / 不可解析 / 空会话），以及时间线段只产出
input/model 两类且相对起点单调。全程无 Qt、无落盘。
"""
from __future__ import annotations

from pet.chat.models import ChatMessage, ChatSession
from pet.chat.trajectory import (
    INPUT,
    MODEL,
    build_trajectory,
    format_duration,
    timeline_segments,
)


def _session(*messages: ChatMessage) -> ChatSession:
    session = ChatSession.create("shenshen", "openai-main", "sys")
    session.messages = list(messages)
    return session


def _msg(role: str, content: str, created_at: str, **kw: object) -> ChatMessage:
    return ChatMessage(role, content, created_at, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 正常多轮

def test_two_turns_pair_duration_and_counts():
    session = _session(
        _msg("user", "写个接口", "2026-11-07T10:00:00+08:00"),
        _msg("assistant", "好的", "2026-11-07T10:00:05+08:00"),
        _msg("user", "再加个删除", "2026-11-07T10:01:00+08:00"),
        _msg("assistant", "已加", "2026-11-07T10:01:03+08:00"),
    )
    data = build_trajectory(session)
    assert data.empty is False
    assert len(data.turns) == 2
    assert [t.index for t in data.turns] == [1, 2]
    assert data.turns[0].duration_s == 5.0
    assert data.turns[1].duration_s == 3.0
    assert data.call_count == 2
    assert data.sub_call_count == 0
    # 总时长 = 末条 − 首条 = 63 秒
    assert data.total_duration_s == 63.0


def test_sub_calls_and_reasoning_come_from_assistant_message():
    session = _session(
        _msg("user", "查天气", "2026-11-07T10:00:00+08:00"),
        _msg("assistant", "晴", "2026-11-07T10:00:02+08:00",
             activity=["🔍 搜索：天气", "📄 抓取：页面"], reasoning="先想想要查哪座城"),
    )
    data = build_trajectory(session)
    turn = data.turns[0]
    assert turn.sub_calls == ["🔍 搜索：天气", "📄 抓取：页面"]
    assert turn.has_reasoning is True
    assert data.sub_call_count == 2
    assert data.call_count == 1


# ---------------------------------------------------------------- 脏数据降级

def test_orphan_assistant_has_no_user_and_no_duration():
    session = _session(
        _msg("assistant", "初次问候", "2026-11-07T10:00:00+08:00"),
    )
    data = build_trajectory(session)
    assert len(data.turns) == 1
    turn = data.turns[0]
    assert turn.user_msg is None
    assert turn.assistant_msg is not None
    assert turn.duration_s is None
    assert data.call_count == 1


def test_trailing_user_without_reply_forms_turn_without_assistant():
    session = _session(
        _msg("user", "你好", "2026-11-07T10:00:00+08:00"),
        _msg("assistant", "早", "2026-11-07T10:00:01+08:00"),
        _msg("user", "还在吗", "2026-11-07T10:05:00+08:00"),
    )
    data = build_trajectory(session)
    assert len(data.turns) == 2
    last = data.turns[-1]
    assert last.assistant_msg is None
    assert last.duration_s is None
    assert last.index == 2


def test_consecutive_users_each_become_own_turn():
    session = _session(
        _msg("user", "第一条", "2026-11-07T10:00:00+08:00"),
        _msg("user", "第二条", "2026-11-07T10:00:10+08:00"),
        _msg("assistant", "回复第二条", "2026-11-07T10:00:12+08:00"),
    )
    data = build_trajectory(session)
    # 第一条用户没等到回复 → 单独成轮；第二条用户 + 助手 → 一轮
    assert len(data.turns) == 2
    assert data.turns[0].assistant_msg is None
    assert data.turns[1].duration_s == 2.0


def test_unparseable_created_at_degrades_to_none_duration():
    session = _session(
        _msg("user", "hi", "not-a-timestamp"),
        _msg("assistant", "yo", "2026-11-07T10:00:05+08:00"),
    )
    data = build_trajectory(session)
    assert data.turns[0].duration_s is None
    assert data.total_duration_s is None
    # 时间线原点不可解析 → 空段，不抛
    assert timeline_segments(session, data) == []


def test_negative_interval_treated_as_unknown():
    # 时钟回拨：助手时间早于用户时间 → 时长 None，不出现负数
    session = _session(
        _msg("user", "hi", "2026-11-07T10:00:10+08:00"),
        _msg("assistant", "yo", "2026-11-07T10:00:00+08:00"),
    )
    data = build_trajectory(session)
    assert data.turns[0].duration_s is None


def test_empty_session_is_flagged_and_has_no_turns():
    data = build_trajectory(_session())
    assert data.empty is True
    assert data.turns == []
    assert data.call_count == 0
    assert data.sub_call_count == 0
    assert data.total_duration_s is None


# ---------------------------------------------------------------- 时间线

def test_timeline_segments_are_input_and_model_only_and_monotonic():
    session = _session(
        _msg("user", "一", "2026-11-07T10:00:00+08:00"),
        _msg("assistant", "二", "2026-11-07T10:00:04+08:00"),
        _msg("user", "三", "2026-11-07T10:00:10+08:00"),
        _msg("assistant", "四", "2026-11-07T10:00:13+08:00"),
    )
    data = build_trajectory(session)
    segments = timeline_segments(session, data)
    kinds = {seg.kind for seg in segments}
    assert kinds <= {INPUT, MODEL}
    # 两轮 → 2 个 input 点 + 2 个 model 段
    assert sum(1 for s in segments if s.kind == INPUT) == 2
    assert sum(1 for s in segments if s.kind == MODEL) == 2
    # 每段起止非负且 start<=end；input 是瞬时点
    for seg in segments:
        assert seg.start_s >= 0.0
        assert seg.end_s >= seg.start_s
        if seg.kind == INPUT:
            assert seg.start_s == seg.end_s
    # 相对起点单调：第一段 input 落在原点
    assert segments[0].kind == INPUT and segments[0].start_s == 0.0
    # 第二轮 model 段右端 = 距起点 13 秒
    second_model = [s for s in segments if s.kind == MODEL][-1]
    assert second_model.end_s == 13.0


def test_timeline_orphan_assistant_skips_model_bar():
    session = _session(
        _msg("assistant", "孤立问候", "2026-11-07T10:00:00+08:00"),
    )
    data = build_trajectory(session)
    segments = timeline_segments(session, data)
    # 无用户起点 → 画不出 input/model，整体为空
    assert segments == []


# ---------------------------------------------------------------- 文案

def test_format_duration_none_is_dash_and_seconds_branch():
    assert format_duration(None) == "—"
    assert format_duration(0.0) == "0 秒"
    assert format_duration(4.6) == "5 秒"
    # >= 60 秒走 format_elapsed（分钟粒度）
    assert format_duration(120.0) == "2 分钟"
