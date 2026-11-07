# -*- coding: utf-8 -*-
"""聊天导出模块 ``pet/chat/dataset.py`` 的回归：检测可获取性 + 导出训练 JSONL。

零网络、零模型、tmp_path。用真实 ``SessionStore`` 落会话再读回，钉住：角色自动发现、
检测摘要的会话/消息/角色分布/配对轮、训练样本格式（system 可选、空正文剔除、
min_turns 过滤）、JSONL 落盘与权限、以及空库不崩。
"""
from __future__ import annotations

import json

from pet.chat import dataset
from pet.chat.models import ChatMessage, ChatSession
from pet.chat.session_store import SessionStore


def _seed(store: SessionStore, character_id: str, messages: list[ChatMessage]) -> ChatSession:
    session = ChatSession.create(character_id, "openai-main", "你是一只可爱的桌宠")
    session.messages.extend(messages)
    store.save(session)
    store.flush(timeout=5.0)
    return session


def test_iter_character_ids_and_load(tmp_path):
    store = SessionStore(tmp_path, "")
    _seed(store, "shenshen", [ChatMessage("user", "你好"), ChatMessage("assistant", "嗨")])
    ids = dataset.iter_character_ids(SessionStore(tmp_path, ""))
    assert "shenshen" in ids
    sessions = dataset.load_sessions(tmp_path)
    assert len(sessions) == 1
    assert sessions[0].character_id == "shenshen"


def test_iter_character_ids_skips_memory_and_empty(tmp_path):
    store = SessionStore(tmp_path, "")
    # 只有 memory.json 的角色目录不算"有会话"。
    mem_dir = tmp_path / "sessions" / "onlymem"
    mem_dir.mkdir(parents=True)
    (mem_dir / "memory.json").write_text('{"version":1,"entries":[]}', encoding="utf-8")
    _seed(store, "shenshen", [ChatMessage("user", "hi")])
    ids = dataset.iter_character_ids(SessionStore(tmp_path, ""))
    assert "shenshen" in ids
    assert "onlymem" not in ids


def test_summarize_counts_and_pairs(tmp_path):
    store = SessionStore(tmp_path, "")
    _seed(
        store,
        "shenshen",
        [
            ChatMessage("user", "a"),
            ChatMessage("assistant", "b"),
            ChatMessage("user", "c"),
            ChatMessage("assistant", "d"),
            ChatMessage("user", "   "),  # 空正文不计
        ],
    )
    stats = dataset.summarize(dataset.load_sessions(tmp_path))
    assert stats["sessions"] == 1
    assert stats["messages"] == 4
    assert stats["roles"] == {"user": 2, "assistant": 2}
    assert stats["pairs"] == 2
    assert stats["characters"] == ["shenshen"]
    assert stats["first"] and stats["last"]


def test_conversations_default_with_system(tmp_path):
    store = SessionStore(tmp_path, "")
    _seed(store, "shenshen", [ChatMessage("user", "你好"), ChatMessage("assistant", "嗨")])
    convs = dataset.conversations_from_sessions(dataset.load_sessions(tmp_path))
    assert convs[0]["messages"][0] == {"role": "system", "content": "你是一只可爱的桌宠"}
    assert convs[0]["messages"][1:] == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "嗨"},
    ]
    assert convs[0]["character_id"] == "shenshen"
    assert convs[0]["session_id"]


def test_conversations_no_system_and_min_turns(tmp_path):
    store = SessionStore(tmp_path, "")
    _seed(store, "shenshen", [ChatMessage("user", "你好"), ChatMessage("assistant", "嗨")])
    convs = dataset.conversations_from_sessions(
        dataset.load_sessions(tmp_path), include_system=False
    )
    assert convs[0]["messages"][0]["role"] == "user"
    # 至少 3 条（含 system）的过滤会踢掉这条只有 2 条非 system 消息的会话。
    filtered = dataset.conversations_from_sessions(
        dataset.load_sessions(tmp_path), include_system=False, min_turns=5
    )
    assert filtered == []


def test_write_jsonl_roundtrip_and_permission(tmp_path):
    store = SessionStore(tmp_path, "")
    _seed(store, "shenshen", [ChatMessage("user", "你好"), ChatMessage("assistant", "嗨")])
    convs = dataset.conversations_from_sessions(dataset.load_sessions(tmp_path))
    out = tmp_path / "data" / "train.jsonl"
    n = dataset.write_jsonl(convs, out)
    assert n == 1
    lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(lines) == 1
    assert lines[0]["session_id"] == convs[0]["session_id"]
    assert [m["role"] for m in lines[0]["messages"]] == ["system", "user", "assistant"]
    if hasattr(out.stat().st_mode, "__int__") and (out.stat().st_mode & 0o777) != 0:
        assert (out.stat().st_mode & 0o077) == 0, "训练文件不应组/other 可读"


def test_detect_and_cli(tmp_path, capsys):
    store = SessionStore(tmp_path, "")
    _seed(store, "shenshen", [ChatMessage("user", "你好"), ChatMessage("assistant", "嗨")])
    # 纯检测：只打印摘要、不落盘。
    rc = dataset.main(["--config-dir", str(tmp_path)])
    assert rc == 0
    printed = capsys.readouterr().out
    stats = json.loads(printed)
    assert stats["sessions"] == 1 and stats["messages"] == 2

    # 带 --out：导出训练样本。
    out = tmp_path / "ds.jsonl"
    rc2 = dataset.main(["--config-dir", str(tmp_path), "--out", str(out)])
    assert rc2 == 0
    assert out.is_file()
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1


def test_empty_store_is_safe(tmp_path):
    assert dataset.iter_character_ids(SessionStore(tmp_path, "")) == []
    assert dataset.load_sessions(tmp_path) == []
    stats = dataset.summarize([])
    assert stats["sessions"] == 0 and stats["messages"] == 0 and stats["pairs"] == 0
    assert dataset.detect(tmp_path)["messages"] == 0
