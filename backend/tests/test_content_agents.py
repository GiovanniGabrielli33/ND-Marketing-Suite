"""RF-MKT-01 — content agents (article / newsletter / one-pager / whitepaper /
social posts) generated from a brief or from a book."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB, fake_book, fake_chapter, fake_job

API = "/api/v1"

ARTICLE_HTML = (
    "<h1>Cómo calificar leads B2B con IA</h1>"
    + "<p>" + "Texto de introducción sobre calificación de leads. " * 20 + "</p>"
    + "".join(f"<h2>Sección {i}</h2><p>" + "Contenido útil para el lector. " * 15 + "</p>" for i in range(4))
)


# ── Unit: agents, sources, cleaning ──────────────────────────────────────────

def test_every_document_type_has_a_specialised_agent(app):
    from app.services.content_agents import AGENTS, DOCUMENT_TYPES
    assert set(DOCUMENT_TYPES) == set(AGENTS) == {"article", "newsletter", "one_pager", "whitepaper"}
    roles = {a.role for a in AGENTS.values()}
    assert len(roles) == 4                                     # each agent is a different specialist
    assert any("Asunto" in s for s in AGENTS["newsletter"].structure)   # subject line
    assert "keyword" in " ".join(AGENTS["article"].rules).lower()        # SEO rules for articles


def test_brief_context_has_topic_keywords_brief_audience(app):
    from app.services.content_agents import brief_context
    ctx = brief_context({"topic": "Leads B2B", "keywords": ["lead scoring", "CRM"],
                         "brief": "Enfocado en pymes", "audience": "Gerentes comerciales"})
    assert "TOPIC: Leads B2B" in ctx and "lead scoring, CRM" in ctx
    assert "Enfocado en pymes" in ctx and "Gerentes comerciales" in ctx


def test_book_context_uses_only_original_chapters_and_is_bounded(app):
    from app.services.content_agents import MAX_SOURCE_CHARS, book_context
    chapters = [
        fake_chapter({"id": f"c{i}", "title": f"Cap {i}", "orderIndex": i, "content": "<p>" + "palabra " * 2000 + "</p>"})
        for i in range(10)
    ] + [fake_chapter({"id": "t1", "title": "Intro [English]", "sourceChapterId": "c0", "content": "<p>ENGLISH ONLY</p>"})]
    ctx = book_context(fake_book(), chapters)
    assert "ENGLISH ONLY" not in ctx
    assert "Cap 0" in ctx and "<p>" not in ctx
    assert len(ctx) < MAX_SOURCE_CHARS + 500
    assert "more chapters omitted" in ctx


def test_clean_html_removes_wrappers_scripts_and_handlers(app):
    from app.services.content_agents import clean_html
    raw = ('```html\n<html><head><style>x</style></head><body><h1 onclick="evil()">T</h1>'
           '<script>alert(1)</script><a href="javascript:alert(1)">x</a><p>ok</p></body></html>\n```')
    out = clean_html(raw)
    assert out.startswith("<h1>") and "script" not in out and "onclick" not in out
    assert "javascript:" not in out and "<body" not in out and "```" not in out and "<p>ok</p>" in out


@pytest.mark.asyncio
async def test_write_document_retries_once_when_structure_is_missing(app):
    from app.services import content_agents
    chat = AsyncMock(side_effect=["<p>muy corto</p>", ARTICLE_HTML])
    with patch.object(content_agents.gemini_service, "_chat_completion", chat):
        doc = await content_agents.write_document("article", "TOPIC: leads", "Español", "professional")
    assert chat.await_count == 2
    feedback = chat.await_args_list[1].args[0][-1]["content"]
    assert "too short" in feedback and "<h1>" in feedback
    assert doc["title"] == "Cómo calificar leads B2B con IA"
    system, user = chat.await_args_list[0].args[0][:2]
    assert system["role"] == "system" and "B2B content marketer" in system["content"]
    assert "OUTPUT LANGUAGE: Español" in user["content"] and "900–1300 words" in user["content"]


@pytest.mark.asyncio
async def test_write_document_fails_when_model_returns_nothing_useful(app):
    from app.services import content_agents
    with patch.object(content_agents.gemini_service, "_chat_completion", AsyncMock(return_value="")):
        with pytest.raises(ValueError):
            await content_agents.write_document("newsletter", "TOPIC: x")


@pytest.mark.asyncio
async def test_social_posts_respect_platform_limits(app):
    from app.services import content_agents
    with patch.object(content_agents.gemini_service, "_chat_completion", AsyncMock(return_value="x" * 400)):
        posts = await content_agents.write_social_posts("TOPIC: x", ["twitter", "linkedin"], "English")
    assert [p["platform"] for p in posts] == ["twitter", "linkedin"]
    assert posts[0]["characterCount"] <= 280 and posts[1]["characterCount"] == 400


# ── API: POST /assets/generate ───────────────────────────────────────────────

def _enqueue_patches(asset_id="asset-9"):
    create = AsyncMock(side_effect=lambda data: {"id": asset_id, **data})
    return (
        create,
        patch("app.routers.assets.assets_repo.create", create),
        patch("app.routers.assets.jobs_repo.create_job", new_callable=AsyncMock, return_value=fake_job("content_asset_generation")),
        patch("app.routers.assets.task_generate_content_asset.delay"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("asset_type", ["article", "newsletter", "one_pager", "whitepaper", "social_post"])
async def test_generate_from_brief_every_type(client, asset_type):
    create, p1, p2, p3 = _enqueue_patches()
    with p1, p2, p3 as delay:
        resp = await client.post(f"{API}/assets/generate", json={
            "type": asset_type, "language": "en",
            "brief": {"topic": "Lead scoring con IA", "keywords": ["CRM", " crm ", "leads"], "brief": "Para pymes"},
        })
    assert resp.status_code == 202, resp.text
    args = delay.call_args.args
    assert args[2] == asset_type and "TOPIC: Lead scoring con IA" in args[3]
    assert "KEYWORDS: CRM, leads" in args[3]                       # deduplicated, trimmed
    assert args[4]["language"] == "English"                         # code → name
    saved = create.await_args.args[0]
    assert saved["type"] == asset_type and saved["source"] == "brief" and saved["userId"] == FAKE_USER_SUB
    assert saved["title"].endswith("Lead scoring con IA")


@pytest.mark.asyncio
async def test_generate_from_book_uses_book_context(client):
    chapters = [fake_chapter({"content": "<p>Contenido del capítulo base</p>"})]
    create, p1, p2, p3 = _enqueue_patches()
    with (
        patch("app.routers.assets.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.assets.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters),
        p1, p2, p3 as delay,
    ):
        resp = await client.post(f"{API}/assets/generate", json={"type": "newsletter", "bookId": "book-001"})
    assert resp.status_code == 202
    assert "SOURCE BOOK: Test Book" in delay.call_args.args[3]
    assert "Contenido del capítulo base" in delay.call_args.args[3]
    assert create.await_args.args[0]["bookId"] == "book-001"


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"type": "article"},                                                         # no source
    {"type": "article", "bookId": "b", "brief": {"topic": "abc"}},               # both sources
    {"type": "article", "brief": {"topic": "  "}},                               # blank topic
    {"type": "podcast", "brief": {"topic": "abc"}},                              # unknown type
    {"type": "social_post", "brief": {"topic": "abc"}, "platforms": ["myspace"]},
    {"type": "social_post", "brief": {"topic": "abc"}, "platforms": []},
])
async def test_generate_validation(client, payload):
    resp = await client.post(f"{API}/assets/generate", json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_generate_from_someone_elses_book_is_403(client):
    with patch("app.routers.assets.books_repo.get", new_callable=AsyncMock,
               return_value=fake_book({"userId": "other"})):
        resp = await client.post(f"{API}/assets/generate", json={"type": "article", "bookId": "book-001"})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_generate_from_empty_book_is_422(client):
    with (
        patch("app.routers.assets.books_repo.get", new_callable=AsyncMock, return_value=fake_book({"description": "corta"})),
        patch("app.routers.assets.books_repo.get_chapters", new_callable=AsyncMock, return_value=[]),
    ):
        resp = await client.post(f"{API}/assets/generate", json={"type": "article", "bookId": "book-001"})
    assert resp.status_code == 422


# ── Task ──────────────────────────────────────────────────────────────────────

def _task_patches(update):
    from app.workers.tasks import asset_tasks as at
    return at, (
        patch.object(at.assets_repo, "update", update),
        patch.object(at.jobs_repo, "update_progress", AsyncMock()),
        patch.object(at.jobs_repo, "complete_job", AsyncMock()),
    )


def test_task_stores_html_document_and_title(app):
    update = AsyncMock()
    at, ps = _task_patches(update)
    with ps[0], ps[1], ps[2], patch.object(at.content_agents.gemini_service, "_chat_completion",
                                           AsyncMock(return_value=ARTICLE_HTML)):
        at.task_generate_content_asset.run("job-1", "asset-1", "article", "TOPIC: x", {"language": "Español"})
    final = update.await_args.args[1]
    assert final["status"] == "ready" and final["mimeType"] == "text/html"
    assert final["title"] == "Cómo calificar leads B2B con IA" and final["content"].startswith("<h1>")


def test_task_stores_social_posts_json(app):
    update = AsyncMock()
    at, ps = _task_patches(update)
    with ps[0], ps[1], ps[2], patch.object(at.content_agents.gemini_service, "_chat_completion",
                                           AsyncMock(return_value="Post")):
        at.task_generate_content_asset.run("job-1", "asset-1", "social_post", "TOPIC: x",
                                           {"platforms": ["linkedin", "twitter"]})
    final = update.await_args.args[1]
    assert final["status"] == "ready" and len(json.loads(final["content"])) == 2


# ── Download ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("asset", [
    {"type": "article", "content": ARTICLE_HTML, "title": "Cómo calificar leads"},
    {"type": "social_post", "content": json.dumps([{"platform": "linkedin", "content": "Hola\nmundo"}]), "title": "Posts"},
    {"type": "infographic", "content": json.dumps({"title": "Info", "sections": [{"heading": "H", "stat": "40%"}]}), "title": "Info"},
])
async def test_download_renders_pdf_from_content(client, asset):
    seen = {}
    doc = {"id": "a1", "userId": FAKE_USER_SUB, "status": "ready", **asset}
    with (
        patch("app.routers.assets.assets_repo.get", new_callable=AsyncMock, return_value=doc),
        patch("app.routers.book_export.render_pdf", lambda h: seen.setdefault("html", h) and b"%PDF-x"),
    ):
        resp = await client.get(f"{API}/assets/a1/download")
    assert resp.status_code == 200 and resp.content == b"%PDF-x"
    assert resp.headers["content-type"] == "application/pdf"
    assert "<h1>" in seen["html"] and "<script" not in seen["html"]


@pytest.mark.asyncio
async def test_download_not_ready_is_409(client):
    doc = {"id": "a1", "userId": FAKE_USER_SUB, "status": "generating", "type": "article"}
    with patch("app.routers.assets.assets_repo.get", new_callable=AsyncMock, return_value=doc):
        resp = await client.get(f"{API}/assets/a1/download")
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_delete_survives_storage_errors(client):
    doc = {"id": "a1", "userId": FAKE_USER_SUB, "status": "ready", "type": "one_pager", "storagePath": "x.pdf"}
    with (
        patch("app.routers.assets.assets_repo.get", new_callable=AsyncMock, return_value=doc),
        patch("app.routers.assets.storage_service.delete_file", new_callable=AsyncMock, side_effect=RuntimeError("no supabase")),
        patch("app.routers.assets.assets_repo.delete", new_callable=AsyncMock) as delete,
    ):
        resp = await client.delete(f"{API}/assets/a1")
    assert resp.status_code == 204
    delete.assert_awaited_once()


def test_real_pdf_render_of_article(app):
    pytest.importorskip("weasyprint")
    from app.routers.book_export import render_pdf
    from app.services.content_agents import asset_document_html
    pdf = render_pdf(asset_document_html({"type": "newsletter", "title": "N", "content": ARTICLE_HTML}))
    assert pdf.startswith(b"%PDF")


# ── Headings must follow the output language (bug 06-oct: one-pager in English) ──

ONE_PAGER_EN_HEADINGS = (
    "<h1>Transforme el marketing con IA</h1><p>" + "Texto en español sobre IA. " * 20 + "</p>"
    "<h2>The challenge</h2><p>" + "Reto en español. " * 10 + "</p>"
    "<h2>The solution</h2><p>" + "Solución en español. " * 10 + "</p>"
    "<h2>Key benefits</h2><ul><li>Uno</li></ul>"
)
ONE_PAGER_ES = (
    "<h1>Transforme el marketing con IA</h1><p>" + "Texto en español sobre IA. " * 20 + "</p>"
    "<h2>El desafío de los equipos</h2><p>" + "Reto en español. " * 10 + "</p>"
    "<h2>Una solución con IA</h2><p>" + "Solución en español. " * 10 + "</p>"
    "<h2>Beneficios clave</h2><ul><li>Uno</li></ul>"
)


def test_english_template_headings_are_detected(app):
    from app.services.content_agents import AGENTS, english_headings, problems
    assert english_headings(ONE_PAGER_EN_HEADINGS) == ["The challenge", "The solution", "Key benefits"]
    assert english_headings(ONE_PAGER_ES) == []
    assert any("English" in p for p in problems(AGENTS["one_pager"], ONE_PAGER_EN_HEADINGS, "Español"))
    assert problems(AGENTS["one_pager"], ONE_PAGER_EN_HEADINGS, "English") == []      # fine in English


@pytest.mark.asyncio
async def test_one_pager_with_english_headings_is_rewritten(app):
    from app.services import content_agents
    chat = AsyncMock(side_effect=[ONE_PAGER_EN_HEADINGS, ONE_PAGER_ES])
    with patch.object(content_agents.gemini_service, "_chat_completion", chat):
        doc = await content_agents.write_document("one_pager", "TOPIC: IA", "Español")
    assert chat.await_count == 2
    assert "translate them to Español" in chat.await_args_list[1].args[0][-1]["content"]
    assert "The challenge" not in doc["html"] and "El desafío" in doc["html"]   # the fixed (shorter) one wins


def test_prompt_forbids_copying_structure_wording(app):
    from app.services.content_agents import AGENTS, build_messages
    user = build_messages(AGENTS["one_pager"], "TOPIC: x", "Español", "formal")[1]["content"]
    assert "never copy its" in user and "headings in Español" in user
    assert "The challenge" not in user                                           # no literal English titles


# ── Truncated documents (a blog post came back cut at "<li>Descargas de material") ──
def test_looks_truncated(app):
    from app.services.content_agents import looks_truncated
    assert looks_truncated("<h1>T</h1><ul><li>Uno</li>\n    <li>Descargas de material")
    assert looks_truncated("<h1>T</h1><p>Texto sin terminar")
    assert not looks_truncated(ARTICLE_HTML)
    assert not looks_truncated("<h1>T</h1><ul><li>Uno</li></ul>\n")
    assert not looks_truncated("")


@pytest.mark.asyncio
async def test_truncated_document_is_retried_and_never_returned(app):
    from app.services import content_agents
    cut = ARTICLE_HTML[: len(ARTICLE_HTML) - 40]
    chat = AsyncMock(side_effect=[cut, ARTICLE_HTML])
    with patch.object(content_agents.gemini_service, "_chat_completion", chat):
        doc = await content_agents.write_document("article", "TOPIC: leads")
    assert doc["html"] == ARTICLE_HTML
    assert "cut off" in chat.await_args_list[1].args[0][-1]["content"]

    with patch.object(content_agents.gemini_service, "_chat_completion", AsyncMock(return_value=cut)):
        with pytest.raises(ValueError, match="incompleto"):
            await content_agents.write_document("article", "TOPIC: leads")
