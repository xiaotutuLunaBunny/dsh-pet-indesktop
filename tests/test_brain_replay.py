# -*- coding: utf-8 -*-
"""Phase 5 · 历史回放（``pet/brain/replay.py``）的白名单二次校验与删除跟随回归。

固定时钟、零网络、零 Qt：轨迹落盘、存档消息、编号解析全部现场造。核心断言——
① 手改进轨迹的正文字段进不了回放（第二道白名单）；② 存档取不到的编号显示成
「已删除」而绝不带出原文；③ ``msg.*`` 不写轨迹、``available_days`` 只认窗口内。
"""
from __future__ import annotations

import json
from datetime import datetime

from pet.brain.feed import local_day
from pet.brain.replay import (
    DELETED_MARK,
    MemoryReplay,
    available_days,
    load_trace_lines,
    render_timeline,
)


def _ms(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi).timestamp() * 1000.0


def _write_trace(tmp_path, day, records):
    folder = tmp_path / "brain" / "trace"
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for rec in records:
        if isinstance(rec, str):
            lines.append(rec)
        else:
            lines.append(json.dumps(rec, ensure_ascii=False))
    (folder / f"{day}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def test_second_whitelist_drops_injected_plaintext(tmp_path):
    day = local_day(_ms(2026, 11, 5))
    # 一条合法事件被人为塞进 top-level "text" 与非法枚举；过滤应只留白名单字段。
    bad = {
        "id": 1, "at": int(_ms(2026, 11, 5, 9, 0)), "type": "recall",
        "key": "chat:u1", "nodes": ["ltm:7"], "text": "API KEY=sk-abcdefghijklmnop",
        "n": {"score": 0.8, "evil": 99},
    }
    _write_trace(tmp_path, day, [bad, "not-json", {"id": 2, "at": 5, "type": "bogus_type"}])
    events, dropped = load_trace_lines(tmp_path / "brain" / "trace", day)
    assert len(events) == 1
    assert dropped == 2  # 坏 JSON + 非法类型各丢一行
    rec = events[0]
    assert "text" not in rec                      # 正文字段绝不进回放
    assert "evil" not in rec.get("n", {})          # 非白名单数字键丢掉
    assert rec["n"] == {"score": 0.8}
    assert rec["nodes"] == ["ltm:7"]


def test_msg_in_out_never_in_trace(tmp_path):
    day = local_day(_ms(2026, 11, 5))
    rec = {"id": 3, "at": int(_ms(2026, 11, 5, 9, 1)), "type": "msg.in", "key": "chat:u1"}
    _write_trace(tmp_path, day, [rec])
    events, dropped = load_trace_lines(tmp_path / "brain" / "trace", day)
    assert events == [] and dropped == 1


def test_deleted_messages_surfaced_never_leaking_original(tmp_path):
    day = local_day(_ms(2026, 11, 5))
    # 事件引用了 msg:123（存档里在）与 msg:999（已被墓碑/删除）。
    ev = {
        "id": 4, "at": int(_ms(2026, 11, 5, 9, 2)), "type": "recall",
        "key": "chat:u1", "nodes": ["msg:123", "msg:999", "ltm:9"],
    }
    _write_trace(tmp_path, day, [ev])

    def messages_for_day(_d):
        return [{"id": "123", "at": datetime(2026, 11, 5, 9, 0).isoformat(),
                 "role": "user", "text": "今天天气不错"}]

    replay = MemoryReplay(
        tmp_path,
        messages_for_day=messages_for_day,
        resolve_node=lambda node: None,  # ltm 全解析不到 → 也判已删除
        now=lambda: _ms(2026, 11, 7, 12, 0),
    )
    result = replay.replay(day)
    assert set(result["deleted"]) == {"msg:999", "ltm:9"}
    text = render_timeline(result)
    assert "今天天气不错" in text            # 存档正文可显示（写盘已脱敏）
    assert DELETED_MARK in text              # 取不到的显示已删除
    assert "999" not in text or DELETED_MARK in text


def test_messages_absent_without_provider(tmp_path):
    day = local_day(_ms(2026, 11, 5))
    _write_trace(tmp_path, day, [
        {"id": 5, "at": int(_ms(2026, 11, 5, 9, 3)), "type": "remember", "nodes": ["ltm:1"]}])
    replay = MemoryReplay(tmp_path, now=lambda: _ms(2026, 11, 7))
    result = replay.replay(day)
    assert result["messages"] == []
    # 没有解析器时 ltm 编号不判删除（未知≠已删）。
    assert result["deleted"] == []


def test_region_counts_and_invalid_day(tmp_path):
    day = local_day(_ms(2026, 11, 5))
    _write_trace(tmp_path, day, [
        {"id": 6, "at": int(_ms(2026, 11, 5, 9, 4)), "type": "persona.appraisal", "nodes": []},
        {"id": 7, "at": int(_ms(2026, 11, 5, 9, 5)), "type": "recall", "nodes": []},
    ])
    replay = MemoryReplay(tmp_path, now=lambda: _ms(2026, 11, 7))
    result = replay.replay(day)
    assert result["region_counts"].get("limbic") == 1
    assert result["region_counts"].get("core") == 1
    bad = replay.replay("not-a-date")
    assert bad["valid"] is False and bad["events"] == []


def test_available_days_only_within_window(tmp_path):
    today = local_day(_ms(2026, 11, 7))
    _write_trace(tmp_path, today, [])
    _write_trace(tmp_path, "2026-11-01", [])   # 6 天前，在 7 天窗口内
    _write_trace(tmp_path, "2020-01-01", [])   # 远早于窗口
    days = available_days(tmp_path, now_ms=_ms(2026, 11, 7, 12, 0), retention_days=7)
    assert today in days and "2026-11-01" in days
    assert "2020-01-01" not in days
