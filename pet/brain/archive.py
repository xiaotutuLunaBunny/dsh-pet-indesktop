# -*- coding: utf-8 -*-
"""聊天存档（海马体写入的"原料"层）——对齐源 ``src/long-memory.js`` 的存档部分。

桌宠本地对话记录（``SessionStore`` 里的收发消息）按角色、按月追加成只读原料，
落到 ``<config_dir>/sessions[-实例]/<character_id>/archive/<YYYY-MM>.jsonl``。
这是**永久、只追加**的原始素材：话题切块 / 摘要 / 实体提炼（见
:mod:`pet.brain.distill`）都从这里取，删会话也不动它（除非显式墓碑）。

不接 QQ——原料就是桌宠自己的本地对话（用户已确认）。

三条硬纪律（与源项目、与 ``pet/chat/memory.py`` 同源）：

1. **幂等**：同一条消息（按 ``message_id``）只入档一次；重复调用不产生新行。
   判重靠"月文件本身就是真相 + ``_index.json`` 只是偏移缓存"——缓存丢了能扫盘重建。
2. **写盘前脱敏**：正文先过 :func:`pet.brain.privacy.redact_tokens`，空正文不入档。
3. **删除用等长墓碑**：不真删行（会打乱后续行的字节偏移，破坏按 ``msg:N`` 编号的
   回放/关联定位），而是把那一行原地改写成等长的 ``{"id":..,"del":true}``，用尾部
   空格补齐到原字节数——行号与所有后续偏移恒定不变。

锁纪律照抄 ``pet/chat/memory.py``：可重入宽锁 + 本地 I/O 窄锁 + QLockFile 跨进程
（``pet/proactive/memory`` 的三件套），"读失败"与"没有条目"严格区分。

本模块禁止 import Qt（QLockFile 例外，与 memory.py 一致从 PySide6.QtCore 取）。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QLockFile

from ..proactive.memory import (
    DEFAULT_LOCK_TIMEOUT_MS,
    _io_lock_for,
    _lock_for,
    lock_path_for,
)
from ..chat.session_store import SessionStore
from .privacy import redact_tokens

log = logging.getLogger(__name__)

#: 参与存档的角色（桌宠本地对话只有 user/assistant；system 是提示词不入档）。
_ARCHIVE_ROLES = frozenset({"user", "assistant"})
#: 单条正文写盘前的字节上限（防御超长粘贴撑爆月文件；回放按编号取时同样受限）。
_MAX_TEXT_CHARS = 4000
#: 可提取度：入档即写的最小正文长度（strip 后为 0 直接跳过）。
_INDEX_NAME = "_index.json"


def _month_key(created_at: str, fallback: datetime) -> str:
    """从消息 ISO 时间戳取 ``YYYY-MM``；解析失败按 fallback 的月份。"""
    try:
        moment = datetime.fromisoformat(str(created_at))
    except (TypeError, ValueError):
        return f"{fallback.year:04d}-{fallback.month:02d}"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone()
    return f"{local.year:04d}-{local.month:02d}"


def _line_bytes(record: dict[str, Any]) -> bytes:
    """一条存档记录 → 一行字节（UTF-8、不转义中文、结尾带换行）。"""
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class ChatArchiver:
    """按角色的本地对话存档器（读只读原料、追加、墓碑；无网络、无模型）。"""

    def __init__(
        self,
        config_dir,
        instance_id: str = "",
        *,
        now: Callable[[], datetime] | None = None,
        redact: Callable[[str], str] = redact_tokens,
        lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
        emit: Callable[[str, dict], Any] | None = None,
    ) -> None:
        self._store = SessionStore(config_dir, instance_id)
        self.sessions_root = self._store.root
        self._now = now or (lambda: datetime.now().astimezone())
        self._redact = redact
        self._lock_timeout_ms = max(1, int(lock_timeout_ms))
        # 事件上报接缝（Phase 0 总线的 emit）：None = 不发事件（保持纯函数、可测）。
        self._emit = emit

    # ------------------------------------------------------------ 路径
    def archive_dir(self, character_id: str) -> Path:
        return self.sessions_root / str(character_id) / "archive"

    def _index_path(self, character_id: str) -> Path:
        return self.archive_dir(character_id) / _INDEX_NAME

    # ------------------------------------------------------------ 索引（缓存）
    def _read_index(self, character_id: str) -> dict[str, dict[str, Any]]:
        path = self._index_path(character_id)
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_index(self, character_id: str, index: dict[str, dict[str, Any]]) -> None:
        path = self._index_path(character_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        finally:
            tmp_path.unlink(missing_ok=True)

    def _rebuild_index(self, character_id: str) -> dict[str, dict[str, Any]]:
        """扫全部月文件重建偏移缓存（索引丢了/损坏时的自愈路径，也是幂等真相）。"""
        index: dict[str, dict[str, Any]] = {}
        folder = self.archive_dir(character_id)
        try:
            files = sorted(p for p in folder.glob("*.jsonl") if p.is_file())
        except OSError:
            return index
        for file_path in files:
            try:
                with file_path.open("rb") as handle:
                    offset = 0
                    for raw in handle:
                        line_len = len(raw)
                        try:
                            rec = json.loads(raw.decode("utf-8").strip())
                        except (ValueError, UnicodeDecodeError):
                            offset += line_len
                            continue
                        if isinstance(rec, dict) and rec.get("id"):
                            index[str(rec["id"])] = {
                                "f": file_path.name,
                                "off": offset,
                                "len": line_len,
                                "sid": str(rec.get("sid", "")),
                                "del": bool(rec.get("del")),
                            }
                        offset += line_len
            except OSError:
                continue
        return index

    def _ensure_index(self, character_id: str) -> dict[str, dict[str, Any]]:
        index = self._read_index(character_id)
        if index:
            return index
        return self._rebuild_index(character_id)

    # ------------------------------------------------------------ 追加
    def archive_character(self, character_id: str) -> int:
        """把该角色所有会话里"没见过"的消息按月追加；返回本次新增条数。

        整段（读索引 → 追加 → 写索引）在一次跨进程锁内完成，与别的进程/窗口的
        存档写入互斥。读会话失败（``SessionStore`` 内部已吞异常返回空列表）按
        "没有可归档内容"处理，不动已有档案。
        """
        added = 0
        sessions = self._store.list(str(character_id))
        if not sessions:
            return 0
        wide = _lock_for(self._index_path(character_id))
        qlock = QLockFile(str(lock_path_for(self._index_path(character_id))))
        with wide:
            try:
                self._index_path(character_id).parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.warning("聊天存档目录创建失败: %s (%s)", character_id, exc)
                return 0
            if not qlock.tryLock(self._lock_timeout_ms):
                log.warning("聊天存档跨进程锁超时，本次不归档: %s", character_id)
                return 0
            try:
                index = self._ensure_index(character_id)
                for session in sessions:
                    for message in getattr(session, "messages", []) or []:
                        if self._archive_one(character_id, str(session.session_id), message, index):
                            added += 1
                if added:
                    self._write_index(character_id, index)
            finally:
                qlock.unlock()
        if added and self._emit is not None:
            self._safe_emit("archive", {"key": f"char:{character_id}", "n": {"items": added}})
        return added

    def _safe_emit(self, event_type: str, payload: dict) -> None:
        """事件上报走注入的总线接缝；上报失败只告警，绝不影响存档主逻辑。"""
        try:
            self._emit(event_type, payload)
        except Exception as error:  # noqa: BLE001 - 旁路上报绝不抛回调用方
            log.warning("聊天存档事件上报失败（已忽略）：%s", type(error).__name__)

    def _archive_one(
        self,
        character_id: str,
        session_id: str,
        message,
        index: dict[str, dict[str, Any]],
    ) -> bool:
        msg_id = str(getattr(message, "message_id", "") or "").strip()
        role = str(getattr(message, "role", "") or "")
        if not msg_id or role not in _ARCHIVE_ROLES or msg_id in index:
            return False
        text = self._redact(str(getattr(message, "content", "") or ""))[:_MAX_TEXT_CHARS]
        if not text.strip():
            return False  # 空正文不入档（去令牌后为空也算空）
        created_at = str(getattr(message, "created_at", "") or "")
        record = {
            "id": msg_id,
            "sid": session_id,
            "at": created_at,
            "role": role,
            "text": text,
        }
        line = _line_bytes(record)
        month = _month_key(created_at, self._now())
        file_path = self.archive_dir(character_id) / f"{month}.jsonl"
        io_lock = _io_lock_for(file_path)
        with io_lock:
            try:
                file_path.parent.mkdir(parents=True, exist_ok=True)
                existed = file_path.is_file()
                with file_path.open("ab") as handle:
                    offset = handle.tell()
                    handle.write(line)
                    handle.flush()
                    os.fsync(handle.fileno())
                if not existed:
                    try:
                        os.chmod(file_path, 0o600)
                    except OSError:
                        pass
            except OSError as exc:
                log.warning("聊天存档追加失败: %s (%s)", file_path, exc)
                return False
        index[msg_id] = {"f": file_path.name, "off": offset, "len": len(line), "sid": session_id, "del": False}
        return True

    # ------------------------------------------------------------ 墓碑
    def tombstone_message(self, character_id: str, msg_id: str) -> bool:
        """把一条消息原地改成等长墓碑（保行号/后续偏移）；返回是否改到。"""
        io_lock = _io_lock_for(self._index_path(character_id))
        wide = _lock_for(self._index_path(character_id))
        qlock = QLockFile(str(lock_path_for(self._index_path(character_id))))
        with wide:
            if not qlock.tryLock(self._lock_timeout_ms):
                log.warning("聊天存档跨进程锁超时，本次不墓碑: %s", msg_id)
                return False
            try:
                index = self._ensure_index(character_id)
                meta = index.get(str(msg_id))
                if meta is None or meta.get("del"):
                    return False
                file_path = self.archive_dir(character_id) / str(meta["f"])
                with io_lock:
                    ok = self._rewrite_tombstone(file_path, int(meta["off"]), int(meta["len"]), str(msg_id))
                if ok:
                    meta["del"] = True
                    self._write_index(character_id, index)
                return ok
            finally:
                qlock.unlock()

    @staticmethod
    def _rewrite_tombstone(file_path: Path, offset: int, length: int, msg_id: str) -> bool:
        tomb = _line_bytes({"id": msg_id, "del": True})
        if len(tomb) > length:
            # 原行比墓碑还短（理论上不会：正式记录含 sid/at/role/text）——
            # 无法等长回写就放弃，绝不动别的行。
            log.warning("聊天存档墓碑无法等长回写（原行 %d < 墓碑 %d）: %s", length, len(tomb), file_path)
            return False
        padded = tomb[:-1] + b" " * (length - len(tomb)) + b"\n"
        try:
            with file_path.open("rb+") as handle:
                handle.seek(offset)
                handle.write(padded)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            log.warning("聊天存档墓碑写失败: %s (%s)", file_path, exc)
            return False
        return True

    def tombstone_session(self, character_id: str, session_id: str) -> int:
        """把一个会话的全部存档消息墓碑化（会话被删时调用）；返回处理条数。"""
        ids = [
            msg_id
            for msg_id, meta in self._ensure_index(character_id).items()
            if not meta.get("del") and str(meta.get("sid", "")) == str(session_id)
        ]
        done = 0
        for msg_id in ids:
            if self.tombstone_message(character_id, msg_id):
                done += 1
        return done

    # ------------------------------------------------------------ 读取（回放 / 提炼原料）
    def iter_records(self, character_id: str) -> list[dict[str, Any]]:
        """按时间（行序即追加序，月文件按名升序）读全部**未墓碑**存档记录。

        回放与话题切块都吃这个。损坏行静默跳过（原料只读，坏行不影响好行）。
        """
        folder = self.archive_dir(character_id)
        out: list[dict[str, Any]] = []
        try:
            files = sorted(p for p in folder.glob("*.jsonl") if p.is_file())
        except OSError:
            return out
        for file_path in files:
            try:
                text = file_path.read_text(encoding="utf-8")
            except (OSError, ValueError):
                continue
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and not rec.get("del"):
                    out.append(rec)
        return out


__all__ = ["ChatArchiver"]
