from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

# firestore_service builds its repos at import time: same patch as the `app` fixture.
with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.services import rag
from app.services import embeddings

DIMS = embeddings.get_settings().embedding_dimensions


def _chunk(text: str, source: str = "S") -> rag.Chunk:
    return rag.Chunk(source, text, tuple(rag.terms_of(text)), "https://example.org/" + source, "test")


def _unit(i: int = 0) -> list:
    v = [0.0] * DIMS
    v[i] = 1.0
    return v


def _fake_index(corpus, upto: int = 1):
    keys = [embeddings.chunk_key(c.text) for c in corpus[:upto]]
    flat = embeddings.quantize(_unit(0))
    for _ in range(upto - 1):
        flat.extend(embeddings.quantize(_unit(1)))
    return embeddings.Index(embeddings.get_settings().embedding_model, DIMS, keys, flat)


# ── fusion ────────────────────────────────────────────────────────────────────
def test_semantic_door_finds_chunks_that_share_no_word_with_the_question():
    corpus = [_chunk("how to segment a market"), _chunk("pricing strategy"), _chunk("new chunk")]
    out = rag.retrieve_hybrid(corpus, "zzzz qqqq", [0.9, 0.2, None])
    assert out == [corpus[0]]


def test_semantic_candidates_below_the_floor_are_ignored_so_off_topic_stays_empty():
    corpus = [_chunk("how to segment a market"), _chunk("pricing strategy")]
    assert rag.retrieve_hybrid(corpus, "receta de tarta de limon", [0.5, 0.4], min_similarity=0.65) == []


def test_a_chunk_both_doors_agree_on_rises_above_one_found_by_meaning_only():
    corpus = [_chunk("pricing strategy", "A"), _chunk("market segmentation guide", "B"), _chunk("unrelated", "C")]
    out = rag.retrieve_hybrid(corpus, "market segmentation", [0.9, 0.8, 0.1])
    assert out[:2] == [corpus[1], corpus[0]]


def test_without_vectors_the_hybrid_is_the_lexical_result():
    corpus = [_chunk("market segmentation guide"), _chunk("pricing strategy")]
    assert rag.retrieve_hybrid(corpus, "market segmentation", [None, None]) == rag.retrieve(corpus, "market segmentation")


def test_one_source_cannot_fill_the_context():
    corpus = [_chunk(f"chunk {i}", "same") for i in range(5)]
    out = rag.retrieve_hybrid(corpus, "zzzz", [0.9, 0.9, 0.9, 0.9, 0.9], top_k=5)
    assert len(out) == rag.MAX_PER_SOURCE


# ── _kb_search / retrieve_knowledge ──────────────────────────────────────────────
def test_kb_search_without_index_is_the_lexical_result(monkeypatch):
    monkeypatch.setattr(rag, "_semantic_index", lambda: None)
    q = "cómo segmento mi mercado objetivo"
    assert rag._kb_search(q, _unit(0)) == rag._kb_search(q)


def test_kb_search_uses_the_semantic_door(monkeypatch):
    corpus = rag.load_kb_corpus()
    monkeypatch.setattr(rag, "_semantic_index", lambda: _fake_index(corpus))
    out = rag._kb_search("zzzz qqqq", _unit(0))
    assert out and out[0]["excerpt"] == corpus[0].text and out[0]["url"].startswith("https://")


def test_a_query_vector_of_the_wrong_size_falls_back_to_lexical(monkeypatch):
    corpus = rag.load_kb_corpus()
    monkeypatch.setattr(rag, "_semantic_index", lambda: _fake_index(corpus))
    q = "cómo segmento mi mercado objetivo"
    assert rag._kb_search(q, [1.0, 0.0, 0.0]) == rag._kb_search(q)


async def test_retrieve_knowledge_embeds_the_question_with_the_previous_turn(monkeypatch):
    embed = AsyncMock(return_value=None)
    monkeypatch.setattr(embeddings, "embed_query", embed)
    await rag.retrieve_knowledge("¿y cómo sigo?", [{"role": "user", "content": "quiero segmentar mi mercado"}])
    embed.assert_awaited_once_with("quiero segmentar mi mercado ¿y cómo sigo?")


async def test_retrieve_knowledge_without_a_vector_is_lexical(monkeypatch):
    monkeypatch.setattr(embeddings, "embed_query", AsyncMock(return_value=None))
    out = await rag.retrieve_knowledge("cómo segmento mi mercado objetivo", [])
    assert out == rag._kb_search(" cómo segmento mi mercado objetivo")


async def test_retrieve_knowledge_with_a_vector_reaches_chunks_by_meaning(monkeypatch):
    corpus = rag.load_kb_corpus()
    monkeypatch.setattr(embeddings, "embed_query", AsyncMock(return_value=_unit(0)))
    monkeypatch.setattr(rag, "_semantic_index", lambda: _fake_index(corpus))
    out = await rag.retrieve_knowledge("zzzz qqqq", [])
    assert out and out[0]["excerpt"] == corpus[0].text


# ── the committed index ─────────────────────────────────────────────────────────
def test_the_committed_index_covers_every_chunk_of_the_knowledge_base():
    idx = embeddings.load_index()
    assert idx is not None, "app/knowledge/_index is missing: run scripts/build_kb_embeddings.py"
    missing = [k for k in rag._kb_keys() if k not in idx._row]
    assert not missing, f"{len(missing)} chunks have no vector: run scripts/build_kb_embeddings.py and commit _index/"
