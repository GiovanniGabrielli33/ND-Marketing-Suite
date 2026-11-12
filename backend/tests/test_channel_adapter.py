"""Channel adaptation for publications (RF-MKT-08): prompts, limits, email split,
source contexts and the Celery task."""
from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_content_agents import ARTICLE_HTML

SOURCE = "SOURCE BOOK: Guía B2B\n" + " ".join(["La IA ayuda a priorizar cuentas con datos de intención."] * 10)

NEWSLETTER_HTML = (
    '<p class="subject"><strong>Asunto:</strong> 3 señales de que tu pipeline necesita IA</p>'
    '<p class="preheader"><em>Lo que vimos en 40 equipos de ventas B2B</em></p>'
    "<h1>Tu pipeline, más inteligente</h1>"
    + "<h2>Bloque uno</h2><p>" + "Texto del bloque con ideas concretas. " * 30 + "</p>"
    + "<h2>Bloque dos</h2><p>" + "Más texto útil para el lector. " * 30 + "</p>"
    + "<p><strong>Agenda una demo</strong></p><p>Saludos, el equipo</p>"
)


@pytest.fixture
def ca(app):
    """Import after the app fixture has patched Firestore / external clients."""
    from app.services import channel_adapter
    return channel_adapter


def _chat(*answers):
    return patch("app.services.gemini_service._chat_completion", AsyncMock(side_effect=list(answers)))


# ── Short posts ───────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_linkedin_post_prompt_and_cleanup(ca):
    with _chat('```\n"Primera línea gancho.\n\n\n\nInsight <b>clave</b> &amp; CTA. #B2B"\n```') as chat:
        out = await ca.adapt("linkedin", SOURCE, language="English", tone="conversational",
                             instructions="Menciona el webinar del jueves")
    assert out == {"content": "Primera línea gancho.\n\nInsight clave & CTA. #B2B"}
    prompt = chat.await_args.args[0][0]["content"]
    assert "LinkedIn" in prompt and "OUTPUT LANGUAGE: English" in prompt
    assert "hard limit 3000" in prompt and "webinar del jueves" in prompt
    assert ca.gemini_service.STYLE_PROMPTS["conversational"] in prompt


@pytest.mark.asyncio
async def test_too_long_post_is_retried_with_feedback(ca):
    with _chat("x" * 400, "Versión corta para X #IA") as chat:
        out = await ca.adapt("x", SOURCE)
    assert out["content"] == "Versión corta para X #IA"
    assert chat.await_count == 2
    assert "400 characters; the limit is 280" in chat.await_args.args[0][-1]["content"]


@pytest.mark.asyncio
async def test_still_too_long_is_trimmed_at_a_word(ca):
    long_text = "palabra " * 80
    with _chat(long_text, long_text):
        out = await ca.adapt("x", SOURCE)
    assert len(out["content"]) <= 280 and out["content"].endswith("…")
    assert "palabr…" not in out["content"]                         # cut between words


@pytest.mark.asyncio
async def test_empty_answer_fails(ca):
    with _chat("   ", "   "), pytest.raises(ValueError):
        await ca.adapt("instagram", SOURCE)


@pytest.mark.asyncio
async def test_unknown_channel_fails(ca):
    with pytest.raises(ValueError):
        await ca.adapt("tiktok", SOURCE)


def test_trim_to(ca):
    assert ca.trim_to("corto", 280) == "corto"
    out = ca.trim_to("uno dos tres cuatro cinco seis", 15)
    assert out == "uno dos tres…" and len(out) <= 15
    assert len(ca.trim_to("x" * 50, 10)) <= 10                     # no space → hard cut


# ── Blog / email ──────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_blog_uses_article_agent(ca):
    with _chat(ARTICLE_HTML, ARTICLE_HTML) as chat:   # 2nd = figure correction (no change)
        out = await ca.adapt("blog", SOURCE, instructions="Enfócate en pymes")
    assert out["content"].startswith("<h1>") and out["title"] == "Cómo calificar leads B2B con IA"
    prompt = chat.await_args_list[0].args[0][-1]["content"]
    assert "Enfócate en pymes" in prompt and "(article)" in prompt


