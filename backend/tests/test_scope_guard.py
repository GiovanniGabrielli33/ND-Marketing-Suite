"""Scope guard — the assistant only works on marketing; anything else is redirected.

Trigger: the chat assistant answered a lemon pie recipe. Inside marketing it must always
answer (never "no tengo información"); outside it, it redirects without doing the task."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.services import domain_guard
from app.services.domain_guard import DEFAULT_REDIRECT, ScopeVerdict, _parse_verdict, classify_scope

OFF_TOPIC = json.dumps({
    "in_scope": False,
    "reply": "Yo me dedico a marketing. ¿Quieres que armemos un post para promocionar tu pie de limón?",
})
IN_SCOPE = json.dumps({"in_scope": True, "reply": ""})


# ── parsing: only an explicit in_scope=false blocks; everything else fails open ──

def test_off_topic_verdict_carries_the_redirect(app):
    v = _parse_verdict(OFF_TOPIC)
    assert v.in_scope is False and "pie de limón" in v.reply


def test_in_scope_verdict(app):
    assert _parse_verdict(IN_SCOPE) == ScopeVerdict(True)


def test_off_topic_without_reply_uses_default_redirect(app):
    assert _parse_verdict('{"in_scope": false, "reply": ""}') == ScopeVerdict(False, DEFAULT_REDIRECT)
    assert _parse_verdict('{"in_scope": false}') == ScopeVerdict(False, DEFAULT_REDIRECT)
    assert _parse_verdict('{"in_scope": false, "reply": 42}') == ScopeVerdict(False, DEFAULT_REDIRECT)


def test_long_redirect_is_clipped(app):
    v = _parse_verdict(json.dumps({"in_scope": False, "reply": "palabra " * 200}))
    assert len(v.reply) <= domain_guard.MAX_REPLY_CHARS + 1


@pytest.mark.parametrize("raw", ["", "no sé", "{rota", "[]", '{"in_scope": "false"}', '{"in_scope": null}'])
def test_unexpected_classifier_output_fails_open(app, raw):
    assert _parse_verdict(raw).in_scope is True


def test_json_wrapped_in_fences_is_parsed(app):
    assert _parse_verdict(f"```json\n{OFF_TOPIC}\n```").in_scope is False


# ── classify_scope ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_classifier_sees_message_and_recent_history_and_skips_brand_pass(app):
    from app.services import gemini_service as g
    raw = AsyncMock(return_value=OFF_TOPIC)
    history = [{"role": "user", "content": f"turno {i}"} for i in range(10)]
    with patch.object(g, "_raw_completion", raw):
        v = await classify_scope("dame la receta del pie de limón", history)
    assert v.in_scope is False
    system, user = raw.await_args.args[0]
    assert system["role"] == "system" and "scope gate" in system["content"]
    assert "<message>\ndame la receta del pie de limón\n</message>" in user["content"]
    assert "turno 9" in user["content"] and "turno 5" not in user["content"]   # only the last 4 turns
    assert raw.await_count == 1


@pytest.mark.asyncio
async def test_classifier_error_lets_the_message_through(app):
    from app.services import gemini_service as g
    with patch.object(g, "_raw_completion", AsyncMock(side_effect=RuntimeError("provider down"))):
        assert (await classify_scope("hola", [])).in_scope is True


# ── answering prompt: second layer ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_answering_prompt_states_scope_and_forbids_no_information(app):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value="ok")
    with patch.object(g, "_chat_completion", chat):
        await g.chat_response("¿cómo mejoro mi newsletter?", [])
    system = chat.await_args.args[0][0]["content"]
    assert "SCOPE:" in system and "Never answer" in system
    assert "WRITING QUALITY" in system
    assert "Do not invent facts about the user's own business" in system


# ── POST /chat ────────────────────────────────────────────────────────────────

def _chat_patches(verdict, reply="Respuesta de marketing"):
    return (
        patch("app.routers.chat.classify_scope", AsyncMock(return_value=verdict)),
        patch("app.routers.chat.chat_response", AsyncMock(return_value=reply)),
        patch("app.routers.chat.load_brand", AsyncMock(return_value=None)),
    )


@pytest.mark.asyncio
async def test_off_topic_message_is_redirected_without_calling_the_answering_model(client):
    scope, answer, brand = _chat_patches(ScopeVerdict(False, "Me enfoco en marketing."))
    with scope, answer as llm, brand:
        res = await client.post("/api/v1/chat", json={"session_id": "s1", "message": "receta de pie de limón"})
    assert res.status_code == 200
    assert res.json() == {"response": "Me enfoco en marketing.", "session_id": "s1"}
    llm.assert_not_awaited()


@pytest.mark.asyncio
async def test_marketing_message_reaches_the_answering_model(client):
    scope, answer, brand = _chat_patches(ScopeVerdict(True))
    with scope as gate, answer as llm, brand:
        res = await client.post("/api/v1/chat", json={
            "session_id": "s2", "message": "¿qué publico esta semana?",
            "history": [{"role": "user", "content": "vendo pasteles"}]})
    assert res.status_code == 200 and res.json()["response"] == "Respuesta de marketing"
    llm.assert_awaited_once()
    assert gate.await_args.args[1] == [{"role": "user", "content": "vendo pasteles"}]   # follow-ups keep context
