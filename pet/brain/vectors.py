# -*- coding: utf-8 -*-
"""轻量向量检索（大脑中枢的"语义路"）——对齐源 ``sidecars/memory-rag`` 的向量部分。

源项目用 Python sidecar + Chroma 存摘要/块的 embedding。桌宠是纯 PySide6，**不引
Chroma**：用一张 SQLite 表存 ``(node_id, dim, blob, meta)``，检索时把候选读进
``numpy`` 做余弦。桌宠的记忆规模（单角色几千条以内）远不需要 ANN 索引，暴力余弦
足够快且零依赖风险。

三条纪律（与源 ``embeddings.py`` 同源）：

1. **降级优先**：embedding 未配置 / 请求失败 → :class:`VectorIndex` 记一次 warning
   并把向量路置为"不可用"（:meth:`VectorIndex.search` 返回空列表），检索整体退回
   关键词/BM25 路，绝不因语义路失败而整体报错。
2. **口径即隔离**：向量与产生它的 ``model_id`` + ``dim`` 绑定；换模型 / 换维度时
   旧向量不可比，按 ``dim`` 过滤天然把不一致的候选排除（不混进同一次余弦）。
3. **原文不落这张表**：``meta`` 只存编号与统计，正文仍归存档/账本。

网络路径复用现有 provider 体系（OpenAI 兼容 ``/v1/embeddings``，与
``memory_extract``/提炼同一条 CA/代理口径），**不新建网络栈**。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

import numpy as np

from ..chat.providers import _make_ssl_context, build_browser_headers

log = logging.getLogger(__name__)

#: 缺省 embedding 维度（仅占位；真实维度以 embedder 返回值为准）。
DEFAULT_DIM = 1024
#: 一次批量送模型的文本条数（对齐源 ``batch`` 缺省 32）。
DEFAULT_BATCH = 32


class EmbeddingUnavailable(RuntimeError):
    """embedding 服务不可用：调用方据此把语义路降级为关键词路。"""


# ---------------------------------------------------------------- 纯计算：归一与余弦
def l2_normalize(matrix: Any) -> np.ndarray:
    """把 ``(n, dim)`` 逐行 L2 归一；零向量行按单位长度兜底（余弦不受影响）。

    输入统一转 ``float32``（对齐源 ``truncate_normalize``）。空输入返回 ``(0, 0)``。
    """
    m = np.asarray(matrix, dtype=np.float32)
    if m.ndim == 1:
        m = m.reshape(1, -1)
    if m.size == 0:
        return np.zeros((0, m.shape[-1] if m.ndim == 2 else 0), dtype=np.float32)
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


def cosine_sims(query: Any, matrix: Any) -> np.ndarray:
    """查询向量对一组向量的余弦（双方都先 L2 归一，点积即余弦）。

    维度不一致 → 返回空数组（调用方据此判定口径不符，不报错）。
    """
    q = np.asarray(query, dtype=np.float32).reshape(1, -1)
    m = np.asarray(matrix, dtype=np.float32)
    if m.ndim == 1:
        m = m.reshape(1, -1)
    if m.size == 0 or m.shape[1] != q.shape[1]:
        return np.zeros((0,), dtype=np.float32)
    qn = l2_normalize(q)[0]
    mn = l2_normalize(m)
    return mn @ qn


# ---------------------------------------------------------------- Embedding 客户端协议
class Embedder(Protocol):
    """桌宠内使用的最小 embedding 接口：批量文档向量 + 单条查询向量。"""

    dim: int

    def embed_docs(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def normalize_embeddings_endpoint(base_url: str, embed_path: str = "/v1/embeddings") -> str:
    """OpenAI 兼容 embedding 端点：base 已含 ``/embeddings`` 原样；带版本段补
    ``/embeddings``；否则补 ``/v1/embeddings``（与 ``normalize_chat_endpoint`` 同法）。"""
    base = str(base_url or "").strip().rstrip("/")
    path = str(embed_path or "/v1/embeddings").strip()
    path = path if path.startswith("/") else "/" + path
    if base.endswith("/embeddings"):
        return base
    if path == "/v1/embeddings" and re.search(r"/v\d+$", base):
        return base + "/embeddings"
    return base + path


class ApiEmbedder:
    """OpenAI 兼容的 embedding API（``POST {base}/embeddings``）。

    任何网络/格式问题都收敛成 :class:`EmbeddingUnavailable`（异常原文只写类别与状态
    码，**绝不带请求正文或密钥**，对齐源 ``ApiEmbedder._post``）。密钥由调用方传入
    （桌宠侧来自 ``ProviderConfig.api_key`` / ``SecretStore``），本类不落盘、不读环境变量。
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str = "",
        dim: int = DEFAULT_DIM,
        timeout: float = 30.0,
        verify_ssl: bool = True,
        batch: int = DEFAULT_BATCH,
        embed_path: str = "/v1/embeddings",
    ) -> None:
        if not str(model or "").strip():
            raise EmbeddingConfigError("embedding model 未配置")
        if int(dim) <= 0:
            raise EmbeddingConfigError("embedding dim 必须是正整数")
        self.base_url = str(base_url or "").strip()
        self.model = str(model).strip()
        self.dim = int(dim)
        self.api_key = str(api_key or "")
        self.timeout = float(timeout)
        self.verify_ssl = bool(verify_ssl)
        self.batch = max(1, int(batch))
        self.endpoint = normalize_embeddings_endpoint(self.base_url, embed_path)
        self.model_id = f"api:{self.model}|dim={self.dim}"

    def _post(self, texts: list[str]) -> np.ndarray:
        body: dict[str, Any] = {"model": self.model, "input": texts, "encoding_format": "float"}
        headers = build_browser_headers({"Content-Type": "application/json"})
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            self.endpoint, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout,
                                        context=_make_ssl_context(self.verify_ssl)) as resp:
                raw = resp.read(8 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            # 响应正文可能回显输入原文：只报状态码
            raise EmbeddingUnavailable(f"http {exc.code}") from None
        except (urllib.error.URLError, OSError):
            raise EmbeddingUnavailable("network error") from None
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
            data = sorted(payload["data"], key=lambda d: int(d["index"]))
            vecs = [list(d["embedding"]) for d in data]
        except (KeyError, TypeError, ValueError):
            raise EmbeddingUnavailable("响应格式不对") from None
        if len(vecs) != len(texts):
            raise EmbeddingUnavailable("返回条数与输入不符")
        if any(len(v) < self.dim for v in vecs):
            raise EmbeddingUnavailable("返回向量短于 dim")
        return np.asarray([v[:self.dim] for v in vecs], dtype=np.float32)

    def embed_docs(self, texts: Sequence[str]) -> list[list[float]]:
        items = [str(t or "") for t in texts]
        if not items:
            return []
        parts = [self._post(items[i:i + self.batch]) for i in range(0, len(items), self.batch)]
        matrix = np.vstack(parts) if len(parts) > 1 else parts[0]
        return l2_normalize(matrix).tolist()

    def embed_query(self, text: str) -> list[float]:
        matrix = self._post([str(text or "")])
        return l2_normalize(matrix)[0].tolist()


class EmbeddingConfigError(ValueError):
    """embedding 配置本身不合法（缺 model / dim 非正）：构造时直接报错，不降级。"""


class NullEmbedder:
    """占位实现：永远"不可用"。用于未配置语义路时保持接口一致而不发任何请求。"""

    def __init__(self, reason: str = "未配置 embedding") -> None:
        self.dim = 0
        self.model_id = f"null:{reason}"
        self.reason = reason

    def embed_docs(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbeddingUnavailable(self.reason)

    def embed_query(self, text: str) -> list[float]:
        raise EmbeddingUnavailable(self.reason)


# ---------------------------------------------------------------- SQLite 向量存储
class VectorStore:
    """``(node_id, dim, blob, meta)`` 的 SQLite 向量表 + numpy 暴力余弦。

    ``node_id`` 是不透明编号（条目 id / 话题块 key），调用方自己维护与正文的对应。
    存储用 ``float32`` 字节，读时按当前查询维度过滤（口径不符的候选不参与余弦）。
    """

    def __init__(self, db_path) -> None:
        self._path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------ 连接 / 建表
    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS vectors ("
            "node_id TEXT PRIMARY KEY, dim INTEGER NOT NULL, "
            "blob BLOB NOT NULL, meta TEXT NOT NULL DEFAULT '')"
        )
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ------------------------------------------------------------ 写
    def upsert(self, node_id: str, vector: Sequence[float], meta: object = "") -> None:
        arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        payload = sqlite3.Binary(arr.tobytes())
        meta_text = meta if isinstance(meta, str) else json.dumps(meta, ensure_ascii=False)
        conn = self._connect()
        conn.execute(
            "INSERT INTO vectors(node_id, dim, blob, meta) VALUES(?,?,?,?) "
            "ON CONFLICT(node_id) DO UPDATE SET dim=excluded.dim, blob=excluded.blob, "
            "meta=excluded.meta",
            (str(node_id), int(arr.shape[0]), payload, meta_text))
        conn.commit()

    def remove(self, node_id: str) -> None:
        conn = self._connect()
        conn.execute("DELETE FROM vectors WHERE node_id=?", (str(node_id),))
        conn.commit()

    def clear(self) -> None:
        conn = self._connect()
        conn.execute("DELETE FROM vectors")
        conn.commit()

    # ------------------------------------------------------------ 读 / 检索
    def count(self) -> int:
        conn = self._connect()
        row = conn.execute("SELECT COUNT(*) FROM vectors").fetchone()
        return int(row[0]) if row else 0

    def query(self, vector: Sequence[float], top_k: int = 20) -> list[tuple[str, float]]:
        """对全部候选做余弦，返回 ``[(node_id, cosine)]`` 降序（截到 ``top_k``）。

        维度与查询不符的行直接跳过（换模型/换维度的旧向量不参与本次余弦，避免混算）。
        空库或维度全不匹配 → 空列表。
        """
        q = np.asarray(vector, dtype=np.float32).reshape(-1)
        want_dim = int(q.shape[0])
        if want_dim == 0:
            return []
        conn = self._connect()
        ids: list[str] = []
        rows: list[np.ndarray] = []
        for node_id, dim, blob in conn.execute(
                "SELECT node_id, dim, blob FROM vectors WHERE dim=?", (want_dim,)):
            arr = np.frombuffer(bytes(blob), dtype=np.float32)
            if arr.shape[0] != want_dim:
                continue
            ids.append(str(node_id))
            rows.append(arr)
        if not rows:
            return []
        sims = cosine_sims(q, np.vstack(rows))
        order = np.argsort(-sims)[: max(0, int(top_k))]
        return [(ids[int(i)], float(sims[int(i)])) for i in order if sims[int(i)] > 0.0]


# ---------------------------------------------------------------- 编排：embedder + store
class VectorIndex:
    """把 :class:`Embedder` 与 :class:`VectorStore` 组装成"可降级"的语义路。

    - ``embedder`` 为 :class:`NullEmbedder` 或调用抛 :class:`EmbeddingUnavailable`
      → 语义路不可用，:meth:`search` 返回空列表（调用方据此退回关键词路）；
    - 索引失败（网络异常）只跳过这一条并告警一次，不影响别条、绝不抛回主逻辑。
    """

    def __init__(
        self,
        store: VectorStore,
        embedder: Embedder | None = None,
        *,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._warned = False
        self._log = log_fn or log.warning

    @property
    def available(self) -> bool:
        return self._embedder is not None and not isinstance(self._embedder, NullEmbedder)

    def _warn_once(self, message: str) -> None:
        if not self._warned:
            self._warned = True
            try:
                self._log(message)
            except Exception:  # noqa: BLE001 - 告警本身失败也不能影响主逻辑
                pass

    def index(self, node_id: str, text: str, meta: object = "") -> bool:
        """为一条编号建向量；未配置/失败 → 返回 False（不抛、不落半条）。"""
        if not self.available or not str(text or "").strip():
            return False
        try:
            vectors = self._embedder.embed_docs([text])  # type: ignore[union-attr]
        except EmbeddingUnavailable as exc:
            self._warn_once(f"向量索引降级（语义路不可用）：{exc}")
            return False
        except Exception:  # noqa: BLE001 - 任何 embedder 异常都只降级
            self._warn_once("向量索引降级（embedding 异常）")
            return False
        if not vectors:
            return False
        self._store.upsert(node_id, vectors[0], meta)
        return True

    def search(self, query: str, top_k: int = 20) -> list[tuple[str, float]]:
        """语义检索：返回 ``[(node_id, cosine)]``；不可用或异常 → 空列表。"""
        if not self.available or not str(query or "").strip():
            return []
        try:
            qv = self._embedder.embed_query(query)  # type: ignore[union-attr]
        except EmbeddingUnavailable as exc:
            self._warn_once(f"向量检索降级（语义路不可用）：{exc}")
            return []
        except Exception:  # noqa: BLE001 - 检索异常只丢这一路
            self._warn_once("向量检索降级（embedding 异常）")
            return []
        return self._store.query(qv, top_k)

    def remove(self, node_id: str) -> None:
        self._store.remove(node_id)


__all__ = [
    "ApiEmbedder",
    "EmbeddingConfigError",
    "EmbeddingUnavailable",
    "NullEmbedder",
    "VectorIndex",
    "VectorStore",
    "cosine_sims",
    "l2_normalize",
    "normalize_embeddings_endpoint",
]
