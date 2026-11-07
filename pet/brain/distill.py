# -*- coding: utf-8 -*-
"""话题切块 + 摘要提炼（海马体 → 长期记忆库/神经图谱）——对齐源 ``long-memory.js``。

从聊天存档（:mod:`pet.brain.archive`）取原料，按**时间间隔**与**话题变化**切成话题
块，再用现有 provider 的非流式 JSON 路径（与 ``memory_extract`` 同一条网络通道，
**不新建网络层**）为每块产出：一句摘要 + 实体 + 关系 + 账本候选。原文未变的块按内容
哈希复用旧摘要，绝不重复请求。

静默与降级纪律（与提炼/存档同源）：

- 提炼只在后台跑（由 Phase 5 门控的定时回路调度），本模块本身**不起线程**；
- 任一块失败（网络异常 / 解析不出）只跳过那块并告警，不影响别的块，绝不整体抛；
- 原文没变的块命中哈希缓存 → 直接复用，不发请求；
- 账本候选经 ``ChatMemory.apply_ops`` 落进四层记忆（自动来源 ``source="auto"``），
  带 ``cat``/``person``/``due``/``core`` 账本字段。

本模块允许 import Qt（间接经 ChatMemory），但自身不构造 QTimer/线程。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..chat.memory import ChatMemory
from ..chat.memory_recall import extract_keywords
from .archive import ChatArchiver
from .graph import chunk_node, entity_node, summary_node
from .ledger import KINDS, normalize_cat

log = logging.getLogger(__name__)

#: 话题块切分阈值：相邻消息间隔超过它 → 断块。
DEFAULT_GAP_MINUTES = 45
#: 关键词 Jaccard 低于它 → 判定话题变化断块。
DEFAULT_TOPIC_SIM = 0.12
#: 单块最多消息数 / 送模型的正文字符上限（成本控制）。
_MAX_CHUNK_MSGS = 40
_MAX_TRANSCRIPT_CHARS = 2400
#: 每块最多实体 / 关系 / 账本候选数。
_MAX_ENTITIES = 12
_MAX_RELATIONS = 12
_MAX_LEDGER = 6
#: 摘要 / 账本正文长度上限。
_SUMMARY_CHARS = 120
_LEDGER_TEXT_CHARS = 200

#: cat → 记忆层（账本候选落到四层里的哪一层）。
_CAT_TO_LAYER = {
    "trait": "user",     # 长期倾向按恒定注入的用户层
    "fact": "fact",
    "event": "fact",
    "pending": "topic",  # 未了结约定是进行中的话题
    "note": "fact",
}

_DISTILL_SYSTEM = (
    "你是对话记忆整理助手。阅读一段桌宠与用户的连续对话，抽取结构化的长期记忆，"
    "只输出严格 JSON 对象，不要任何解释或代码围栏。字段：\n"
    '{"summary": "一句话概括这段在聊什么（≤40字）",\n'
    ' "entities": ["出现的人/地点/事物名，短词"],\n'
    ' "relations": [["主体", "关系", "客体"]],\n'
    ' "ledger": [{"cat":"trait|fact|event|pending|note","text":"一句第三人称事实",'
    '"person":"相关人名或留空","due":"YYYY-MM-DD（仅约定到期，否则留空）",'
    '"core":true|false}]}\n'
    "规则：summary 必须非空；ledger 只记值得长期记住的、关于用户或其谈论之人的事实，"
    "宁缺毋滥（没有就返回空数组）；core 表示极重要、永不应淡忘；"
    "寒暄/一次性请求不进 ledger。"
)

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


# ---------------------------------------------------------------- 纯函数：切块与解析
def _moment(created_at: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(created_at))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.now().astimezone().tzinfo)


def _keyword_jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def chunk_records(
    records: list[dict[str, Any]],
    *,
    gap_minutes: int = DEFAULT_GAP_MINUTES,
    topic_sim: float = DEFAULT_TOPIC_SIM,
    max_msgs: int = _MAX_CHUNK_MSGS,
) -> list[list[dict[str, Any]]]:
    """把有序存档记录切成话题块（时间断档 / 话题变化 / 超限三种边界）。纯函数。"""
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    window_keywords: set[str] = set()
    prev_moment: datetime | None = None

    def flush() -> None:
        nonlocal window_keywords, prev_moment
        if current:
            chunks.append(list(current))
            current.clear()
        window_keywords = set()
        prev_moment = None

    for rec in records:
        text = str(rec.get("text") or "")
        if not text.strip():
            continue
        moment = _moment(rec.get("at"))
        break_by_time = (
            current is not None and bool(current) and moment is not None
            and prev_moment is not None
            and (moment - prev_moment).total_seconds() > gap_minutes * 60
        )
        keywords = set(extract_keywords(text))
        break_by_topic = bool(current) and _keyword_jaccard(window_keywords, keywords) < topic_sim
        if (break_by_time or break_by_topic) and current:
            flush()
        current.append(rec)
        window_keywords |= keywords
        if moment is not None:
            prev_moment = moment
        if len(current) >= max_msgs:
            flush()
    if current:
        chunks.append(list(current))
    return chunks


def chunk_text_hash(chunk: list[dict[str, Any]]) -> str:
    """块内容哈希（原文不变即同哈希 → 复用旧摘要）。"""
    joined = "\n".join(f"{r.get('role')}:{r.get('text')}" for r in chunk)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _clean_entity(name: object) -> str:
    text = str(name or "").strip()
    return text[:24]


def parse_distill(raw: str) -> dict[str, Any]:
    """容错解析模型输出为结构化块；失败返回空壳（summary 空 → 调用方跳过采纳）。

    先 ``json.loads`` 整串，失败再截首个 ``{`` 到末个 ``}``（模型包了废话的形态）。
    逐字段护栏：summary 截断、entities/relations/ledger 去空去冗、cat 归一、due 只认
    ISO 日期前缀、core 强制布尔。
    """
    text = _FENCE_RE.sub("", str(raw or "").strip())
    data: Any = None
    for candidate in (text, _brace_slice(text)):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            break
        except ValueError:
            continue
    if not isinstance(data, dict):
        return {"summary": "", "entities": [], "relations": [], "ledger": []}
    summary = str(data.get("summary") or "").strip()[:_SUMMARY_CHARS]
    entities: list[str] = []
    for item in (data.get("entities") or [])[:_MAX_ENTITIES * 2]:
        name = _clean_entity(item)
        if name and name not in entities:
            entities.append(name)
        if len(entities) >= _MAX_ENTITIES:
            break
    relations: list[list[str]] = []
    for item in (data.get("relations") or [])[:_MAX_RELATIONS * 2]:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        a, rel, b = (_clean_entity(x) for x in item)
        if a and rel and b:
            relations.append([a, rel[:24], b])
        if len(relations) >= _MAX_RELATIONS:
            break
    ledger: list[dict[str, Any]] = []
    for item in (data.get("ledger") or [])[:_MAX_LEDGER * 2]:
        if not isinstance(item, dict):
            continue
        fact = str(item.get("text") or "").strip()[:_LEDGER_TEXT_CHARS]
        if not fact:
            continue
        entry: dict[str, Any] = {
            "cat": normalize_cat(item.get("cat")),
            "text": fact,
            "person": _clean_entity(item.get("person")),
            "core": bool(item.get("core")),
        }
        due = str(item.get("due") or "").strip()
        if _ISO_DATE_RE.match(due):
            entry["due"] = due[:10]
        ledger.append(entry)
        if len(ledger) >= _MAX_LEDGER:
            break
    return {"summary": summary, "entities": entities[:_MAX_ENTITIES],
            "relations": relations[:_MAX_RELATIONS], "ledger": ledger[:_MAX_LEDGER]}


def _brace_slice(text: str) -> str:
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else ""


def ledger_ops(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """账本候选 → ``ChatMemory.apply_ops`` 可吃的 ops（带 cat/person/due/core + keywords）。"""
    ops: list[dict[str, Any]] = []
    for item in parsed.get("ledger") or []:
        cat = item.get("cat") if item.get("cat") in KINDS else "fact"
        op: dict[str, Any] = {
            "op": "ADD",
            "text": item["text"],
            "layer": _CAT_TO_LAYER.get(cat, "fact"),
            "cat": cat,
            "keywords": extract_keywords(item["text"], limit=12),
        }
        if item.get("person"):
            op["person"] = item["person"]
        if item.get("due"):
            op["due"] = item["due"]
        if item.get("core"):
            op["core"] = True
        ops.append(op)
    return ops


# ---------------------------------------------------------------- 蒸馏器
class ChunkDistiller:
    """话题切块 + 摘要提炼的编排器（读存档 → 切块 → 逐块（缓存或）提炼 → 采纳）。"""

    def __init__(
        self,
        config_dir,
        instance_id: str = "",
        *,
        archiver: ChatArchiver | None = None,
        complete: Callable[[list[dict[str, str]]], str] | None = None,
        emit: Callable[[str, dict], Any] | None = None,
        gap_minutes: int = DEFAULT_GAP_MINUTES,
        topic_sim: float = DEFAULT_TOPIC_SIM,
    ) -> None:
        self._root = Path(config_dir)
        self._instance_id = instance_id
        self._archive = archiver or ChatArchiver(config_dir, instance_id, emit=emit)
        self._complete = complete
        self._emit = emit
        self._gap_minutes = gap_minutes
        self._topic_sim = topic_sim

    # ------------------------------------------------------------ 存储
    def _store_path(self, character_id: str) -> Path:
        return self._root / "brain" / "chunks" / f"{character_id}.json"

    def _load_store(self, character_id: str) -> dict[str, Any]:
        path = self._store_path(character_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"chunks": {}}
        if isinstance(raw, dict) and isinstance(raw.get("chunks"), dict):
            return raw
        return {"chunks": {}}

    def _save_store(self, character_id: str, store: dict[str, Any]) -> None:
        path = self._store_path(character_id)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
            Path(tmp).replace(path)
            try:
                path.chmod(0o600)
            except OSError:
                pass
        except OSError as exc:
            log.warning("话题块存储写失败: %s (%s)", path, exc)

    def _memory(self, character_id: str) -> ChatMemory:
        from ..chat.memory import memory_path

        return ChatMemory(memory_path(self._root, self._instance_id, character_id))

    # ------------------------------------------------------------ 编排
    def distill_character(self, character_id: str, *, apply_ledger: bool = True) -> dict[str, int]:
        """对某角色存档做一轮切块 + 提炼；返回 ``{new, reused, distilled, adopted}``。

        ``complete`` 未注入（无网络/模型）时只做切块与缓存复用，不发请求、不采纳。
        逐块失败只跳过那块。
        """
        stats = {"new": 0, "reused": 0, "distilled": 0, "adopted": 0}
        records = self._archive.iter_records(character_id)
        if not records:
            return stats
        store = self._load_store(character_id)
        chunks = store["chunks"]
        changed = False
        for chunk in chunk_records(records, gap_minutes=self._gap_minutes, topic_sim=self._topic_sim):
            key = chunk_text_hash(chunk)
            existing = chunks.get(key)
            if existing is not None and existing.get("summary"):
                stats["reused"] += 1
                continue
            stats["new"] += 1
            if self._complete is None:
                continue
            parsed = self._distill_one(chunk, key)
            if parsed is None:
                continue
            stats["distilled"] += 1
            msg_ids = [str(r.get("id")) for r in chunk if r.get("id")]
            chunks[key] = {
                "summary": parsed["summary"],
                "entities": parsed["entities"],
                "relations": parsed["relations"],
                "ledger": parsed["ledger"],
                "msgs": msg_ids[:200],
                "at": datetime.now().astimezone().isoformat(),
            }
            changed = True
            if apply_ledger and parsed["ledger"]:
                ops = ledger_ops(parsed)
                if ops and self._memory(character_id).apply_ops(ops, source="auto"):
                    stats["adopted"] += len(ops)
                    self._safe_emit("remember", {
                        "key": f"char:{character_id}", "nodes": [chunk_node(key)],
                        "n": {"items": len(ops)},
                    })
        if changed:
            self._save_store(character_id, store)
        return stats

    def _distill_one(self, chunk: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
        transcript = _transcript(chunk)
        messages = [
            {"role": "system", "content": _DISTILL_SYSTEM},
            {"role": "user", "content": f"【对话片段】\n{transcript}\n\n请输出结构化 JSON 对象。"},
        ]
        try:
            raw = self._complete(messages)
        except Exception as error:  # noqa: BLE001 - 单块网络失败只跳过这块
            log.warning("话题块提炼请求失败（跳过该块）：%s", type(error).__name__)
            return None
        parsed = parse_distill(raw)
        if not parsed["summary"]:
            return None
        self._safe_emit("rag.distill", {
            "key": None,
            "nodes": [chunk_node(key), summary_node(key)] + [entity_node(e) for e in parsed["entities"][:8]],
            "n": {"items": len(parsed["entities"]), "chars": len(transcript)},
            "e": {"kind": "distill"},
        })
        return parsed

    def _safe_emit(self, event_type: str, payload: dict) -> None:
        if self._emit is None:
            return
        try:
            self._emit(event_type, payload)
        except Exception as error:  # noqa: BLE001 - 旁路上报绝不抛回提炼主逻辑
            log.warning("话题提炼事件上报失败（已忽略）：%s", type(error).__name__)


def _transcript(chunk: list[dict[str, Any]]) -> str:
    parts = []
    used = 0
    for rec in chunk:
        line = f"{'用户' if rec.get('role') == 'user' else '桌宠'}：{rec.get('text')}"
        used += len(line)
        if used > _MAX_TRANSCRIPT_CHARS:
            break
        parts.append(line)
    return "\n".join(parts)


__all__ = ["ChunkDistiller", "chunk_records", "chunk_text_hash", "ledger_ops", "parse_distill"]
