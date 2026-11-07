# -*- coding: utf-8 -*-
"""把桌宠本地聊天导出为「训练数据集」的**只读**工具（检测可获取性 + 导出 JSONL）。

数据来源就是桌宠自己的本地对话：:class:`pet.chat.session_store.SessionStore` 里
每角色每会话一个 JSON，``messages = [{role, content, created_at, message_id}]``，
与 :mod:`pet.brain.archive` 归档的"原料"同源。本模块**只读**——不改写会话、不
联网、不删除，也不碰记忆脑那条链路，纯做「能不能拿到、有多少、导出成训练格式」。

导出格式对齐主流对话微调样本，每个会话一条：

```json
{"character_id": "...", "session_id": "...", "title": "...",
 "messages": [{"role": "system", "content": "..."},
              {"role": "user", "content": "..."},
              {"role": "assistant", "content": "..."}]}
```

逐行写成 JSONL 即训练数据文件。

公开入口：

- :func:`iter_character_ids`：列出 ``sessions`` 下真正含会话的角色目录。
- :func:`load_sessions`：把这些角色的会话读出来（复用 SessionStore，含 pending 兜底）。
- :func:`summarize`：会话数 / 消息数 / 角色分布 / 可配对轮数 / 时间跨度（"检测"输出）。
- :func:`conversations_from_sessions`：会话 → 训练样本（可选带 system、可按最少轮过滤）。
- :func:`write_jsonl`：落训练文件（含真实正文，权限收紧到 ``0o600``）。
- :func:`main`：CLI。省略 ``--out`` 时**只打印摘要**（纯检测，不落盘）。

见 ``docs/PR-REPORT-CHAT-DATASET-EXPORT-2026-11-07.md``。
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .session_store import SessionStore


def _default_config_dir() -> Path:
    """桌宠默认数据目录（与 Config 同一口径：``<base>/dsh-pet-standalone``）。"""
    from .. import config as _cfg

    return _cfg._default_base() / _cfg.APP_DIR_NAME


def iter_character_ids(store: SessionStore) -> list[str]:
    """列出 ``store.root`` 下**真正含会话 JSON** 的角色目录名（跳过 memory/archive 等）。"""
    root = Path(store.root)
    if not root.is_dir():
        return []
    ids: list[str] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if any(p.suffix == ".json" and p.name != "memory.json" for p in child.glob("*.json")):
            ids.append(child.name)
    return ids


def load_sessions(
    config_dir: Path | str,
    instance_id: str = "",
    character_id: str | None = None,
) -> list[Any]:
    """只读加载会话（缺省角色时自动发现所有有会话的角色）；返回按更新时间倒序。"""
    store = SessionStore(config_dir, instance_id)
    ids = [str(character_id)] if character_id else iter_character_ids(store)
    sessions: list[Any] = []
    for cid in ids:
        sessions.extend(store.list(cid))
    return sessions


def _parse_iso(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def summarize(sessions: Iterable[Any]) -> dict[str, Any]:
    """把会话聚合成"可获取性 + 体量"的检测摘要（不导出正文）。"""
    roles: Counter[str] = Counter()
    chars: set[str] = set()
    total = 0
    times: list[datetime] = []
    session_count = 0
    for sess in sessions or []:
        session_count += 1
        chars.add(str(getattr(sess, "character_id", "") or ""))
        for msg in getattr(sess, "messages", []) or []:
            role = str(getattr(msg, "role", "") or "")
            if not str(getattr(msg, "content", "") or "").strip():
                continue  # 空正文不计（与导出、归档同口径）
            roles[role] += 1
            total += 1
            stamp = _parse_iso(str(getattr(msg, "created_at", "") or ""))
            if stamp is not None:
                times.append(stamp)
    return {
        "characters": sorted(c for c in chars if c),
        "sessions": session_count,
        "messages": total,
        "roles": dict(roles),
        # 可配对训练轮：一轮问答 = 一条 user + 一条 assistant，取较少的一方。
        "pairs": min(roles.get("user", 0), roles.get("assistant", 0)),
        "first": min(times).isoformat() if times else "",
        "last": max(times).isoformat() if times else "",
    }


def conversations_from_sessions(
    sessions: Iterable[Any],
    *,
    include_system: bool = True,
    min_turns: int = 1,
) -> list[dict[str, Any]]:
    """会话 → 训练样本（``messages`` 里逐条 ``{role, content}``）。

    - ``include_system``：把会话 ``system_prompt``（人格设定）作为首条 ``system`` 带上。
    - 空正文消息一律剔除，不进训练样本。
    - ``min_turns``：过滤掉过短的会话（按含 system 后的总条数判定）。
    """
    out: list[dict[str, Any]] = []
    for sess in sessions or []:
        msgs = [
            {"role": str(m.role), "content": str(m.content)}
            for m in (getattr(sess, "messages", []) or [])
            if str(getattr(m, "content", "") or "").strip()
        ]
        if include_system and str(getattr(sess, "system_prompt", "") or "").strip():
            msgs = [{"role": "system", "content": str(sess.system_prompt)}] + msgs
        if len(msgs) < max(0, int(min_turns)):
            continue
        out.append({
            "character_id": str(getattr(sess, "character_id", "") or ""),
            "session_id": str(getattr(sess, "session_id", "") or ""),
            "title": str(getattr(sess, "custom_title", "") or getattr(sess, "title", "") or ""),
            "messages": msgs,
        })
    return out


def write_jsonl(conversations: Iterable[dict[str, Any]], path: Path | str) -> int:
    """逐行写训练 JSONL；含真实对话正文，权限收紧到 ``0o600``（同 archive 纪律）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for conv in conversations or []:
            handle.write(json.dumps(conv, ensure_ascii=False) + "\n")
            count += 1
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return count


def detect(config_dir: Path | str | None = None, instance_id: str = "") -> dict[str, Any]:
    """一步式检测：加载本机聊天 → 返回摘要（回答"能不能拿到、有多少"）。"""
    return summarize(load_sessions(config_dir or _default_config_dir(), instance_id))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m pet.chat.dataset",
        description="检测桌宠本地聊天可否作为训练数据来源，并可导出对话微调 JSONL（只读）。",
    )
    parser.add_argument("--config-dir", default=None, help="数据目录；省略=桌宠默认目录")
    parser.add_argument("--instance", default="", help="多开实例 ID（会话按实例分目录）")
    parser.add_argument("--character", default=None, help="只处理某角色；省略=所有有会话的角色")
    parser.add_argument("--out", default=None, help="训练 JSONL 输出路径；省略=只打印摘要不落盘")
    parser.add_argument("--no-system", action="store_true", help="样本里不带 system_prompt")
    parser.add_argument("--min-turns", type=int, default=1, help="过滤少于该条数的会话")
    args = parser.parse_args(argv)

    config_dir = args.config_dir or _default_config_dir()
    sessions = load_sessions(config_dir, args.instance, args.character)
    stats = summarize(sessions)
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    if args.out:
        conversations = conversations_from_sessions(
            sessions, include_system=not args.no_system, min_turns=args.min_turns
        )
        written = write_jsonl(conversations, args.out)
        print(f"已导出 {written} 条会话样本（共 {stats['messages']} 条消息）→ {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
