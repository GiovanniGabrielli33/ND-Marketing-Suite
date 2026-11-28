"""Semantic side of the knowledge-base retrieval.

The knowledge base is written in English and the questions arrive in Spanish (or any language), so lexical matching
needs a hand-made glossary. Multilingual embeddings remove that dependency: the question and the chunks are compared
by meaning, whatever the language.

Design (nothing here is on the critical path of the chat):
  - The chunk vectors are computed OFFLINE by scripts/build_kb_embeddings.py and committed next to the knowledge base
    (app/knowledge/_index/kb.json + kb.bin), int8-quantized: ~1 MB for the whole base, no vector store to run.
  - At question time only the question is embedded (one short API call, hard timeout) and compared in pure Python.
  - Vectors are keyed by the hash of the chunk text, so a chunk edited or added after the last build simply has no
    vector yet (lexical retrieval still finds it) instead of invalidating the whole index.
  - No key, no index, model/dimension mismatch, timeout or API error  ->  None, and the caller keeps the lexical result.
"""
from __future__ import annotations

import array
import hashlib
import json
import logging
import math
from collections import OrderedDict
from operator import mul
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

INDEX_DIR = Path(__file__).resolve().parent.parent / "knowledge" / "_index"
META_FILE = INDEX_DIR / "kb.json"
VECTORS_FILE = INDEX_DIR / "kb.bin"

BATCH_SIZE = 100            # batchEmbedContents accepts up to 100 requests per call
_QUERY_CACHE_SIZE = 256
_query_cache: "OrderedDict[str, List[float]]" = OrderedDict()


# ── vectors ─────────────────────────────────────────────────────────────────
def chunk_key(text: str) -> str:
    """Stable identity of a chunk: the vectors follow the text, not its position."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def normalize(vec: Sequence[float]) -> List[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else [0.0] * len(vec)


def quantize(vec: Sequence[float]) -> array.array:
    """Unit vector -> int8 (±127). The cosine error is well below the gap between a relevant and an unrelated chunk."""
    return array.array("b", (max(-127, min(127, round(x * 127))) for x in normalize(vec)))


# ── on-disk index ─────────────────────────────────────────────────────────────
class Index:
    def __init__(self, model: str, dims: int, keys: List[str], vectors: array.array) -> None:
        if len(vectors) != len(keys) * dims:
            raise ValueError("embedding index is truncated")
        self.model, self.dims, self.keys, self.vectors = model, dims, keys, vectors
        self._row = {k: i for i, k in enumerate(keys)}

    def scores(self, chunk_keys: Sequence[str], query_vec: Sequence[float]) -> List[Optional[float]]:
        """Cosine similarity of the query with each chunk (None where the chunk has no vector yet)."""
        q = quantize(query_vec)
        if len(q) != self.dims:
            raise ValueError("query vector has the wrong dimension")
        mv = memoryview(self.vectors)
        out: List[Optional[float]] = []
        for k in chunk_keys:
            row = self._row.get(k)
            if row is None:
                out.append(None)
                continue
            v = mv[row * self.dims:(row + 1) * self.dims]
            out.append(sum(map(mul, q, v)) / (127.0 * 127.0))
        return out


def write_index(path_dir: Path, model: str, dims: int, vectors_by_key: Dict[str, Sequence[float]]) -> None:
    path_dir.mkdir(parents=True, exist_ok=True)
    keys = list(vectors_by_key)
    flat = array.array("b")
    for k in keys:
        q = quantize(vectors_by_key[k])
        if len(q) != dims:
            raise ValueError(f"vector for {k} has {len(q)} dimensions, expected {dims}")
        flat.extend(q)
    (path_dir / "kb.bin").write_bytes(flat.tobytes())
    (path_dir / "kb.json").write_text(
        json.dumps({"model": model, "dims": dims, "keys": keys}, separators=(",", ":")), encoding="utf-8")


def load_index(path_dir: Path = INDEX_DIR, model: Optional[str] = None, dims: Optional[int] = None) -> Optional[Index]:
    """The committed index, or None when it does not exist or was built for another model / dimension."""
    try:
        s = get_settings()
        model, dims = model or s.embedding_model, dims or s.embedding_dimensions
        meta = json.loads((path_dir / "kb.json").read_text(encoding="utf-8"))
        if meta.get("model") != model or meta.get("dims") != dims:
            logger.warning("embeddings: index built for %s/%s, configured %s/%s; ignoring it.",
                           meta.get("model"), meta.get("dims"), model, dims)
            return None
        vectors = array.array("b")
        vectors.frombytes((path_dir / "kb.bin").read_bytes())
        return Index(model, dims, list(meta["keys"]), vectors)
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001 - a corrupt index must never break the chat
        logger.warning("embeddings: could not read the index, using lexical retrieval only.", exc_info=True)
        return None


# ── Gemini REST (native API; same key as the chat model) ───────────────────────────
def _request(text: str, task: str) -> Dict[str, Any]:
    s = get_settings()
    return {"model": f"models/{s.embedding_model}", "content": {"parts": [{"text": text}]},
            "taskType": task, "outputDimensionality": s.embedding_dimensions}


def _headers() -> Dict[str, str]:
    return {"x-goog-api-key": get_settings().gemini_api_key, "Content-Type": "application/json"}


def embed_documents(texts: Sequence[str], post: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None
                    ) -> List[List[float]]:
    """Vectors for chunks (task RETRIEVAL_DOCUMENT), in order. Used by the build script; raises on API errors so a
    broken build is loud. `post(url, payload) -> json` is injectable for tests."""
    s = get_settings()
    url = f"{s.embedding_base_url}/models/{s.embedding_model}:batchEmbedContents"
    if post is None:
        def post(u: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            r = httpx.post(u, json=payload, headers=_headers(), timeout=60.0)
            r.raise_for_status()
            return r.json()
    out: List[List[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i:i + BATCH_SIZE]
        data = post(url, {"requests": [_request(t, "RETRIEVAL_DOCUMENT") for t in batch]})
        vecs = [e["values"] for e in data["embeddings"]]
        if len(vecs) != len(batch):
            raise ValueError(f"asked for {len(batch)} embeddings, got {len(vecs)}")
        out.extend(vecs)
    return out


async def embed_query(text: str) -> Optional[List[float]]:
    """Vector of the question (task RETRIEVAL_QUERY), or None when embeddings are off or unavailable."""
    s = get_settings()
    if not (s.embeddings_enabled and s.gemini_api_key):
        return None
    text = " ".join(text.split())[:2000]
    if not text:
        return None
    if text in _query_cache:
        _query_cache.move_to_end(text)
        return _query_cache[text]
    try:
        async with httpx.AsyncClient(timeout=s.embedding_timeout_seconds) as client:
            r = await client.post(f"{s.embedding_base_url}/models/{s.embedding_model}:embedContent",
                                  json=_request(text, "RETRIEVAL_QUERY"), headers=_headers())
            r.raise_for_status()
            vec = [float(x) for x in r.json()["embedding"]["values"]]
    except Exception:  # noqa: BLE001 - timeout, quota, network: the lexical result is used instead
        logger.warning("embeddings: could not embed the question, using lexical retrieval only.", exc_info=True)
        return None
    _query_cache[text] = vec
    if len(_query_cache) > _QUERY_CACHE_SIZE:
        _query_cache.popitem(last=False)
    return vec