@pytest.mark.asyncio
async def test_email_is_split_into_subject_preheader_and_body(ca):
    with _chat(NEWSLETTER_HTML, NEWSLETTER_HTML):
        out = await ca.adapt("email", SOURCE)
    assert out["subject"] == "3 señales de que tu pipeline necesita IA"
    assert out["preheader"] == "Lo que vimos en 40 equipos de ventas B2B"
    assert out["content"].startswith("<h1>Tu pipeline") and 'class="subject"' not in out["content"]
    assert out["title"] == "Tu pipeline, más inteligente"


def test_split_email_without_markers_keeps_document(ca):
    doc = "<h1>Hola</h1><p>Texto</p>"
    assert ca.split_email(doc) == {"subject": None, "preheader": None, "content": doc}


def test_split_email_is_linear_on_garbage(ca):
    garbage = '<p class="subject"' + " x" * 100_000          # never closed
    start = time.perf_counter()
    out = ca.split_email(garbage)
    assert time.perf_counter() - start < 0.5 and out["subject"] is None


# ── Source contexts ───────────────────────────────────────────────────────────
def test_chapter_source_uses_chapter_text(ca):
    book = {"title": "Guía B2B", "targetAudience": "CMOs"}
    chapter = {"title": "Cap. 1", "content": "<p>" + "Contenido real. " * 20 + "</p>"}
    text = ca.chapter_source(book, chapter)
    assert "SOURCE CHAPTER: Cap. 1" in text and "TARGET AUDIENCE: CMOs" in text and "<p>" not in text


def test_asset_source_prefers_post_of_same_platform(ca):
    posts = [{"platform": "linkedin", "content": "Post LinkedIn"}, {"platform": "twitter", "content": "Post X"}]
    asset = {"title": "Posts", "mimeType": "application/json", "content": json.dumps(posts)}
    assert "Post X" in ca.asset_source(asset, "x") and "Post LinkedIn" not in ca.asset_source(asset, "x")
    assert "Post LinkedIn" in ca.asset_source(asset, "email")     # no match → all posts


def test_asset_source_from_html(ca):
    asset = {"title": "Artículo", "mimeType": "text/html", "content": ARTICLE_HTML}
    assert "<h1>" not in ca.asset_source(asset, "linkedin")


def test_has_enough_source(ca):
    assert ca.has_enough_source(SOURCE)
    assert not ca.has_enough_source("SOURCE BOOK: Solo un título")


# ── Celery task ───────────────────────────────────────────────────────────────
def _pub(**overrides):
    return {"id": "pub-1", "channel": "x", "status": "draft", "history": [{"action": "created"}], **overrides}


def _task_patches(get_side_effect, update):
    from app.workers.tasks import publication_tasks as pt
    return pt, (
        patch.object(pt.publications_repo, "get", AsyncMock(side_effect=get_side_effect)),
        patch.object(pt.publications_repo, "update", update),
        patch.object(pt.jobs_repo, "update_progress", AsyncMock()),
        patch.object(pt.jobs_repo, "complete_job", AsyncMock()),
        patch.object(pt.jobs_repo, "fail_job", AsyncMock()),
    )


def test_task_stores_adapted_content_and_history(app):
    update = AsyncMock()
    pt, ps = _task_patches([_pub(), _pub()], update)
    with ps[0], ps[1], ps[2], ps[3] as complete, ps[4], _chat("Post corto #IA"):
        pt.task_adapt_publication.run("job-1", "pub-1", SOURCE, {"language": "English"})
    stored = update.await_args.args[1]
    assert stored["content"] == "Post corto #IA"
    assert [e["action"] for e in stored["history"]] == ["created", "adapted"]
    assert stored["history"][-1]["note"] == "x · English"
    assert complete.await_args.args[1]["characterCount"] == len("Post corto #IA")


