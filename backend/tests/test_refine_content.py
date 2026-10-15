"""Directed AI editing of a chapter (refine) — the proposal must always be the
COMPLETE chapter, so accepting it in the editor never loses content."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

ORIGINAL = "<h2>Intro</h2>" + "".join(f"<p>Párrafo {i} con bastante texto de contenido original.</p>" for i in range(30))
EXAMPLE = "<h2>Ejemplo práctico</h2><p>Una pyme de software aplicó IA para priorizar cuentas.</p>"


@pytest.mark.asyncio
async def test_full_revision_is_returned_as_is(app):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value="```html\n" + ORIGINAL + EXAMPLE + "\n```")
    with patch.object(g, "_chat_completion", chat):
        out = await g.refine_content(ORIGINAL, "Agrega un ejemplo práctico al final")
    assert chat.await_count == 1
    assert out == ORIGINAL + EXAMPLE                              # fences stripped
    prompt = chat.await_args.args[0][0]["content"]
    assert "COMPLETE revised chapter" in prompt and "Do NOT use tables" in prompt


@pytest.mark.asyncio
async def test_partial_answer_is_retried(app):
    from app.services import gemini_service as g
    chat = AsyncMock(side_effect=[EXAMPLE, ORIGINAL + EXAMPLE])
    with patch.object(g, "_chat_completion", chat):
        out = await g.refine_content(ORIGINAL, "Agrega un ejemplo práctico al final")
    assert chat.await_count == 2
    assert "COMPLETE chapter" in chat.await_args_list[1].args[0][-1]["content"]
    assert out == ORIGINAL + EXAMPLE


@pytest.mark.asyncio
async def test_unchanged_answer_is_retried_with_feedback(app):
    """Real bug 07-oct: proposal 1894 → 1894 words, the instruction was ignored."""
    from app.services import gemini_service as g
    chat = AsyncMock(side_effect=[ORIGINAL, ORIGINAL + EXAMPLE])
    with patch.object(g, "_chat_completion", chat):
        out = await g.refine_content(ORIGINAL, "Agrega un ejemplo práctico al final")
    assert chat.await_count == 2
    assert "UNCHANGED" in chat.await_args_list[1].args[0][-1]["content"]
    assert out == ORIGINAL + EXAMPLE


@pytest.mark.asyncio
async def test_still_unchanged_fails_with_clear_message(app):
    from app.services import gemini_service as g
    with patch.object(g, "_chat_completion", AsyncMock(return_value=ORIGINAL)):
        with pytest.raises(ValueError, match="sin cambios"):
            await g.refine_content(ORIGINAL, "Agrega un ejemplo práctico al final")


def test_instruction_is_repeated_after_the_content(app):
    import asyncio
    from app.services import gemini_service as g
    chat = AsyncMock(return_value=ORIGINAL + EXAMPLE)
    with patch.object(g, "_chat_completion", chat):
        asyncio.get_event_loop().run_until_complete(g.refine_content(ORIGINAL, "Agrega X"))
    prompt = chat.await_args.args[0][0]["content"]
    assert prompt.index('NOW APPLY THE INSTRUCTION: "Agrega X"') > prompt.index(ORIGINAL)


@pytest.mark.asyncio
async def test_still_partial_after_retry_is_appended_not_replaced(app):
    from app.services import gemini_service as g
    with patch.object(g, "_chat_completion", AsyncMock(side_effect=[EXAMPLE, EXAMPLE])):
        out = await g.refine_content(ORIGINAL, "Agrega un ejemplo práctico al final")
    assert out.startswith(ORIGINAL) and out.endswith(EXAMPLE)  # nothing lost


@pytest.mark.asyncio
@pytest.mark.parametrize("instruction", ["Acorta este contenido a la mitad", "Shorten this content significantly", "Resume el capítulo"])
async def test_shortening_is_allowed(app, instruction):
    from app.services import gemini_service as g
    short = "<p>Versión corta.</p>"
    chat = AsyncMock(return_value=short)
    with patch.object(g, "_chat_completion", chat):
        out = await g.refine_content(ORIGINAL, instruction)
    assert out == short and chat.await_count == 1


@pytest.mark.asyncio
async def test_chapter_generation_forbids_tables_and_repeated_title(app):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value="<html><body><p>Hola</p></body></html>")
    with patch.object(g, "_chat_completion", chat):
        out = await g.generate_chapter_content("Libro", "Desc", "Capítulo X", "Directiva")
    prompt = chat.await_args.args[0][0]["content"]
    assert "Do NOT use tables" in prompt and "Do NOT repeat the chapter title" in prompt
    assert out == "<p>Hola</p>"
