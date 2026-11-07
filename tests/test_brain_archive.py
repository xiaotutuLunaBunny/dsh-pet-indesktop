# -*- coding: utf-8 -*-
"""Phase 1 · 聊天存档（``pet/brain/archive.py``）回归。

零网络、零模型、tmp_path。钉住四条纪律：幂等、写盘脱敏 + 空正文跳过、等长墓碑保
行号、索引丢了能扫盘重建。存档原料是 ``SessionStore`` 本地对话（不接 QQ）。
"""
from __future__ import annotations

import json

from pet.brain.archive import ChatArchiver
from pet.chat.models import ChatMessage, ChatSession
from pet.chat.session_store import SessionStore


def _make_session(store: SessionStore, character_id: str, messages: list[ChatMessage]) -> str:
    session = ChatSession.create(character_id, "p", "sys")
    session.messages.extend(messages)
    store.save(session)
    store.flush(timeout=5.0)
    return session.session_id


def _month_files(archiver: ChatArchiver, character_id: str) -> list[str]:
    folder = archiver.archive_dir(character_id)
    return sorted(p.name for p in folder.glob("*.jsonl"))


def test_archive_idempotent_and_skips_empty_and_system(tmp_path):
    store = SessionStore(tmp_path)
    _make_session(store, "alice", [
        ChatMessage("user", "你好呀", "2026-01-05T10:00:00+08:00", message_id="m1"),
        ChatMessage("assistant", "", "2026-01-05T10:00:05+08:00", message_id="m2"),  # 空正文
        ChatMessage("system", "提示词不入档", "2026-01-05T10:00:06+08:00", message_id="m3"),
        ChatMessage("assistant", "在的～", "2026-01-05T10:00:10+08:00", message_id="m4"),
    ])
    archiver = ChatArchiver(tmp_path)
    assert archiver.archive_character("alice") == 2  # m1 + m4
    assert archiver.archive_character("alice") == 0  # 幂等：第二次不加
    records = archiver.iter_records("alice")
    assert [r["id"] for r in records] == ["m1", "m4"]
    assert _month_files(archiver, "alice") == ["2026-01.jsonl"]


def test_archive_redacts_tokens_before_writing(tmp_path):
    store = SessionStore(tmp_path)
    secret = "我的密钥是 sk-abcdefghij0123456789 别告诉别人"
    _make_session(store, "bob", [
        ChatMessage("user", secret, "2026-02-01T09:00:00+08:00", message_id="s1"),
    ])
    archiver = ChatArchiver(tmp_path)
    archiver.archive_character("bob")
    raw = (archiver.archive_dir("bob") / "2026-02.jsonl").read_text(encoding="utf-8")
    assert "sk-abcdefghij0123456789" not in raw
    assert "[已脱敏]" in raw


def test_archive_buckets_by_month(tmp_path):
    store = SessionStore(tmp_path)
    _make_session(store, "carol", [
        ChatMessage("user", "一月的事", "2026-01-31T23:00:00+08:00", message_id="j1"),
        ChatMessage("user", "二月的事", "2026-02-01T01:00:00+08:00", message_id="f1"),
    ])
    archiver = ChatArchiver(tmp_path)
    assert archiver.archive_character("carol") == 2
    assert _month_files(archiver, "carol") == ["2026-01.jsonl", "2026-02.jsonl"]


def test_tombstone_is_equal_length_and_preserves_other_lines(tmp_path):
    store = SessionStore(tmp_path)
    _make_session(store, "dave", [
        ChatMessage("user", "第一条比较长的内容用来占位保证墓碑能补齐", "2026-03-01T10:00:00+08:00", message_id="a"),
        ChatMessage("user", "第二条也要留着", "2026-03-01T10:00:05+08:00", message_id="b"),
        ChatMessage("user", "第三条", "2026-03-01T10:00:09+08:00", message_id="c"),
    ])
    archiver = ChatArchiver(tmp_path)
    archiver.archive_character("dave")
    file_path = archiver.archive_dir("dave") / "2026-03.jsonl"
    before = file_path.read_bytes()
    lines_before = before.split(b"\n")

    assert archiver.tombstone_message("dave", "a") is True
    after = file_path.read_bytes()
    assert len(after) == len(before)  # 等长：字节数不变
    lines_after = after.split(b"\n")
    # 后续行的内容/偏移完全不动
    assert lines_after[1] == lines_before[1]
    assert lines_after[2] == lines_before[2]
    tomb = json.loads(lines_after[0].decode("utf-8"))
    assert tomb == {"id": "a", "del": True}
    # 读取时排除墓碑
    assert [r["id"] for r in archiver.iter_records("dave")] == ["b", "c"]
    # 再墓碑同一条 = 已达成 → False
    assert archiver.tombstone_message("dave", "a") is False


def test_tombstone_session_marks_all_its_messages(tmp_path):
    store = SessionStore(tmp_path)
    sid = _make_session(store, "erin", [
        ChatMessage("user", "会话里的第一条", "2026-04-01T10:00:00+08:00", message_id="x1"),
        ChatMessage("assistant", "回复", "2026-04-01T10:00:05+08:00", message_id="x2"),
    ])
    _make_session(store, "erin", [
        ChatMessage("user", "另一个会话", "2026-04-02T10:00:00+08:00", message_id="y1"),
    ])
    archiver = ChatArchiver(tmp_path)
    archiver.archive_character("erin")
    assert archiver.tombstone_session("erin", sid) == 2
    assert [r["id"] for r in archiver.iter_records("erin")] == ["y1"]


def test_index_rebuild_prevents_duplicates(tmp_path):
    store = SessionStore(tmp_path)
    _make_session(store, "frank", [
        ChatMessage("user", "已有内容", "2026-05-01T10:00:00+08:00", message_id="k1"),
    ])
    archiver = ChatArchiver(tmp_path)
    archiver.archive_character("frank")
    # 索引文件损坏/丢失：从月文件扫盘重建 → 再归档不重复
    (archiver.archive_dir("frank") / "_index.json").unlink()
    assert archiver.archive_character("frank") == 0
    assert len(archiver.iter_records("frank")) == 1


def test_emit_see_is_invoked_with_count(tmp_path):
    store = SessionStore(tmp_path)
    _make_session(store, "gina", [
        ChatMessage("user", "触发上报", "2026-06-01T10:00:00+08:00", message_id="e1"),
    ])
    events = []
    archiver = ChatArchiver(tmp_path, emit=lambda t, p: events.append((t, p)))
    archiver.archive_character("gina")
    assert events and events[0][0] == "archive"
    assert events[0][1]["n"]["items"] == 1
