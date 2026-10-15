"""Tests for POST /api/v1/books/{id}/export/pdf and the chapter-count fields."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import fake_book, fake_chapter

API = "/api/v1/books"
FAKE_PDF = b"%PDF-1.7 fake"


def _chapters():
    return [
        fake_chapter({"id": "c2", "title": "Segundo", "orderIndex": 1, "content": "<p>Dos</p>"}),
        fake_chapter({"id": "c1", "title": "Primero", "orderIndex": 0, "content": "<p>Uno</p>"}),
        fake_chapter({"id": "t1", "title": "First [English]", "orderIndex": 2, "language": "English",
                      "titleLanguage": "English", "sourceChapterId": "c1", "content": "<p>One</p>"}),
    ]


def _patches(book=None, chapters=None, render=None):
    # English cover texts already cached → no LLM call in the generic tests.
    if book is None:
        book = fake_book({"status": "generated", "translations": {"English": {
            "title": "Test Book EN", "description": "EN desc",
            "sourceTitle": "Test Book", "sourceDescription": "A test book description."}}})
    return (
        patch("app.routers.book_export.books_repo.get", new_callable=AsyncMock,
              return_value=fake_book({"status": "generated"}) if book is None else book),
        patch("app.routers.book_export.books_repo.get_chapters", new_callable=AsyncMock,
              return_value=_chapters() if chapters is None else chapters),
        patch("app.routers.book_export.render_pdf", render or (lambda html: FAKE_PDF)),
    )


@pytest.mark.asyncio
async def test_export_original_by_default(client):
    seen = {}

    def render(html):
        seen["html"] = html
        return FAKE_PDF

    p1, p2, p3 = _patches(render=render)
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert 'filename="test-book.pdf"' in resp.headers["content-disposition"]
    assert resp.content == FAKE_PDF
    html = seen["html"]
    assert html.index("Primero") < html.index("Segundo")      # book order, not list order
    assert "One" not in html                                   # translation left out


@pytest.mark.asyncio
async def test_export_selected_version(client):
    seen = {}
    p1, p2, p3 = _patches(render=lambda html: seen.setdefault("html", html) and FAKE_PDF)
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["t1"]})
    assert resp.status_code == 200
    assert "test-book-english.pdf" in resp.headers["content-disposition"]
    assert "Version: English" in seen["html"] and "<h1>Test Book EN</h1>" in seen["html"]
    assert ">First<" in seen["html"]                           # "[English]" suffix stripped


@pytest.mark.asyncio
async def test_export_foreign_chapter_ids_rejected(client):
    p1, p2, p3 = _patches()
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["c1", "other-book-ch"]})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_export_without_content_is_422(client):
    empty = [fake_chapter({"content": ""})]
    p1, p2, p3 = _patches(chapters=empty)
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf")
    assert resp.status_code == 422
    assert "contenido" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_export_other_users_book_is_403(client):
    p1, p2, p3 = _patches(book=fake_book({"userId": "someone-else"}))
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_export_missing_book_is_404(client):
    with patch("app.routers.book_export.books_repo.get", new_callable=AsyncMock, return_value=None):
        resp = await client.post(f"{API}/nope/export/pdf")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_export_render_failure_is_readable(client):
    def boom(html):
        raise RuntimeError("fuente no encontrada")

    p1, p2, p3 = _patches(render=boom)
    with p1, p2, p3:
        resp = await client.post(f"{API}/book-001/export/pdf")
    assert resp.status_code == 500
    assert "fuente no encontrada" in resp.json()["detail"]


def test_html_escapes_titles(app):
    from app.routers.book_export import build_book_html
    book = fake_book({"title": "<script>x</script>"})
    html = build_book_html(book, [fake_chapter({"title": "A & B"})])
    assert "<script>x" not in html and "&lt;script&gt;" in html
    assert "A &amp; B" in html


def test_real_pdf_render_blocks_remote_images(app):
    """End-to-end with WeasyPrint (skipped where it isn't installed)."""
    pytest.importorskip("weasyprint")
    from app.routers.book_export import build_book_html, render_pdf
    html = build_book_html(fake_book(), [fake_chapter({
        "content": '<h2>Hola ñandú</h2><p>Texto</p><img src="http://169.254.169.254/latest/meta-data">'})])
    pdf = render_pdf(html)
    assert pdf.startswith(b"%PDF")


# ── Chapter count ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_book_stores_chapter_count(client):
    create = AsyncMock(return_value=fake_book({"chapterCount": 9}))
    with patch("app.routers.books.books_repo.create", create):
        resp = await client.post(API, json={"title": "Libro nuevo", "description": "Una descripción larga.",
                                            "chapterCount": 9})
    assert resp.status_code == 201
    assert create.await_args.args[0]["chapterCount"] == 9


@pytest.mark.asyncio
@pytest.mark.parametrize("n", [0, 16])
async def test_create_book_rejects_out_of_range_count(client, n):
    resp = await client.post(API, json={"title": "Libro nuevo", "description": "Una descripción larga.",
                                        "chapterCount": n})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_generate_chapters_accepts_snake_case_count(client):
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=[]),
        patch("app.routers.books.jobs_repo.create_job", new_callable=AsyncMock, return_value={"id": "job-9"}),
        patch("app.routers.books.task_generate_chapters.delay") as delay,
    ):
        resp = await client.post(f"{API}/book-001/chapters/generate", json={"chapter_count": 12})
    assert resp.status_code == 202
    assert delay.call_args.args[3] == 12


