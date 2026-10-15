"""
Chapters are written knowing the whole outline, and a chapter added by hand with
a placeholder title ("Capítulo 4") gets a real subject + title instead of
repeating chapter 1 (seen 08-oct: new chapter re-wrote "Fundamentos…").
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import fake_book, fake_chapter


def test_placeholder_titles(app):
    from app.services.gemini_service import is_placeholder_title
    for t in ["Capítulo 4", "capitulo 12", "Chapter 3", "", "  ", None, "Cap. 2", "7"]:
        assert is_placeholder_title(t), t
    for t in ["Ética y futuro", "Capítulo final: casos de éxito", "Chapter 3: Pricing", "IA en el CRM"]:
        assert not is_placeholder_title(t), t


def test_split_leading_h1(app):
    from app.services.gemini_service import split_leading_h1
    assert split_leading_h1("<h1>Casos <em>reales</em></h1>\n<p>x</p>") == ("Casos reales", "<p>x</p>")
    assert split_leading_h1("<p>x</p><h1>later</h1>") == (None, "<p>x</p><h1>later</h1>")


@pytest.mark.asyncio
async def test_prompt_includes_outline_and_placeholder_rule(app):
    from app.services import gemini_service as gs
    chat = AsyncMock(return_value="<p>ok</p>")
    with patch.object(gs, "_chat_completion", chat):
        await gs.generate_chapter_content("Libro", "Desc", "Capítulo 4", "",
                                          outline=["Fundamentos", "CRM", "Ética", "Capítulo 4"], position=4)
    prompt = chat.await_args.args[0][0]["content"]
    assert "1. Fundamentos" in prompt and "4. Capítulo 4" in prompt
    assert "You are writing chapter 4" in prompt
    assert "no subject yet" in prompt and "<h1>" in prompt
    assert "Do NOT repeat the chapter title" not in prompt

    with patch.object(gs, "_chat_completion", chat):
        await gs.generate_chapter_content("Libro", "Desc", "Ética", "", outline=["A", "Ética"], position=2)
    prompt = chat.await_args.args[0][0]["content"]
    assert "no subject yet" not in prompt and "Do NOT repeat the chapter title" in prompt


def _run_all(chapters_to_write, stored, llm_output):
    from app.workers.tasks import content_tasks as ct
    updates = {}
    llm = AsyncMock(side_effect=llm_output)
    with (
        patch.object(ct.gemini_service, "_chat_completion", llm),
        patch.object(ct.books_repo, "get_chapters", new_callable=AsyncMock, return_value=stored),
        patch.object(ct.books_repo, "update_chapter", new_callable=AsyncMock,
                     side_effect=lambda b, cid, d: updates.setdefault(cid, d)),
        patch.object(ct.books_repo, "update", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "update_progress", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "complete_job", new_callable=AsyncMock),
    ):
        ct.task_generate_all_content.run("job-1", "book-001", fake_book(), chapters_to_write)
    return updates, llm


def test_only_missing_chapter_gets_outline_and_real_title(app):
    stored = [
        fake_chapter({"id": "c1", "title": "Fundamentos", "orderIndex": 0}),
        fake_chapter({"id": "c2", "title": "IA en el CRM", "orderIndex": 1}),
        fake_chapter({"id": "c1-en", "title": "Fundamentals", "orderIndex": 2, "sourceChapterId": "c1"}),
        fake_chapter({"id": "c4", "title": "Capítulo 4", "orderIndex": 3, "contentAvailable": False, "content": ""}),
    ]
    updates, llm = _run_all([stored[3]], stored,
                            ["<h1>Casos de éxito y métricas</h1><p>Contenido nuevo.</p>"])
    prompt = llm.await_args.args[0][0]["content"]
    assert "1. Fundamentos" in prompt and "2. IA en el CRM" in prompt and "Fundamentals" not in prompt
    assert "You are writing chapter 3" in prompt
    assert updates["c4"]["title"] == "Casos de éxito y métricas"
    assert updates["c4"]["content"] == "<p>Contenido nuevo.</p>"


def test_real_title_is_never_renamed(app):
    stored = [fake_chapter({"id": "c1", "title": "Fundamentos", "orderIndex": 0})]
    updates, _ = _run_all(stored, stored, ["<h1>Otra cosa</h1><p>x</p>"])
    assert "title" not in updates["c1"]


def test_leading_h1_that_repeats_the_title_is_dropped(app):
    stored = [fake_chapter({"id": "c1", "title": "Fundamentos de la IA en ventas B2B: ¿Cómo transformar tu proceso?", "orderIndex": 0})]
    updates, _ = _run_all(stored, stored,
                          ["<h1>Fundamentos de la IA en ventas B2B: ¿cómo transformar tu proceso?</h1><p>x</p>"])
    assert updates["c1"]["content"] == "<p>x</p>"
    assert "title" not in updates["c1"]
