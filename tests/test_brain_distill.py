# -*- coding: utf-8 -*-
"""Phase 1 · 话题切块 + 摘要提炼（``pet/brain/distill.py``）回归。

零网络：模型调用用注入的假 ``complete``。钉住：切块三边界、块哈希稳定、容错解析
（围栏/夹带/非法）、账本候选映射，以及 ``ChunkDistiller`` 的"原文未变即复用不发请求"
端到端（含账本落进 ``ChatMemory``）。
"""
from __future__ import annotations

import json

from pet.brain import distill as D
from pet.brain.archive import ChatArchiver
from pet.brain.distill import ChunkDistiller, chunk_records, chunk_text_hash, ledger_ops, parse_distill
from pet.chat.memory import ChatMemory, memory_path
from pet.chat.models import ChatMessage, ChatSession
from pet.chat.session_store import SessionStore


def _rec(text, at="2026-01-01T10:00:00+08:00", role="user", mid="m"):
    return {"id": mid, "sid": "s", "at": at, "role": role, "text": text}


# ---------------------------------------------------------------- 切块（纯函数）
def test_chunk_merges_without_breaks():
    # 时间连续、关闭话题判据 → 合成一块（验证“无断点即合并”的基线）。
    recs = [
        _rec("我喜欢吃辣 辣的东西", "2026-01-01T10:00:00+08:00"),
        _rec("辣的你也可以吃点", "2026-01-01T10:02:00+08:00"),
    ]
    chunks = chunk_records(recs, gap_minutes=45, topic_sim=0.0)
    assert len(chunks) == 1 and len(chunks[0]) == 2


def test_chunk_breaks_on_time_gap():
    recs = [
        _rec("项目进度如何", "2026-01-01T10:00:00+08:00"),
        _rec("项目进度更新", "2026-01-01T14:00:00+08:00"),  # 4 小时后
    ]
    chunks = chunk_records(recs, gap_minutes=45, topic_sim=0.0)
    assert len(chunks) == 2


def test_chunk_breaks_on_topic_change():
    recs = [
        _rec("今晚吃什么好呢", "2026-01-01T10:00:00+08:00"),
        _rec("量子力学作业不会", "2026-01-01T10:00:30+08:00"),  # 近时段但话题无关
    ]
    chunks = chunk_records(recs, gap_minutes=45, topic_sim=0.12)
    assert len(chunks) == 2


def test_chunk_respects_max_msgs():
    recs = [_rec(f"共同关键词 项目 进度 {i}", "2026-01-01T10:00:00+08:00") for i in range(5)]
    chunks = chunk_records(recs, gap_minutes=999, topic_sim=0.0, max_msgs=2)
    assert [len(c) for c in chunks] == [2, 2, 1]


def test_chunk_hash_stable_and_content_sensitive():
    a = [_rec("同样的话", "2026-01-01T10:00:00+08:00")]
    b = [_rec("不一样的话", "2026-01-01T10:00:00+08:00")]
    assert chunk_text_hash(a) == chunk_text_hash(list(a))
    assert chunk_text_hash(a) != chunk_text_hash(b)


# ---------------------------------------------------------------- 解析（纯函数）
def test_parse_distill_plain_and_fenced_and_wrapped():
    payload = {"summary": "在聊晚饭", "entities": ["火锅"], "relations": [["我", "想吃", "火锅"]],
               "ledger": [{"cat": "FACT", "text": "我爱吃火锅", "person": "我", "core": 1}]}
    blob = json.dumps(payload, ensure_ascii=False)
    for raw in (blob, f"```json\n{blob}\n```", f"好的，这是结果：{blob} 完毕"):
        parsed = parse_distill(raw)
        assert parsed["summary"] == "在聊晚饭"
        assert parsed["entities"] == ["火锅"]
        assert parsed["ledger"][0]["cat"] == "fact"
        assert parsed["ledger"][0]["core"] is True


def test_parse_distill_invalid_returns_empty_shell():
    for raw in ("", "完全没有 JSON", "{坏掉的"):
        parsed = parse_distill(raw)
        assert parsed == {"summary": "", "entities": [], "relations": [], "ledger": []}


def test_parse_distill_due_only_iso_and_caps():
    payload = {
        "summary": "约定",
        "entities": [f"实体{i}" for i in range(50)],
        "relations": [["a", "r", "b"], ["x", "y"], [1, 2, 3, 4]],
        "ledger": [
            {"cat": "pending", "text": "周三还书", "due": "2026-05-20"},
            {"cat": "pending", "text": "无有效到期", "due": "下周三"},
        ],
    }
    parsed = parse_distill(json.dumps(payload, ensure_ascii=False))
    assert len(parsed["entities"]) == D._MAX_ENTITIES
    assert parsed["relations"] == [["a", "r", "b"]]  # 非法形状被丢
    assert parsed["ledger"][0]["due"] == "2026-05-20"
    assert "due" not in parsed["ledger"][1]  # 非 ISO 日期不采纳


