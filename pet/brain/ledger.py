# -*- coding: utf-8 -*-
"""人物账本数据模型（长期记忆库的结构化视图）——对齐源 ``KINDS``。

在 ``pet/chat/memory.py`` 的四层扁平条目（user/fact/lesson/topic）之上，记忆脑给
每条长期记忆补一套**人物账本**语义，让"关于某人的事实/性格/事件/未了结约定"能被
分门别类地组织、到期追踪、核心豁免。所有字段都是**可选**的：老条目缺字段按读取即
兼容（不迁移、不改写老文件），只有 :mod:`pet.brain.distill` 提炼出的新条目才会带上。

条目上的账本字段（写盘由 ``ChatMemory.apply_ops`` 的 ``_clean_ledger`` 护栏）：

- ``person``：这条归属的人名/标识（缺省 = 未归人，仅本地主人或泛指）；
- ``cat``：账本类别，取值见 :data:`KINDS`；缺省按 :func:`layer_to_cat` 从层推导；
- ``due``：约定到期时间（ISO 日期/时间；仅 ``cat == "pending"`` 有意义）；
- ``core``：核心豁免标记（True = 永不自动淡忘，见代谢治理 Phase 3）；
- ``outdated_at``：被判定过期的时刻（ISO）；``archived``：软删除标记。

无 Qt、无磁盘、无网络。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

#: 账本五类（逐条对齐源 ``long-memory.js`` 的 ``KINDS``）：
#: trait 性格/长期倾向、fact 稳定事实、event 发生过的事件、pending 未了结约定、note 备注。
KINDS: tuple[str, ...] = ("trait", "fact", "event", "pending", "note")
_DEFAULT_CAT = "fact"

#: 四层 → 账本类别的读取期推导（条目没有显式 ``cat`` 时用）。
_LAYER_TO_CAT = {
    "user": "trait",     # 恒定注入的用户偏好 ≈ 长期倾向
    "fact": "fact",
    "lesson": "event",   # 教训多为"上次发生了什么" ≈ 事件
    "topic": "pending",  # 进行中的话题多带未了结意味 ≈ 约定/待办
}


def normalize_cat(value: object) -> str:
    """任意输入 → 合法 ``cat``；不认识的值一律按 ``fact``（对齐 memory.normalize_layer 口径）。"""
    text = str(value or "").strip().lower()
    return text if text in KINDS else _DEFAULT_CAT


def layer_to_cat(layer: object) -> str:
    """从记忆层推导账本类别（缺省 fact）。"""
    return _LAYER_TO_CAT.get(str(layer or "").strip().lower(), _DEFAULT_CAT)


def cat_of(entry: dict[str, Any]) -> str:
    """一条记忆的账本类别：显式 ``cat`` 优先，否则按层（``entry["layer"]``）推导。"""
    raw = entry.get("cat")
    if raw:
        return normalize_cat(raw)
    return layer_to_cat(entry.get("layer"))


def person_of(entry: dict[str, Any]) -> str:
    """一条记忆归属的人（未归人返回空串）。"""
    return str(entry.get("person") or "").strip()


def is_core(entry: dict[str, Any]) -> bool:
    """是否核心豁免（代谢治理不淡忘它）。"""
    return bool(entry.get("core"))


def is_archived(entry: dict[str, Any]) -> bool:
    """是否已软删除/归档。"""
    return bool(entry.get("archived"))


def _parse_moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment


def due_state(entry: dict[str, Any], now: datetime | None = None) -> str:
    """未了结约定的到期态：``none`` 无到期 / ``future`` 未到期 / ``due`` 已到期。

    只读，不写 ``outdated_at``（写由代谢/生活回路负责）。比较用同一带/不带时区的
    口径：``now`` 缺省取本地当前时间，``due`` 若不带时区按本地解释。
    """
    due = _parse_moment(entry.get("due"))
    if due is None:
        return "none"
    moment = now or datetime.now().astimezone()
    # 对齐时区口径：naive 一律按本地解释成 aware，避免 naive/aware 直接比较抛错。
    if due.tzinfo is None:
        due = due.astimezone()
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return "due" if due <= moment else "future"


def ledger_view(entries: list[dict[str, Any]]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """把条目按 ``person`` → ``cat`` 分组（快照/脑图用；person 空串归 ``""`` 桶）。"""
    view: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for entry in entries:
        person = person_of(entry)
        bucket = view.setdefault(person, {kind: [] for kind in KINDS})
        bucket.setdefault(cat_of(entry), []).append(entry)
    return view


__all__ = [
    "KINDS",
    "cat_of",
    "due_state",
    "is_archived",
    "is_core",
    "layer_to_cat",
    "ledger_view",
    "normalize_cat",
    "person_of",
]