def test_generate_chapters_task_caps_to_requested_count(app):
    """The model may return more chapters than asked: only N are stored, and the
    book's chapterCount reflects the originals actually created."""
    from app.workers.tasks import content_tasks as ct

    stored = []

    async def create_chapter(book_id, data):
        doc = {"id": f"ch-{len(stored)}", **data}
        stored.append(doc)
        return doc

    llm = AsyncMock(return_value=[{"title": f"T{i}", "description": ""} for i in range(7)])
    with (
        patch.object(ct.gemini_service, "generate_chapters", llm),
        patch.object(ct.books_repo, "create_chapter", side_effect=create_chapter),
        patch.object(ct.books_repo, "get_chapters", new_callable=AsyncMock, side_effect=lambda _id: list(stored)),
        patch.object(ct.books_repo, "update", new_callable=AsyncMock) as update,
        patch.object(ct.jobs_repo, "update_progress", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "complete_job", new_callable=AsyncMock),
    ):
        ct.task_generate_chapters.run("job-1", "book-001", fake_book(), 4)
    assert [c["title"] for c in stored] == ["T0", "T1", "T2", "T3"]
    assert llm.await_args.kwargs["chapter_count"] == 4
    update.assert_awaited_with("book-001", {"status": "outlined", "chapterCount": 4})



# ── Translated versions: everything in the target language ───────────────────

def test_labels_for_language_names_and_codes(app):
    from app.routers.book_export import labels_for
    assert labels_for(None)["contents"] == "Contenido"
    assert labels_for("English")["contents"] == "Contents"
    assert labels_for("Portuguese (Brazil)")["chapter"] == "Capítulo"
    assert labels_for("pt-BR")["contents"] == "Sumário"
    assert labels_for("French")["chapter"] == "Chapitre"
    assert labels_for("Japanese")["contents"] == "Contents"      # unknown → English labels


@pytest.mark.asyncio
async def test_english_pdf_translates_title_labels_and_stale_chapter_titles(client):
    """Old translation: chapter title still in Spanish and no cached book title."""
    book = fake_book({"title": "Guía de Ventas", "description": "Un libro sobre ventas."})
    chapters = [fake_chapter({"id": "t1", "title": "Introducción [English]", "language": "English",
                              "sourceChapterId": "c1", "content": "<p>Hello</p>"})]
    seen = {}
    titles = {"Introducción": "Introduction", "Guía de Ventas": "Sales Guide"}
    tr_title = AsyncMock(side_effect=lambda title, target_language: titles[title])
    tr_content = AsyncMock(return_value="<p>A book about sales.</p>")
    update, update_ch = AsyncMock(), AsyncMock()
    with (
        patch("app.routers.book_export.books_repo.get", new_callable=AsyncMock, return_value=book),
        patch("app.routers.book_export.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters),
        patch("app.routers.book_export.books_repo.update", update),
        patch("app.routers.book_export.books_repo.update_chapter", update_ch),
        patch("app.routers.book_export.gemini_service.translate_title", tr_title),
        patch("app.routers.book_export.gemini_service.translate_content", tr_content),
        patch("app.routers.book_export.render_pdf", lambda h: seen.setdefault("html", h) and FAKE_PDF),
    ):
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["t1"]})
    assert resp.status_code == 200
    html = seen["html"]
    assert "<h1>Sales Guide</h1>" in html and "A book about sales." in html
    assert ">Introduction<" in html and "Introducción" not in html and "Guía de Ventas" not in html
    assert "Contents" in html and "Chapter 1" in html and "1 chapters" in html and "Version: English" in html
    assert "Contenido" not in html and "Capítulo" not in html
    assert '<html lang="en">' in html
    # fixed title saved back (editor shows it too) and cover texts cached on the book
    update_ch.assert_awaited_once_with("book-001", "t1", {"title": "Introduction [English]", "titleLanguage": "English"})
    cached = update.await_args.args[1]["translations"]["English"]
    assert cached["title"] == "Sales Guide" and cached["sourceTitle"] == "Guía de Ventas"


