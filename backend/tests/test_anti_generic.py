"""Anti-generic writing — stock filler ("en el mundo actual…") is detected, fed back to the
retry loop and rewritten once; the rules reach every generation prompt."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.services.quality import ANTI_GENERIC_RULES, find_generic, is_better_rewrite


# ── detector ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("En el mundo actual, las ventas cambian.", ["en el mundo actual"]),
    ("Hoy en día todos venden online.", ["hoy en día"]),
    ("Lleva tu negocio al siguiente nivel.", ["lleva tu negocio al siguiente nivel"]),
    ("No dudes en escribirnos. Sin lugar a dudas, funciona.", ["no dudes en", "sin lugar a dudas"]),
    ("In today's fast-paced world, brands must adapt.", ["in today's fast-paced world"]),
    ("This game-changer will help you delve into data.", ["game-changer", "delve"]),
    ("<p>En la era <strong>digital</strong> compramos distinto.</p>", ["en la era digital"]),
    ("Es importante destacar que HOY EN DÍA importa.", ["es importante destacar", "hoy en día"]),
])
def test_generic_phrases_are_found(app, text, expected):
    assert find_generic(text) == expected


@pytest.mark.parametrize("text", [
    "",
    "Vendimos 40 pies de limón el sábado; el 30% se compró por Instagram.",
    "El día de hoy abrimos a las 9. Nuestra masa descansa 24 horas.",
    "Subimos el nivel de stock de limones antes del feriado.",
    "Develamos el nuevo sabor el viernes.",           # not "delve"
])
def test_specific_copy_is_not_flagged(app, text):
    assert find_generic(text) == []


@pytest.mark.parametrize("text, expected", [
    ("No es solo una tienda, es una comunidad.", ["no es solo una tienda, es"]),
    ("En conclusión, conviene medir.", ["en conclusión,"]),
    ("¿Sabías que el 80% de tus clientes ya compra por el celular?", ["¿sabías que"]),
    ("Imagina un mundo sin carritos abandonados.", ["imagina un"]),
    ("Una estrategia holística con sinergias.", ["holística", "sinergias"]),
    ("It's not just a tool, it's a movement.", ["it's not just a tool, it's"]),
    ("Seamless setup. In conclusion, it works.", ["seamless", "in conclusion,"]),
])
def test_structural_ai_tells_are_found(app, text, expected):
    assert find_generic(text) == expected


def test_em_dash_is_flagged_only_when_repeated(app):
    from app.services.quality import EM_DASH_LABEL
    assert find_generic("Abrimos el sábado — a las 9 — con cupos.") == []
    assert find_generic("A — b — c — d.") == [EM_DASH_LABEL]


@pytest.mark.parametrize("text", [
    "No es una oferta permanente: dura hasta el domingo.",
    "No solo vendemos zapatillas; también las limpiamos.",
    "Al final del taller medimos la conversión semana a semana.",
    "El resumen del pedido llega por correo.",
])
def test_human_constructions_are_not_flagged(app, text):
    assert find_generic(text) == []


def test_repeated_phrase_is_reported_once(app):
    assert find_generic("Hoy en día A. Hoy en día B.") == ["hoy en día"]


# ── rewrite acceptance ────────────────────────────────────────────────────────

def test_rewrite_must_remove_filler_without_gutting_the_text(app):
    original = "<p>" + "texto concreto " * 20 + " hoy en día </p>"
    before = find_generic(original)
    good = original.replace(" hoy en día ", "")
    assert is_better_rewrite(original, good, before, find_generic(good))
    assert not is_better_rewrite(original, original, before, find_generic(original))     # nothing changed
    assert not is_better_rewrite(original, "", before, [])                               # empty
    assert not is_better_rewrite(original, "<p>ok</p>", before, [])                      # deleted the content


# ── remove_generic (one corrective pass) ──────────────────────────────────────

@pytest.mark.asyncio
async def test_clean_text_costs_no_extra_call(app):
    from app.services import gemini_service as g
    chat = AsyncMock()
    with patch.object(g, "_chat_completion", chat):
        assert await g.remove_generic("Vendimos 40 pies el sábado.") == "Vendimos 40 pies el sábado."
    chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_generic_text_gets_one_corrective_rewrite(app):
    from app.services import gemini_service as g
    original = "Hoy en día vender es difícil. Nuestros pies de limón se hornean cada mañana en Ñuñoa y salen a las 8."
    fixed = "Nuestros pies de limón se hornean cada mañana en Ñuñoa y salen a las 8."
    chat = AsyncMock(return_value=fixed)
    with patch.object(g, "_chat_completion", chat):
        out = await g.remove_generic(original)
    assert out == fixed and chat.await_count == 1
    assert "hoy en día" in chat.await_args.args[0][0]["content"]


@pytest.mark.asyncio
async def test_failed_rewrite_keeps_the_original(app):
    from app.services import gemini_service as g
    original = "Hoy en día vender es difícil. Nuestros pies de limón se hornean cada mañana en Ñuñoa."
    with patch.object(g, "_chat_completion", AsyncMock(return_value=original)):
        assert await g.remove_generic(original) == original


# ── the rules reach every generation path ─────────────────────────────────────

def _article(extra: str = "") -> str:
    para = "<p>" + "Calificamos leads con tres señales concretas del CRM y del correo. " * 6 + "</p>"
    return ("<h1>Cómo calificar leads B2B</h1>" + extra + para
            + "".join(f"<h2>Sección {i}</h2>{para}" for i in range(1, 4)) + para)


@pytest.mark.asyncio
async def test_document_with_filler_is_retried_with_the_phrase_as_feedback(app):
    from app.services import content_agents
    chat = AsyncMock(side_effect=[_article("<p>En el mundo actual, calificar leads es clave.</p>"), _article()])
    with patch.object(content_agents.gemini_service, "_chat_completion", chat):
        doc = await content_agents.write_document("article", "TOPIC: leads", "Español", "professional")
    assert chat.await_count == 2
    assert "en el mundo actual" in chat.await_args_list[1].args[0][-1]["content"]
    assert "en el mundo actual" not in doc["html"].lower()


def test_document_prompt_carries_the_rules(app):
    from app.services import content_agents
    user = content_agents.build_messages(content_agents.AGENTS["article"], "TOPIC: x", "Español", "tone")[1]
    assert ANTI_GENERIC_RULES in user["content"]


@pytest.mark.asyncio
async def test_chapter_and_social_prompts_carry_the_rules_and_get_the_filler_pass(app):
    from app.services import content_agents, gemini_service as g
    chat = AsyncMock(return_value="<p>Texto específico sobre pies de limón de Ñuñoa.</p>")
    with patch.object(g, "_chat_completion", chat):
        await g.generate_chapter_content("Libro", "desc", "Capítulo uno", "dir")
        await g.generate_social_posts("Libro", "resumen", ["linkedin"])
    assert all("WRITING QUALITY" in c.args[0][0]["content"] for c in chat.await_args_list)

    chat = AsyncMock(return_value="Post concreto sobre pies de limón.")
    with patch.object(content_agents.gemini_service, "_chat_completion", chat):
        await content_agents.write_social_posts("TOPIC: x", ["linkedin"], "Español")
    assert "WRITING QUALITY" in chat.await_args.args[0][0]["content"]


# ── trato único, absolutos, formato del chat y posts de Publicaciones ─────────

def test_rules_carry_single_address_and_no_unbacked_absolutes(app):
    from app.services.quality import ADDRESS_RULE, NO_ABSOLUTES_RULE
    assert ADDRESS_RULE in ANTI_GENERIC_RULES and NO_ABSOLUTES_RULE in ANTI_GENERIC_RULES
    assert "ONE form" in ADDRESS_RULE and "«tú»" in ADDRESS_RULE


def test_professional_tone_is_no_longer_asked_to_be_formal(app):
    from app.services import gemini_service as g
    assert "formal" not in g.STYLE_PROMPTS["professional"].lower()


def test_chat_prompt_asks_for_plain_text(app):
    from app.services import gemini_service as g
    assert g.CHAT_FORMAT_RULES in g.SYSTEM_PROMPT and "No markdown" in g.SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_chat_reply_is_returned_without_markdown(app):
    from app.services import gemini_service as g
    raw = "### Título\n\n* **Primero:** el aviso\n* Segundo"
    with patch.object(g, "_chat_completion", AsyncMock(return_value=raw)):
        reply = await g.chat_response("¿cómo aviso que es publicidad?", [])
    assert reply == "Título\n\n- Primero: el aviso\n- Segundo"


@pytest.mark.asyncio
async def test_publication_posts_get_the_writing_rules_and_the_filler_pass(app):
    from app.services import channel_adapter as ca
    from app.services import gemini_service as g
    seen = []

    async def chat(messages, *a, **k):
        seen.append(messages[-1]["content"])
        return "Hoy en día todos venden online." if len(seen) == 1 else "Vendimos 40 pares el sábado."

    with patch.object(g, "_chat_completion", AsyncMock(side_effect=chat)):
        post = await ca._write_post("linkedin", "TOPIC: zapatillas", "Español", "professional", "")
    assert "WRITING QUALITY" in seen[0] and "ONE form" in seen[0]          # the rules reached the prompt
    assert post["content"] == "Vendimos 40 pares el sábado." and len(seen) == 2   # filler found → one rewrite


@pytest.mark.asyncio
async def test_seo_prompt_keeps_a_single_form_of_address(app):
    from app.services import seo_ai
    from app.services.quality import ADDRESS_RULE
    assert ADDRESS_RULE in seo_ai._prompt("texto " * 40, "Título", "calificar leads", "Español", "article", None)


# ── posts: largo razonable y cierre variado ───────────────────────────────────

@pytest.mark.parametrize("text, expected", [
    ("¿Cómo defines hoy tus filtros? Te leo en los comentarios.", ["te leo en los comentarios"]),
    ("Cuéntame en los comentarios cómo lo haces.", ["cuéntame en los comentarios"]),
    ("Let me know in the comments what you think.", ["let me know in the comments"]),
])
def test_comment_bait_closers_are_found(app, text, expected):
    assert find_generic(text) == expected


def test_post_prompts_ask_for_a_short_post_and_a_varied_ending(app):
    from app.services import channel_adapter as ca
    from app.services.quality import POST_CLOSING_RULE
    linkedin = ca.POST_SPECS["linkedin"]
    assert "1400" in linkedin.target and POST_CLOSING_RULE in linkedin.rules
    assert POST_CLOSING_RULE in ca._post_prompt(linkedin, "TOPIC: x", "Español", "professional", "")
    assert POST_CLOSING_RULE in ca.POST_SPECS["facebook"].rules and POST_CLOSING_RULE in ca.POST_SPECS["instagram"].rules


@pytest.mark.asyncio
async def test_direct_social_posts_get_length_target_and_closing_rule(app):
    from app.services import content_agents, gemini_service
    seen = []

    async def chat(messages, *a, **k):
        seen.append(messages[-1]["content"])
        return "Vendimos 40 pares el sábado."

    with patch.object(gemini_service, "_chat_completion", AsyncMock(side_effect=chat)):
        await content_agents.write_social_posts("TOPIC: zapatillas", ["linkedin"], "Español", "professional")
    assert "LENGTH TARGET: 900 to 1400 characters" in seen[0]
    assert "Do not close every post with a question" in seen[0]