def test_ledger_ops_maps_cat_to_layer():
    parsed = parse_distill(json.dumps({
        "summary": "x",
        "ledger": [
            {"cat": "trait", "text": "我不吃辣", "core": True},
            {"cat": "pending", "text": "明天开会", "due": "2026-06-01", "person": "团队"},
        ],
    }, ensure_ascii=False))
    ops = ledger_ops(parsed)
    by_text = {op["text"]: op for op in ops}
    assert by_text["我不吃辣"]["layer"] == "user"
    assert by_text["我不吃辣"]["core"] is True
    assert "due" not in by_text["我不吃辣"]
    assert by_text["明天开会"]["layer"] == "topic"
    assert by_text["明天开会"]["due"] == "2026-06-01"
    assert by_text["明天开会"]["person"] == "团队"


# ---------------------------------------------------------------- 编排器（假模型）
def _seed_archiver(tmp_path, character_id, messages):
    store = SessionStore(tmp_path)
    session = ChatSession.create(character_id, "p", "sys")
    session.messages.extend(messages)
    store.save(session)
    store.flush(timeout=5.0)
    archiver = ChatArchiver(tmp_path)
    archiver.archive_character(character_id)
    return archiver


def test_distiller_without_complete_only_counts_new(tmp_path):
    _seed_archiver(tmp_path, "kai", [
        ChatMessage("user", "我们聊聊旅行计划吧", "2026-01-01T10:00:00+08:00", message_id="a"),
    ])
    distiller = ChunkDistiller(tmp_path)  # complete=None
    stats = distiller.distill_character("kai")
    assert stats["new"] == 1 and stats["distilled"] == 0 and stats["adopted"] == 0


def test_distiller_reuses_hash_and_adopts_ledger(tmp_path):
    _seed_archiver(tmp_path, "luna", [
        ChatMessage("user", "我最近爱上了爬山，周末想去香山", "2026-01-01T10:00:00+08:00", message_id="a"),
        ChatMessage("assistant", "爬山很棒呀", "2026-01-01T10:00:20+08:00", message_id="b"),
    ])
    calls = {"n": 0}

    def fake_complete(messages):
        calls["n"] += 1
        return json.dumps({
            "summary": "聊到爬山爱好",
            "entities": ["爬山", "香山"],
            "relations": [["用户", "喜欢", "爬山"]],
            "ledger": [{"cat": "trait", "text": "用户喜欢爬山", "person": "用户", "core": True}],
        }, ensure_ascii=False)

    events = []
    # topic_sim=0.0 + 大 gap：保证两条消息合成一块（确定性地走单块提炼/采纳/复用）。
    distiller = ChunkDistiller(tmp_path, complete=fake_complete,
                               emit=lambda t, p: events.append((t, p)),
                               topic_sim=0.0, gap_minutes=600)
    stats = distiller.distill_character("luna")
    assert stats["distilled"] == 1 and stats["adopted"] == 1
    assert calls["n"] == 1
    # 账本候选落进四层记忆，带 person/cat/core
    memory = ChatMemory(memory_path(tmp_path, "", "luna"))
    entries = memory.load()
    hit = next((e for e in entries if e["text"] == "用户喜欢爬山"), None)
    assert hit is not None and hit.get("person") == "用户" and hit.get("core") is True
    # 再跑一次：原文没变 → 复用旧摘要，不再发请求
    stats2 = distiller.distill_character("luna")
    assert stats2["reused"] >= 1 and calls["n"] == 1
    # 事件：至少发过 rag.distill 与 remember
    assert any(t == "rag.distill" for t, _ in events)
    assert any(t == "remember" for t, _ in events)


def test_distiller_skips_block_when_model_unparseable(tmp_path):
    _seed_archiver(tmp_path, "mona", [
        ChatMessage("user", "随便说点什么内容吧", "2026-01-01T10:00:00+08:00", message_id="a"),
    ])

    def bad_complete(messages):
        return "这不是 JSON"

    distiller = ChunkDistiller(tmp_path, complete=bad_complete)
    stats = distiller.distill_character("mona")
    assert stats["new"] == 1 and stats["distilled"] == 0 and stats["adopted"] == 0


def test_distiller_swallows_request_error(tmp_path):
    _seed_archiver(tmp_path, "nina", [
        ChatMessage("user", "网络会炸的内容", "2026-01-01T10:00:00+08:00", message_id="a"),
    ])

    def boom(messages):
        raise RuntimeError("网络断了")

    distiller = ChunkDistiller(tmp_path, complete=boom)
    stats = distiller.distill_character("nina")  # 不抛
    assert stats["new"] == 1 and stats["distilled"] == 0
