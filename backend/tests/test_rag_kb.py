"""Shared marketing knowledge base: provenance is mandatory, retrieval is grounded, and the chat never breaks."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# firestore_service builds its repos (and the Firestore client) at import time: same patch as the `app` fixture.
with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.services import rag  # noqa: E402

from app.services import knowledge  # noqa: E402
from app.services.domain_guard import ScopeVerdict  # noqa: E402

VALID = """---
title: Doc title
source: Some Publisher
url: https://example.org/page
license: CC BY 4.0
kind: verbatim
lang: en
retrieved: 2026-11-28
topic: test
---
# Heading

Body text about segmentation.
"""


def _without(field: str) -> str:
    return "\n".join(line for line in VALID.splitlines() if not line.startswith(f"{field}:"))


# ── provenance ────────────────────────────────────────────────────────────────
def test_every_shipped_document_is_valid_and_has_provenance():
    docs = knowledge.load_documents()
    assert len(docs) >= 11
    for d in docs:
        assert d.url.startswith("https://") and d.license and d.source and d.retrieved
        assert d.kind in knowledge.KINDS and d.lang in knowledge.LANGS and len(d.text) > 1000


def test_shipped_files_are_all_loaded_none_silently_skipped():
    on_disk = list(knowledge.KB_DIR.glob("*/*.md"))
    assert len(knowledge.load_documents()) == len(on_disk)


def test_parse_accepts_a_complete_document():
    d = knowledge.parse(VALID, "src/doc")
    assert d.id == "src/doc" and d.license == "CC BY 4.0" and "segmentation" in d.text
    assert "CC BY 4.0" in d.citation


@pytest.mark.parametrize("field", knowledge.REQUIRED_FIELDS)
def test_parse_rejects_a_missing_required_field(field):
    with pytest.raises(ValueError, match=field):
        knowledge.parse(_without(field), "src/doc")


@pytest.mark.parametrize("old,new", [
    ("kind: verbatim", "kind: invented"),
    ("lang: en", "lang: xx"),
    ("url: https://example.org/page", "url: ftp://example.org/page"),
    ("retrieved: 2026-11-28", "retrieved: yesterday"),
])
def test_parse_rejects_malformed_values(old, new):
    with pytest.raises(ValueError):
        knowledge.parse(VALID.replace(old, new), "src/doc")


def test_parse_rejects_no_front_matter_and_empty_body():
    with pytest.raises(ValueError):
        knowledge.parse("just text", "src/doc")
    with pytest.raises(ValueError, match="empty body"):
        knowledge.parse(VALID.split("# Heading")[0], "src/doc")


def test_invalid_documents_are_skipped_not_served(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "good.md").write_text(VALID, encoding="utf-8")
    (tmp_path / "src" / "bad.md").write_text(_without("license"), encoding="utf-8")
    docs = knowledge._read(tmp_path)
    assert [d.id for d in docs] == ["src/good"]


# ── retrieval ─────────────────────────────────────────────────────────────────
def test_spanish_question_finds_the_matching_chapter():
    out = rag._kb_search("cómo segmento mi mercado objetivo")
    assert out, "a segmentation question must hit the knowledge base"
    assert any("segmentation" in c["source"].lower() or "Segmentation" in c["source"] for c in out)
    assert all(c["url"].startswith("https://") and c["license"] for c in out)


def test_context_respects_the_budget():
    out = rag._kb_search("estrategia de precios y posicionamiento")
    assert len(out) <= rag.KB_TOP_K
    assert sum(len(c["excerpt"]) for c in out) <= rag.KB_MAX_CONTEXT_CHARS


@pytest.mark.parametrize("question,expected_url", [
    ("cómo escribo un buen título y meta descripción para mi página", "seo-starter-guide"),
    ("qué debe tener un email de marketing para cumplir la ley", "can-spam-act-compliance-guide-business"),
    ("tengo que avisar que un post de influencer es publicidad pagada", "disclosures-101-social-media-influencers"),
    ("puedo usar contenido generado con inteligencia artificial en mi blog", "using-gen-ai-content"),
    ("contenido útil y confiable para las personas, no solo para el buscador", "creating-helpful-content"),
    ("cómo pido consentimiento a mis suscriptores en Europa con el RGPD", "eur-lex.europa.eu"),
    ("el cliente puede retirar su consentimiento cuando quiera", "eur-lex.europa.eu"),
    ("cómo autentico mi dominio para que mis emails no caigan en spam", "support.google.com/mail"),
    ("cuántos caracteres puede tener el texto de un anuncio en X con enlace", "help.x.com"),
    ("qué tamaño de imagen y límite de caracteres tiene un anuncio de LinkedIn", "linkedin.com/help"),
    ("qué resolución y tamaño debe tener la miniatura de un video de YouTube", "support.google.com/youtube"),
    ("cuánto puede durar un video para un anuncio en TikTok y cuánto pesa", "ads.tiktok.com"),
    ("cuántos caracteres puede tener el título de un pin de Pinterest", "help.pinterest.com"),
    ("qué resolución y formato debe tener un reel de Instagram para anuncios", "facebook.com/business/ads-guide"),
    ("cómo hago el texto alternativo de una imagen y qué contraste mínimo necesita el texto", "w3.org/TR/WCAG22"),
    ("cómo redactar para la web porque los usuarios no leen sino que escanean", "nngroup.com"),
    ("qué es la tasa de interacción y la tasa de rebote en Google Analytics", "support.google.com/analytics"),
    ("qué principios debe cumplir la publicidad responsable según la cámara de comercio internacional", "iccwbo.org"),
    ("quién es responsable de una comunicación de marketing hecha con algoritmos o inteligencia artificial", "ICC_2024_MarketingCode_2024"),
    ("qué pruebas necesito para respaldar una afirmación de mi anuncio", "ICC_2024_MarketingCode_2024"),
])
def test_spanish_question_reaches_the_official_source(question, expected_url):
    urls = [c["url"] for c in rag._kb_search(question)]
    assert any(expected_url in u for u in urls), urls


def test_off_topic_question_retrieves_nothing():
    assert rag._kb_search("receta de tarta de limón") == []


def test_kb_query_adds_english_equivalents_and_keeps_the_original():
    q = rag.kb_query("cómo segmento mi mercado")
    assert "segmento" in q and "segmentation" in q.lower()


@pytest.mark.asyncio
async def test_retrieve_knowledge_follow_up_uses_previous_user_turn():
    out = await rag.retrieve_knowledge("¿y cómo sigo?", [
        {"role": "user", "content": "quiero segmentar mi mercado objetivo"},
        {"role": "assistant", "content": "Claro..."}])
    assert out


@pytest.mark.asyncio
async def test_retrieve_knowledge_never_raises():
    with patch.object(rag, "_kb_search", MagicMock(side_effect=RuntimeError("boom"))):
        assert await rag.retrieve_knowledge("segmentación de mercado", []) == []


# ── POST /chat ────────────────────────────────────────────────────────────────
async def _post(client, answer, kb):
    with patch("app.routers.chat.classify_scope", AsyncMock(return_value=ScopeVerdict(True))), \
         patch("app.routers.chat.chat_response", answer), \
         patch("app.routers.chat.load_brand", AsyncMock(return_value=None)), \
         patch.object(rag, "retrieve_knowledge", AsyncMock(return_value=kb)):
        res = await client.post("/api/v1/chat", json={"session_id": "s", "message": "cómo segmento mi mercado"})
    assert res.status_code == 200
    return answer.await_args.args[2]


@pytest.mark.asyncio
async def test_chat_sends_the_knowledge_excerpts_to_the_model(client):
    kb = [{"source": "OpenStax — Ch. 5", "excerpt": "segmentation...", "url": "https://openstax.org", "license": "CC"}]
    assert await _post(client, AsyncMock(return_value="ok"), kb) == {"knowledge_base": kb}


@pytest.mark.asyncio
async def test_chat_without_a_match_still_answers_from_the_model(client):
    answer = AsyncMock(return_value="respuesta")
    assert await _post(client, answer, []) is None
    answer.assert_awaited_once()                                   # the model is still called: no refusal, no empty reply


def test_scope_rules_tell_the_model_to_answer_fully_when_the_sources_do_not_cover_it():
    from app.services.domain_guard import CHAT_SCOPE_RULES
    assert "own marketing" in CHAT_SCOPE_RULES and "never say the sources lack the topic" in CHAT_SCOPE_RULES
    assert "user_library" not in CHAT_SCOPE_RULES