@pytest.mark.asyncio
async def test_cached_translations_skip_the_model(client):
    tr = AsyncMock()
    seen = {}
    p1, p2, p3 = _patches(render=lambda h: seen.setdefault("html", h) and FAKE_PDF)
    with p1, p2, p3, patch("app.routers.book_export.gemini_service.translate_title", tr), \
            patch("app.routers.book_export.gemini_service.translate_content", tr):
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["t1"]})
    assert resp.status_code == 200
    tr.assert_not_awaited()
    assert "<h1>Test Book EN</h1>" in seen["html"]


@pytest.mark.asyncio
async def test_cache_is_ignored_when_original_title_changed(client):
    book = fake_book({"title": "Nuevo título", "translations": {"English": {
        "title": "Old EN", "description": "x", "sourceTitle": "Viejo título", "sourceDescription": "A test book description."}}})
    tr_title = AsyncMock(return_value="New title")
    seen = {}
    p1, p2, p3 = _patches(book=book, render=lambda h: seen.setdefault("html", h) and FAKE_PDF)
    with p1, p2, p3, patch("app.routers.book_export.gemini_service.translate_title", tr_title), \
            patch("app.routers.book_export.gemini_service.translate_content", AsyncMock(return_value="desc")), \
            patch("app.routers.book_export.books_repo.update", AsyncMock()):
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["t1"]})
    assert resp.status_code == 200
    assert "<h1>New title</h1>" in seen["html"] and "Old EN" not in seen["html"]


@pytest.mark.asyncio
async def test_model_failure_still_exports_with_original_texts(client):
    book = fake_book({"title": "Guía de Ventas"})
    chapters = [fake_chapter({"id": "t1", "title": "Intro [English]", "language": "English",
                              "sourceChapterId": "c1", "content": "<p>Hello</p>"})]
    seen = {}
    boom = AsyncMock(side_effect=RuntimeError("NVIDIA caído"))
    with (
        patch("app.routers.book_export.books_repo.get", new_callable=AsyncMock, return_value=book),
        patch("app.routers.book_export.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters),
        patch("app.routers.book_export.gemini_service.translate_title", boom),
        patch("app.routers.book_export.gemini_service.translate_content", boom),
        patch("app.routers.book_export.render_pdf", lambda h: seen.setdefault("html", h) and FAKE_PDF),
    ):
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["t1"]})
    assert resp.status_code == 200
    assert "Guía de Ventas" in seen["html"] and "Contents" in seen["html"]


@pytest.mark.asyncio
async def test_spanish_segment_variant_needs_no_translation(client):
    chapters = [fake_chapter({"id": "s1", "title": "Intro [Fintech · CFO]", "segmentLabel": "Fintech · CFO",
                              "sourceChapterId": "c1", "content": "<p>Hola</p>"})]
    tr = AsyncMock()
    seen = {}
    p1, p2, p3 = _patches(chapters=chapters, render=lambda h: seen.setdefault("html", h) and FAKE_PDF)
    with p1, p2, p3, patch("app.routers.book_export.gemini_service.translate_title", tr):
        resp = await client.post(f"{API}/book-001/export/pdf", json={"chapterIds": ["s1"]})
    assert resp.status_code == 200
    tr.assert_not_awaited()
    assert "Versión: Segmento: Fintech · CFO" in seen["html"] and ">Intro<" in seen["html"]


@pytest.mark.parametrize("save_as", ["new_version", "overwrite"])
def test_translate_task_translates_titles_in_both_modes(app, save_as):
    from app.workers.tasks import content_tasks as ct
    original = fake_chapter({"id": "c1", "title": "Introducción", "content": "<p>Hola</p>"})
    create, update = AsyncMock(), AsyncMock()
    with (
        patch.object(ct.gemini_service, "translate_content", AsyncMock(return_value="<p>Hello</p>")),
        patch.object(ct.gemini_service, "translate_title", AsyncMock(return_value="Introduction")),
        patch.object(ct.books_repo, "get_chapters", AsyncMock(return_value=[original])),
        patch.object(ct.books_repo, "create_chapter", create),
        patch.object(ct.books_repo, "update_chapter", update),
        patch.object(ct.jobs_repo, "update_progress", AsyncMock()),
        patch.object(ct.jobs_repo, "complete_job", AsyncMock()),
    ):
        ct.task_translate_book.run("job-1", fake_book(), [original],
                                   {"targetLanguage": "English", "saveAs": save_as})
    if save_as == "new_version":
        data = create.await_args.args[1]
        assert data["title"] == "Introduction [English]" and data["titleLanguage"] == "English"
    else:
        data = update.await_args.args[2]
        assert data["title"] == "Introduction" and data["titleLanguage"] == "English"
        assert data["language"] == "English"