def test_task_requeues_failed_publication(app):
    update = AsyncMock()
    failed = _pub(status="failed", scheduledAt="2030-01-01T00:00:00Z", error="token")
    pt, ps = _task_patches([failed, failed], update)
    with ps[0], ps[1], ps[2], ps[3], ps[4], _chat("Nuevo post"):
        pt.task_adapt_publication.run("job-1", "pub-1", SOURCE, {})
    stored = update.await_args.args[1]
    assert stored["status"] == "scheduled" and stored["error"] is None


def test_task_never_overwrites_a_published_publication(app):
    update = AsyncMock()
    pt, ps = _task_patches([_pub(), _pub(status="published")], update)
    with ps[0], ps[1], ps[2], ps[3], ps[4] as fail, _chat("Post"):
        pt.task_adapt_publication.run("job-1", "pub-1", SOURCE, {})
    update.assert_not_awaited()
    assert "ya fue publicada" in fail.await_args.args[1]


def test_task_fails_cleanly_when_publication_was_deleted(app):
    update = AsyncMock()
    pt, ps = _task_patches([None], update)
    with ps[0], ps[1], ps[2], ps[3], ps[4] as fail:
        pt.task_adapt_publication.run("job-1", "pub-1", SOURCE, {})
    assert fail.await_count == 1 and update.await_count == 0


# ── Figures not supported by the source (real case: an invented "70%") ──────
@pytest.mark.parametrize("text, allowed, expected", [
    ("La precisión supera el 70% de los leads.", "El libro no da cifras.", ["70%"]),
    ("Supera el 70% de los leads.", "Un estudio indica un 70 % de mejora.", []),
    ("Ventas B2B en el H2 con IA.", "Nada.", []),                       # glued to letters
    ("Crece 3,5 veces y 12 equipos lo usan.", "Crecimiento de 3.5 veces.", ["12 equipos"]),
    ("Más de 10 días sin actividad, 10 días.", "Sin cifras.", ["10 días"]),   # no duplicates
    # real case 22-oct: the book has a bare 10 elsewhere but never "10 días"
    ("Si una oportunidad pasa más de 10 días sin actividad...", "Llama en 10 minutos. Total × 100.", ["10 días"]),
    ("Una precisión por encima del 70% indica...", "Una precisión por encima del 70% indica que...", []),
])
def test_invented_figures(ca, text, allowed, expected):
    assert ca.invented_figures(text, allowed) == expected


@pytest.mark.asyncio
async def test_post_with_invented_figure_gets_a_corrective_pass(ca):
    invented = "La IA califica leads. Cuando la precisión supera el 70%, el modelo funciona. #IA"
    fixed = "La IA califica leads. Cuando la precisión es alta y estable, el modelo funciona. #IA"
    with _chat(invented, fixed) as chat:
        out = await ca.adapt("linkedin", SOURCE)
    assert out["content"] == fixed
    correction = chat.await_args_list[1].args[0][0]["content"]
    assert "70%" in correction and "do NOT appear in its source" in correction


@pytest.mark.asyncio
async def test_correction_that_does_not_help_keeps_the_original(ca):
    invented = "Mejora un 70% la conversión. #IA"
    with _chat(invented, "Mejora un 70% la conversión, y un 90% más. #IA"):
        out = await ca.adapt("x", SOURCE)
    assert out["content"] == invented


@pytest.mark.asyncio
async def test_figures_from_the_marketer_instructions_are_allowed(ca):
    with _chat("Webinar el 28 de octubre con 50 cupos. #IA") as chat:
        out = await ca.adapt("x", SOURCE, instructions="Invita al webinar del 28 de octubre, 50 cupos")
    assert out["content"].startswith("Webinar el 28") and chat.await_count == 1



@pytest.mark.asyncio
async def test_a_cut_figure_correction_never_replaces_the_blog_post(ca):
    """The corrective pass rewrites the whole document; if that rewrite comes back
    cut, the complete original is kept (the invented figure is only logged)."""
    with_figure = ARTICLE_HTML.replace("</p>", " Reduce el ciclo un 37 %.</p>", 1)
    cut_fix = with_figure.replace(" Reduce el ciclo un 37 %.", "")[: len(with_figure) // 2]
    with _chat(with_figure, cut_fix):
        out = await ca.adapt("blog", SOURCE, "Español")
    assert out["content"] == with_figure
