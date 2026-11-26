"""RAG over the user's own library: the chat answers about THEIR products, and never refuses for lack of it."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# firestore_service builds its repos (and the Firestore client) at import time: same patch as the `app` fixture.
with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.services import rag  # noqa: E402

from app.services import library_service as lib  # noqa: E402
from app.services.domain_guard import ScopeVerdict  # noqa: E402
from app.services.rag import Chunk, chunks_of, retrieve, terms_of  # noqa: E402
from tests.conftest import FAKE_USER_SUB, fake_book, fake_chapter  # noqa: E402


def _corpus(*pairs):
    return [Chunk(src, text, tuple(terms_of(f"{src} {text}"))) for src, text in pairs]


CORPUS = _corpus(
    ("capítulo «Calificar leads» de «Guía de ventas»",
     "Calificar leads significa puntuar a cada contacto según su interés y presupuesto antes de llamarlo."),
    ("capítulo «Email marketing» de «Guía de ventas»",
     "La newsletter semanal con asunto corto sube la tasa de apertura de los suscriptores."),
    ("contenido «Post lanzamiento»",
     "Lanzamos la colección de invierno de Vultra: hoodies oversize y drops limitados cada viernes."),
    ("plantilla «Reel producto»", "Gancho en los primeros tres segundos, producto en mano, llamada a la acción."),
)


# ── Text ──────────────────────────────────────────────────────────────────────
def test_terms_fold_accents_stopwords_and_inflections():
    assert terms_of("¿Cómo CALIFICAR a los Leads?") == terms_of("calificar leads")
    assert terms_of("calificación") == terms_of("calificando") == ["califi"]
    assert terms_of("el la de para") == [] and terms_of(None) == []


def test_chunks_overlap_and_carry_the_title_in_every_window():
    book = fake_book({"title": "Guía de ventas", "description": ""})
    ch = fake_chapter({"title": "Cierre", "content": "<p>" + " ".join(f"palabra{i}" for i in range(300)) + "</p>"})
    chunks = chunks_of(lib.from_chapter(ch, book))
    assert len(chunks) >= 3
    assert all(c.source == "capítulo «Cierre» de «Guía de ventas»" for c in chunks)
    assert all("cierre" in c.terms or "cierre"[: rag.STEM_LEN] in c.terms for c in chunks)
    assert chunks[1].text.startswith(chunks[0].text.split()[-1].rsplit("palabra", 1)[0] + "palabra") or \
        set(chunks[0].text.split()[-3:]) & set(chunks[1].text.split()[:6])            # consecutive windows overlap
    assert all(len(c.text) <= rag.CHUNK_CHARS for c in chunks)
    assert "palabra299" in chunks[-1].text and "palabra0" in chunks[0].text.split()    # nothing is cut off


# ── Ranking ───────────────────────────────────────────────────────────────────
def test_retrieves_the_chunk_that_is_about_the_question():
    top = retrieve(CORPUS, "¿cómo califico a mis leads antes de llamarlos?")
    assert top and top[0].source.startswith("capítulo «Calificar leads»")


def test_matches_without_accents_and_across_inflections():
    top = retrieve(CORPUS, "calificacion de lead")
    assert top and "Calificar" in top[0].source


def test_question_about_the_store_finds_the_launch_post():
    top = retrieve(CORPUS, "ideas para el próximo drop de hoodies de Vultra")
    assert top and top[0].source == "contenido «Post lanzamiento»"


def test_no_relevant_chunk_returns_empty_not_an_error():
    assert retrieve(CORPUS, "receta de pie de limón") == []
    assert retrieve(CORPUS, "") == [] and retrieve([], "leads") == []


def test_one_shared_word_is_not_enough_for_a_multi_word_question():
    # "mejores" is in no chunk; only "producto" matches one → below the 2-term floor.
    assert retrieve(CORPUS, "mejores estrategias de producto") == []


def test_one_source_cannot_fill_the_whole_context():
    long = _corpus(*[("capítulo «A» de «L»", f"leads calificar contacto presupuesto parte {i}") for i in range(6)])
    long += _corpus(("contenido «B»", "calificar leads con formulario corto"))
    long += _corpus(*[(f"otro {i}", f"texto distinto numero{i} sobre otra cosa") for i in range(12)])   # idf needs a corpus
    top = retrieve(long, "calificar leads", top_k=4)
    assert sum(c.source == "capítulo «A» de «L»" for c in top) == rag.MAX_PER_SOURCE
    assert any(c.source == "contenido «B»" for c in top)


def test_context_is_capped():
    big = [Chunk(f"s{i}", "x" * 700, ("x",)) for i in range(10)]
    ctx = rag._as_context(big)
    assert sum(len(c["excerpt"]) for c in ctx) <= rag.MAX_CONTEXT_CHARS


# ── Corpus: owner only, translations out, cached ──────────────────────────────
def _repo(docs):
    r = AsyncMock()
    r.list = AsyncMock(return_value=docs)
    return r


@pytest.mark.asyncio
async def test_corpus_reads_only_the_owners_documents_and_skips_translations():
    book = fake_book({"title": "Guía de ventas"})
    original = fake_chapter({"id": "c1", "title": "Original", "content": "<p>calificar leads</p>"})
    translation = fake_chapter({"id": "c2", "title": "Translated", "content": "<p>qualify leads</p>",
                                "sourceChapterId": "c1"})
    books, empty = _repo([book]), _repo([])
    with patch.object(rag, "books_repo", books), patch.object(rag, "assets_repo", empty), \
         patch.object(rag, "templates_repo", empty), patch.object(rag, "publications_repo", empty), \
         patch.object(rag, "brand_assets_repo", empty):
        books.get_chapters = AsyncMock(return_value=[original, translation])
        corpus = await rag.load_corpus(FAKE_USER_SUB)
    assert books.list.await_args.kwargs["filters"] == [("userId", "==", FAKE_USER_SUB)]
    assert empty.list.await_args.kwargs["filters"] == [("userId", "==", FAKE_USER_SUB)]
    sources = {c.source for c in corpus}
    assert any("Original" in s for s in sources) and not any("Translated" in s for s in sources)


@pytest.mark.asyncio
async def test_corpus_is_cached_per_user():
    empty = _repo([])
    with patch.object(rag, "books_repo", empty), patch.object(rag, "assets_repo", empty), \
         patch.object(rag, "templates_repo", empty), patch.object(rag, "publications_repo", empty), \
         patch.object(rag, "brand_assets_repo", empty):
        await rag.load_corpus("u1")
        await rag.load_corpus("u1")
        assert empty.list.await_count == 5            # one pass over the five sources, not two
        await rag.load_corpus("u2")
        assert empty.list.await_count == 10


@pytest.mark.asyncio
async def test_a_broken_book_does_not_break_retrieval():
    book = fake_book()
    books, empty = _repo([book]), _repo([])
    books.get_chapters = AsyncMock(side_effect=RuntimeError("firestore down"))
    with patch.object(rag, "books_repo", books), patch.object(rag, "assets_repo", empty), \
         patch.object(rag, "templates_repo", empty), patch.object(rag, "publications_repo", empty), \
         patch.object(rag, "brand_assets_repo", empty):
        corpus = await rag.load_corpus("u3")
    assert corpus                                       # the book itself is still searchable


# ── retrieve_for_chat: never raises, anchors follow-ups ───────────────────────
@pytest.mark.asyncio
async def test_retrieval_failure_never_breaks_the_chat():
    with patch.object(rag, "load_corpus", AsyncMock(side_effect=RuntimeError("boom"))):
        assert await rag.retrieve_for_chat("u", "calificar leads", []) == []


@pytest.mark.asyncio
async def test_follow_up_uses_the_previous_user_turn():
    with patch.object(rag, "load_corpus", AsyncMock(return_value=CORPUS)):
        out = await rag.retrieve_for_chat("u", "¿y cómo sigo?", [
            {"role": "user", "content": "quiero calificar mis leads"},
            {"role": "assistant", "content": "Claro..."}])
    assert out and out[0]["source"].startswith("capítulo «Calificar leads»")
    assert set(out[0]) == {"source", "excerpt"}


# ── POST /chat ────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_chat_passes_the_excerpts_to_the_model_and_still_answers_without_them(client):
    excerpts = [{"source": "contenido «Post lanzamiento»", "excerpt": "drops limitados cada viernes"}]
    answer = AsyncMock(return_value="ok")
    with patch("app.routers.chat.classify_scope", AsyncMock(return_value=ScopeVerdict(True))), \
         patch("app.routers.chat.chat_response", answer), \
         patch("app.routers.chat.load_brand", AsyncMock(return_value=None)), \
         patch.object(rag, "retrieve_for_chat", AsyncMock(return_value=excerpts)):
        res = await client.post("/api/v1/chat", json={"session_id": "s", "message": "ideas para el drop"})
        assert res.status_code == 200
        assert answer.await_args.args[2] == {"user_library": excerpts}
    with patch("app.routers.chat.classify_scope", AsyncMock(return_value=ScopeVerdict(True))), \
         patch("app.routers.chat.chat_response", answer), \
         patch("app.routers.chat.load_brand", AsyncMock(return_value=None)):
        res = await client.post("/api/v1/chat", json={"session_id": "s", "message": "ideas para el drop"})
        assert res.status_code == 200 and answer.await_args.args[2] is None     # no match → plain answer, no refusal
