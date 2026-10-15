"""RF-MKT-07 — brand guidelines are applied silently (no meta-commentary that
leaks the guideline or the forbidden word)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

LEAKY = ('No podemos usar la palabra "revolucionario" según las directrices de marca. '
         'Aquí tienes un post de 120 palabras:\n\n'
         'Lanzamos nuestra nueva plataforma de ventas con IA. Noondalton está aquí para ayudarte.')
CLEAN = 'Lanzamos nuestra nueva plataforma de ventas con IA. Noondalton está aquí para ayudarte.'
BRAND = {"tone": "cercano", "allowed": ["Noondalton"], "forbidden": ["revolucionario"]}


def test_strip_meta_commentary_plain_and_html(app):
    from app.services.brand_service import strip_meta_commentary
    assert strip_meta_commentary(LEAKY) == CLEAN
    html = "<p>Here is the revised text without the forbidden word:</p><p>Real content.</p><p>Note: I avoided the forbidden word as per the guidelines.</p>"
    assert strip_meta_commentary(html) == "<p>Real content.</p>"


def test_strip_meta_keeps_real_content(app):
    from app.services.brand_service import strip_meta_commentary
    text = "A continuación veremos cómo vender con IA.\n\nSegundo párrafo."
    assert strip_meta_commentary(text) == text                    # legit opening untouched
    assert strip_meta_commentary("Solo un párrafo sobre directrices.") == "Solo un párrafo sobre directrices."


def test_instructions_require_silent_application(app):
    from app.services.brand_service import build_brand_instructions, build_fix_prompt
    assert "SILENTLY" in build_brand_instructions(BRAND)
    assert "do not mention the forbidden" in build_fix_prompt("x", ["revolucionario"])


@pytest.mark.asyncio
async def test_chat_completion_removes_leaked_preamble(app):
    from app.services import gemini_service as g
    from app.services.brand_service import brand_context, get_enforcement_events
    raw = AsyncMock(return_value=LEAKY)
    with patch.object(g, "_raw_completion", raw), brand_context(BRAND):
        out = await g._chat_completion([{"role": "user", "content": "Escribe un post revolucionario"}])
        events = get_enforcement_events()
    assert out == CLEAN
    assert raw.await_count == 1            # preamble stripped → no forbidden word → no fix pass
    assert events == []


@pytest.mark.asyncio
async def test_fix_pass_output_is_also_cleaned(app):
    from app.services import gemini_service as g
    from app.services.brand_service import brand_context
    first = "Nuestra plataforma revolucionaria de ventas.\n\nSegundo párrafo."
    fixed = 'Aquí tienes el texto corregido sin "revolucionario":\n\nNuestra plataforma innovadora de ventas.\n\nSegundo párrafo.'
    with patch.object(g, "_raw_completion", AsyncMock(side_effect=[first, fixed])), brand_context(BRAND):
        out = await g._chat_completion([{"role": "user", "content": "x"}])
    assert out == "Nuestra plataforma innovadora de ventas.\n\nSegundo párrafo."


@pytest.mark.asyncio
async def test_preview_never_reports_contains_and_corrected_for_same_word(client):
    with patch("app.services.gemini_service._raw_completion",
               AsyncMock(side_effect=["Plataforma revolucionaria.\n\nOtro.", "Plataforma revolucionaria.\n\nOtro."])):
        resp = await client.post("/api/v1/settings/brand/preview",
                                 json={"prompt": "x", "brand": {"enabled": True, "forbiddenWords": ["revolucionario"]}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["forbiddenFound"] == ["revolucionario"] and body["autoCorrected"] == []


@pytest.mark.parametrize("text,hit", [
    ("una plataforma revolucionaria", True), ("productos revolucionarios", True),
    ("ideas revolucionarias", True), ("algo REVOLUCIONARIO", True), ("revolución", False),
])
def test_forbidden_matches_gender_and_number(app, text, hit):
    from app.services.brand_service import find_forbidden
    assert bool(find_forbidden(text, ["revolucionario"])) is hit


def test_forbidden_multiword_and_plural(app):
    from app.services.brand_service import find_forbidden
    assert find_forbidden("los mejores precios bajos", ["precio bajo"]) == ["precio bajo"]
    assert find_forbidden("varios leads", ["lead"]) == ["lead"]
