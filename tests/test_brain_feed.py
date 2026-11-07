# -*- coding: utf-8 -*-
"""Phase 0 · 记忆脑事件总线（``pet/brain/feed.py``）的纯逻辑回归。

零 Qt、零网络、零模型。钉住源项目 ``brain-feed.js`` 的四条核心纪律：

1. 轨迹白名单：原文从不落盘，``msg.in`` / ``msg.out`` 不写轨迹，非法字段丢弃；
2. ``emit`` 对主路径零影响：关闭时返回 None、不写轨迹；无窗口时不组装原文；
3. 环形缓冲 + 计数 + 删除跟随；
4. 编号/键白名单校验。
"""
from __future__ import annotations

import json

from pet.brain import constants as C
from pet.brain.feed import BrainFeed, clean_nodes, filter_trace_record, local_day


# ---------------------------------------------------------------- 白名单过滤
def test_trace_drops_raw_text_fields():
    # data / text / 任意未登记键都进不了轨迹（只留编号与数字）。
    rec = {
        "id": 1, "at": 1_700_000_000_000, "type": "remember", "key": "chat:alice",
        "origin": "ai", "nodes": ["ltm:abc"], "n": {"score": 3},
        "data": {"text": "用户的秘密原文"}, "text": "hello",
    }
    clean = filter_trace_record(rec)
    assert "data" not in clean and "text" not in clean
    assert clean["nodes"] == ["ltm:abc"]
    assert clean["n"] == {"score": 3}


def test_trace_drops_msg_events_entirely():
    base = {"id": 1, "at": 1_700_000_000_000, "origin": "bridge", "nodes": ["msg:1"]}
    assert filter_trace_record({**base, "type": "msg.in"}) is None
    assert filter_trace_record({**base, "type": "msg.out"}) is None


def test_trace_requires_id_at_type():
    assert filter_trace_record({"at": 1, "type": "search"}) is None
    assert filter_trace_record({"id": 1, "type": "search"}) is None
    assert filter_trace_record({"id": 1, "at": 1}) is None


def test_trace_rejects_unknown_type():
    assert filter_trace_record({"id": 1, "at": 1, "type": "not_a_type"}) is None


def test_trace_keeps_only_whitelisted_numeric_and_enum():
    rec = {
        "id": 1, "at": 2, "type": "search",
        "n": {"score": 5, "secret": "x", "bad": 1.5j, "rank": [3, 1, 2], "too_long_rank": list(range(60))},
        "e": {"kind": "fact", "src": "vector", "free_text": "payload", "tool": "qq_x"},
        "origin": "console",
    }
    clean = filter_trace_record(rec)
    assert clean["n"] == {"score": 5, "rank": [3, 1, 2]}  # secret/bad/too_long_rank 丢
    assert clean["e"] == {"kind": "fact", "src": "vector", "tool": "qq_x"}  # free_text 丢
    assert clean["origin"] == "console"


def test_trace_rejects_illegal_key_and_nodes():
    rec = {
        "id": 1, "at": 2, "type": "recall", "key": "DROP TABLE",
        "nodes": ["ltm:ok", "evil:1", "ltm:ok", "x" * 200],
    }
    clean = filter_trace_record(rec)
    assert clean["key"] is None
    assert clean["nodes"] == ["ltm:ok"]


# ---------------------------------------------------------------- clean_nodes
def test_clean_nodes_dedupe_and_cap():
    many = [f"ltm:{i}" for i in range(60)]
    out = clean_nodes(many + many[:5])
    assert len(out) == 50
    assert out[0] == "ltm:0"


def test_clean_nodes_rejects_non_list_and_bad_prefix():
    assert clean_nodes("ltm:1") == []
    assert clean_nodes(["evil:1", "ltm:ok"]) == ["ltm:ok"]


# ---------------------------------------------------------------- emit 主路径零影响
def _tmp_feed(tmp_path, **kw):
    defaults = dict(state_dir=tmp_path, is_active=lambda: True, has_viewer=lambda: False)
    defaults.update(kw)
    return BrainFeed(**defaults)


def test_emit_returns_none_when_disabled_and_writes_nothing(tmp_path):
    feed = _tmp_feed(tmp_path, is_active=lambda: False)
    assert feed.emit("search", {"nodes": ["ltm:1"]}) is None
    trace_root = tmp_path / "brain" / "trace"
    assert not trace_root.exists() or list(trace_root.iterdir()) == []


