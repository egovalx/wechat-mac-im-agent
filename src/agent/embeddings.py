"""Local cache for embeddings of active FAQ rows."""

import hashlib
import logging
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import numpy as np

from .memory import sensitive_text
from .providers import PROVIDERS
from .settings import ROOT, Settings


LOG = logging.getLogger(__name__)
BATCH_SIZE = 10


def _document_text(row):
    return "\n".join([row["title"], row.get("question", ""), *row["keywords"], row["answer"]])[:2400]


def _unit_vector(values):
    vector = np.asarray(values, dtype="<f4")
    norm = np.linalg.norm(vector)
    if vector.ndim != 1 or not np.isfinite(norm) or norm <= 0:
        raise ValueError("收到无效向量")
    return vector / norm


class KnowledgeEmbeddings:
    def __init__(self, path: Path, model: str, client, min_score: float):
        self.path = path
        self.model = model
        self.client = client
        self.min_score = min_score
        self._lock = threading.Lock()
        self._pending_rows = None
        self._index_worker_running = False

    @classmethod
    def from_settings(cls, cfg: Settings):
        if not cfg.embedding_model or not cfg.embedding_key:
            return None
        from openai import OpenAI

        client = OpenAI(
            api_key=cfg.embedding_key, base_url=PROVIDERS["qwen"].endpoint,
            timeout=min(cfg.timeout, 4), max_retries=0,
        )
        return cls(ROOT / "data" / "agent" / "knowledge_embeddings.sqlite3", cfg.embedding_model, client, cfg.embedding_min_score)

    def _embed(self, texts):
        result = self.client.embeddings.create(
            model=self.model, input=texts, encoding_format="float",
        )
        if sorted(item.index for item in result.data) != list(range(len(texts))):
            raise ValueError("向量服务返回的条数或顺序异常")
        return [_unit_vector(item.embedding) for item in sorted(result.data, key=lambda item: item.index)]

    def _documents(self, rows):
        documents = {}
        for row in rows:
            text = _document_text(row)
            if not sensitive_text(text):
                documents[hashlib.sha256(text.encode("utf-8")).hexdigest()] = (row["title"], text)
        return documents

    def _cached(self, db, documents):
        cached = {}
        for digest in documents:
            row = db.execute("SELECT vector FROM embeddings WHERE model=? AND digest=?", (self.model, digest)).fetchone()
            if row:
                cached[digest] = np.frombuffer(row[0], dtype="<f4")
        return cached

    def index(self, rows):
        """Persist missing vectors, reusing cached vectors across reloads and sessions."""
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        documents = self._documents(rows)
        with closing(sqlite3.connect(self.path, timeout=0.5)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (model TEXT, digest TEXT, vector BLOB, PRIMARY KEY (model, digest))")
            cached = self._cached(db, documents)
            pending = [digest for digest in documents if digest not in cached]
            for start in range(0, len(pending), BATCH_SIZE):
                batch = pending[start:start + BATCH_SIZE]
                vectors = self._embed([documents[digest][1] for digest in batch])
                with db:
                    db.executemany(
                        "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?)",
                        [(self.model, digest, vector.tobytes()) for digest, vector in zip(batch, vectors)],
                    )
        return len(pending)

    def index_in_background(self, rows):
        with self._lock:
            self._pending_rows = list(rows)
            if self._index_worker_running:
                return
            self._index_worker_running = True
        threading.Thread(target=self._index_pending, daemon=True).start()

    def _index_pending(self):
        while True:
            with self._lock:
                rows, self._pending_rows = self._pending_rows, None
                if rows is None:
                    self._index_worker_running = False
                    return
            refresh_embeddings(self, rows)

    def search(self, rows, query: str, limit: int):
        if sensitive_text(query) or not self.path.is_file():
            return []
        try:
            documents = self._documents(rows)
            with closing(sqlite3.connect(self.path, timeout=0.2)) as db:
                cached = self._cached(db, documents)
            if not cached:
                return []
            vector, = self._embed([query])
            ranked = [
                (float(vector @ doc), documents[digest][0])
                for digest, doc in cached.items() if doc.shape == vector.shape
            ]
            return [title for score, title in sorted(ranked, reverse=True) if score >= self.min_score][:limit]
        except Exception as exc:
            LOG.warning("向量召回不可用，继续使用原检索流程 (%s)", type(exc).__name__)
            return []


def refresh_embeddings(vectors, rows):
    if vectors is not None:
        try:
            vectors.index(rows)
        except Exception as exc:
            LOG.warning("知识库已保存，向量更新失败 (%s)", type(exc).__name__)
