from __future__ import annotations

import json
import math

import httpx
import pytest

from app.services import embeddings as emb


def _unit(*xs):
    return emb.normalize(list(xs))


def _write(tmp_path, vectors, model="gemini-embedding-001", dims=3):
    emb.write_index(tmp_path, model, dims, vectors)


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    s = emb.get_settings()
    monkeypatch.setattr(s, "embedding_dimensions", 3)
    monkeypatch.setattr(s, "embedding_model", "gemini-embedding-001")
    monkeypatch.setattr(s, "gemini_api_key", "test-key")
    monkeypatch.setattr(s, "embeddings_enabled", True)
    emb._query_cache.clear()
    yield
    emb._query_cache.clear()


# ── vectors ─────────────────────────────────────────────────────────────────
def test_chunk_key_is_stable_and_follows_the_text():
    assert emb.chunk_key("a b c") == emb.chunk_key("a b c") != emb.chunk_key("a b d")


def test_normalize_and_quantize():
    assert math.isclose(sum(x * x for x in emb.normalize([3, 4, 0])), 1.0)
    assert list(emb.quantize([1, 0, 0])) == [127, 0, 0]
    assert emb.normalize([0, 0, 0]) == [0.0, 0.0, 0.0]


# ── index ─────────────────────────────────────────────────────────────────────
def test_scores_rank_by_cosine_and_flag_chunks_without_vector(tmp_path):
    _write(tmp_path, {"near": _unit(1, 0.1, 0), "far": _unit(0, 0, 1), "mid": _unit(1, 1, 0)})
    idx = emb.load_index(tmp_path)
    near, far, mid, missing = idx.scores(["near", "far", "mid", "new"], [1, 0, 0])
    assert near > mid > far and missing is None
    assert near == pytest.approx(0.995, abs=0.02)


def test_index_roundtrip_keeps_order_and_meta(tmp_path):
    _write(tmp_path, {"b": [1, 0, 0], "a": [0, 1, 0]})
    idx = emb.load_index(tmp_path)
    assert idx.keys == ["b", "a"] and idx.dims == 3 and idx.model == "gemini-embedding-001"
    assert json.loads((tmp_path / "kb.json").read_text())["keys"] == ["b", "a"]


def test_missing_index_is_none(tmp_path):
    assert emb.load_index(tmp_path) is None


@pytest.mark.parametrize("model,dims", [("another-model", 3), ("gemini-embedding-001", 5)])
def test_index_for_another_model_or_dimension_is_ignored(tmp_path, model, dims):
    _write(tmp_path, {"a": [1, 0, 0]}, model=model, dims=3)
    meta = json.loads((tmp_path / "kb.json").read_text())
    meta["dims"] = dims
    (tmp_path / "kb.json").write_text(json.dumps(meta))
    assert emb.load_index(tmp_path) is None


def test_truncated_or_corrupt_index_is_none_not_an_error(tmp_path):
    _write(tmp_path, {"a": [1, 0, 0], "b": [0, 1, 0]})
    (tmp_path / "kb.bin").write_bytes(b"\x01\x02")
    assert emb.load_index(tmp_path) is None
    (tmp_path / "kb.json").write_text("{not json")
    assert emb.load_index(tmp_path) is None


def test_write_index_rejects_a_vector_of_the_wrong_size(tmp_path):
    with pytest.raises(ValueError):
        _write(tmp_path, {"a": [1, 0]})


def test_scores_reject_a_query_of_the_wrong_size(tmp_path):
    _write(tmp_path, {"a": [1, 0, 0]})
    with pytest.raises(ValueError):
        emb.load_index(tmp_path).scores(["a"], [1, 0])


# ── documents (build side) ──────────────────────────────────────────────────────
def test_embed_documents_batches_and_uses_the_document_task(monkeypatch):
    monkeypatch.setattr(emb, "BATCH_SIZE", 2)
    calls = []

    def post(url, payload):
        calls.append((url, payload))
        return {"embeddings": [{"values": [float(len(r["content"]["parts"][0]["text"])), 0, 0]} for r in payload["requests"]]}

    out = emb.embed_documents(["a", "bb", "ccc"], post=post)
    assert out == [[1.0, 0, 0], [2.0, 0, 0], [3.0, 0, 0]]
    assert len(calls) == 2 and calls[0][0].endswith("gemini-embedding-001:batchEmbedContents")
    r = calls[0][1]["requests"][0]
    assert r["taskType"] == "RETRIEVAL_DOCUMENT" and r["outputDimensionality"] == 3
    assert r["model"] == "models/gemini-embedding-001"


def test_embed_documents_fails_loudly_on_a_short_answer():
    with pytest.raises(ValueError):
        emb.embed_documents(["a", "b"], post=lambda u, p: {"embeddings": [{"values": [1, 0, 0]}]})


# ── query (chat side) ──────────────────────────────────────────────────────────
def _transport(handler):
    real = httpx.AsyncClient

    class Patched(real):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    return Patched


async def test_embed_query_sends_the_query_task_and_caches(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2, 0.3]}})

    monkeypatch.setattr(emb.httpx, "AsyncClient", _transport(handler))
    assert await emb.embed_query("  cómo   segmento mi mercado ") == [0.1, 0.2, 0.3]
    assert await emb.embed_query("cómo segmento mi mercado") == [0.1, 0.2, 0.3]
    assert len(seen) == 1                                     # second call came from the cache
    body = json.loads(seen[0].content)
    assert body["taskType"] == "RETRIEVAL_QUERY" and body["content"]["parts"][0]["text"] == "cómo segmento mi mercado"
    assert seen[0].headers["x-goog-api-key"] == "test-key"
    assert seen[0].url.path.endswith("gemini-embedding-001:embedContent")


@pytest.mark.parametrize("status", [429, 500])
async def test_embed_query_returns_none_on_api_errors(monkeypatch, status):
    monkeypatch.setattr(emb.httpx, "AsyncClient", _transport(lambda r: httpx.Response(status, json={})))
    assert await emb.embed_query("hola") is None


async def test_embed_query_returns_none_on_timeout(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(emb.httpx, "AsyncClient", _transport(handler))
    assert await emb.embed_query("hola") is None


async def test_embed_query_is_off_without_key_or_when_disabled(monkeypatch):
    s = emb.get_settings()

    def boom(request):
        raise AssertionError("the API must not be called")

    monkeypatch.setattr(emb.httpx, "AsyncClient", _transport(boom))
    monkeypatch.setattr(s, "gemini_api_key", "")
    assert await emb.embed_query("hola") is None
    monkeypatch.setattr(s, "gemini_api_key", "test-key")
    monkeypatch.setattr(s, "embeddings_enabled", False)
    assert await emb.embed_query("hola") is None
    monkeypatch.setattr(s, "embeddings_enabled", True)
    assert await emb.embed_query("   ") is None