def test_emit_rejects_unknown_type(tmp_path):
    feed = _tmp_feed(tmp_path)
    assert feed.emit("not_a_type", {}) is None


def test_emit_no_viewer_skips_raw_but_writes_trace(tmp_path):
    calls = {"n": 0}

    def lazy():
        calls["n"] += 1
        return {"text": "原文"}

    feed = _tmp_feed(tmp_path, has_viewer=lambda: False)
    ident = feed.emit("remember", {"key": "chat:u1", "nodes": ["ltm:1"], "data": lazy})
    assert ident == 1
    assert calls["n"] == 0  # 无窗口时绝不组装原文
    lines = list((tmp_path / "brain" / "trace").glob("*.jsonl"))
    text = lines[0].read_text(encoding="utf-8")
    assert "原文" not in text and "text" not in text
    assert json.loads(text.splitlines()[0])["type"] == "remember"


def test_emit_with_viewer_invokes_raw_and_calls_sink(tmp_path):
    seen = []
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.set_sink(lambda ev: seen.append(ev))
    ident = feed.emit("search", {"key": "chat:u1", "data": lambda: {"text": "原文"}})
    assert ident == 1
    assert seen and seen[0]["region"] == "core"
    assert seen[0]["data"] == {"text": "原文"}


def test_emit_never_raises_even_with_broken_payload(tmp_path):
    boom = {"data": lambda: (_ for _ in ()).throw(RuntimeError("x"))}
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.set_sink(lambda ev: None)
    # 组装原文出错只告警，事件仍发出（data 退化为空），绝不抛。
    assert feed.emit("search", boom) == 1


def test_sink_exception_does_not_break_emit(tmp_path):
    def bad_sink(ev):
        raise RuntimeError("viewer crashed")

    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.set_sink(bad_sink)
    assert feed.emit("recall", {"nodes": ["ltm:1"]}) == 1


# ---------------------------------------------------------------- 计数 / 缓冲 / 删除
def test_region_counts_and_buffered_events(tmp_path):
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.emit("search", {})           # core
    feed.emit("remember", {})          # hippo
    feed.emit("persona.appraisal", {})  # limbic
    counts = feed.region_counts()
    assert counts["core"] >= 1 and counts["hippo"] >= 1 and counts["limbic"] >= 1
    assert counts["vision"] == 0
    assert len(feed.buffered_events()) == 3


def test_buffered_events_since_id_and_key_filter(tmp_path):
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.emit("search", {"key": "chat:a"})
    feed.emit("search", {"key": "chat:b"})
    assert len(feed.buffered_events(since_id=1)) == 1
    assert feed.buffered_events(key="chat:a")[0]["key"] == "chat:a"


def test_drop_removes_buffered_events_for_node(tmp_path):
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.emit("remember", {"nodes": ["ltm:gone"]})
    feed.emit("remember", {"nodes": ["ltm:keep"]})
    feed.drop(nodes=["ltm:gone"])
    left = feed.buffered_events()
    assert all("ltm:gone" not in ev["nodes"] for ev in left)
    assert len(left) == 1


def test_drop_reload_wipes_session_message_and_search(tmp_path):
    feed = _tmp_feed(tmp_path, has_viewer=lambda: True)
    feed.emit("msg.in", {"key": "chat:a", "nodes": ["msg:1"]})
    feed.emit("search", {"key": "chat:a"})
    feed.emit("search", {"key": "chat:b"})
    feed.drop(key="chat:a", reload=True)
    left = feed.buffered_events()
    assert [ev["key"] for ev in left] == ["chat:b"]


def test_local_day_roundtrip(tmp_path):
    assert local_day(1_700_000_000_000).count("-") == 2


# ---------------------------------------------------------------- 工具脑区映射
def test_tool_region_mapping():
    assert C.tool_region("qq_tts_voice") == "audio"
    assert C.tool_region("memory_add") == "working"
    assert C.tool_region("qq_get_message_images") == "vision"
    assert C.tool_region("qq_send_sticker") == "vision"
    assert C.tool_region("qq_history_search") == "output"
    assert C.region_for("tool", "qq_tts_voice") == "audio"
    assert C.region_for("search") == "core"
    assert C.region_for("unknown_type") == "working"
