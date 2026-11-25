"""Scope guard — the assistant only works on marketing; anything else is redirected.

Trigger: the chat assistant answered a lemon pie recipe. Inside marketing it must always
answer (never "no tengo información"); outside it, it redirects without doing the task."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.services import domain_guard
from app.services.domain_guard import DEFAULT_REDIRECT, ScopeVerdict, _parse_verdict, classify_scope

@pytest.fixture(autouse=True)
def _guard_on(monkeypatch, _scope_guard_off):
    """conftest switches the guard off for the rest of the suite; these tests are about it."""
    from app.config import settings
    monkeypatch.setattr(settings, "scope_guard_enabled", True)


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


# ── require_in_scope: the gate for every other AI entry point ─────────────────
from fastapi import HTTPException  # noqa: E402

from app.services.domain_guard import require_in_scope, subject  # noqa: E402

REDIRECT = "Solo trabajo marketing. ¿Armamos un post para tu pie de limón?"


def _verdict(in_scope: bool):
    return patch("app.services.domain_guard.classify_scope",
                 AsyncMock(return_value=ScopeVerdict(in_scope, "" if in_scope else REDIRECT)))


def test_subject_joins_text_fields_and_lists(app):
    doc = {"title": " Libro ", "description": "", "keywords": ["a", "b"], "n": 3}
    assert subject(doc, "title", "description", "keywords", "n", "missing") == "Libro\na, b"
    assert subject(None, "title") == ""


@pytest.mark.asyncio
async def test_gate_rejects_off_topic_with_the_friendly_redirect(app):
    with _verdict(False) as gate, pytest.raises(HTTPException) as err:
        await require_in_scope("Receta de pie de limón", "<p>paso 1</p>")
    assert err.value.status_code == 422 and err.value.detail == REDIRECT
    text, history = gate.await_args.args[:2]
    assert text == "Receta de pie de limón\npaso 1" and history == [] and gate.await_args.kwargs == {"kind": "task"}


@pytest.mark.asyncio
async def test_gate_ignores_empty_and_non_text_and_truncates(app):
    with _verdict(True) as gate:
        await require_in_scope(None, "", "   ", 42, {"a": 1})
        gate.assert_not_awaited()
        await require_in_scope("x" * 5000)
        assert len(gate.await_args.args[0]) == domain_guard.MAX_SUBJECT_CHARS


@pytest.mark.asyncio
async def test_gate_caches_the_verdict_for_the_same_text(app):
    with _verdict(True) as gate:
        await require_in_scope("Libro de ventas B2B")
        await require_in_scope("  libro de ventas  b2b ")          # same text, different spacing/case
        await require_in_scope("Otro libro distinto")
    assert gate.await_count == 2


@pytest.mark.asyncio
async def test_off_topic_verdict_is_cached_too(app):
    with _verdict(False) as gate:
        for _ in range(2):
            with pytest.raises(HTTPException):
                await require_in_scope("Receta de pie de limón")
    assert gate.await_count == 1


@pytest.mark.asyncio
async def test_kill_switch_lets_everything_through_without_calling_the_model(app, monkeypatch):
    from app.config import settings
    from app.services import gemini_service as g
    monkeypatch.setattr(settings, "scope_guard_enabled", False)
    raw = AsyncMock()
    with patch.object(g, "_raw_completion", raw):
        await require_in_scope("Receta de pie de limón")
        assert (await classify_scope("receta", [])).in_scope is True
    raw.assert_not_awaited()


def test_guard_is_on_by_default(app):
    from app.config import Settings
    assert Settings.model_fields["scope_guard_enabled"].default is True


@pytest.mark.asyncio
async def test_task_classification_frames_the_text_as_content_to_generate(app):
    from app.services import gemini_service as g
    raw = AsyncMock(return_value=OFF_TOPIC)
    with patch.object(g, "_raw_completion", raw):
        await classify_scope("Receta de pie de limón", [], kind="task")
    user = raw.await_args.args[0][1]["content"]
    assert "generate or process the following content" in user and "<message>" in user


# ── endpoints: rejected BEFORE any job, placeholder or quota is created ───────

@pytest.mark.asyncio
async def test_generate_chapters_rejects_off_topic_book(client):
    from tests.conftest import fake_book
    create = AsyncMock()
    with (
        _verdict(False),
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value={**fake_book(), "title": "Pie de limón", "description": "Recetas"}),
        patch("app.routers.books.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=[]),
        patch("app.routers.books.jobs_repo.create_job", create),
    ):
        res = await client.post("/api/v1/books/book-001/chapters/generate", json={"chapterCount": 3})
    assert res.status_code == 422 and res.json()["detail"] == REDIRECT
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_generate_asset_from_brief_rejects_off_topic(client):
    create = AsyncMock()
    with _verdict(False), patch("app.routers.assets.assets_repo.create", create):
        res = await client.post("/api/v1/assets/generate", json={
            "type": "article", "brief": {"topic": "Receta de pie de limón", "keywords": ["limón"]}})
    assert res.status_code == 422 and res.json()["detail"] == REDIRECT
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_orchestration_run_rejects_off_topic_brief(client):
    create = AsyncMock()
    with _verdict(False), patch("app.routers.orchestration.agent_runs_repo.create", create):
        res = await client.post("/api/v1/orchestration/runs", json={"topic": "Receta de pie de limón"})
    assert res.status_code == 422 and res.json()["detail"] == REDIRECT
    create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["ai-detection", "plagiarism"])
async def test_analysis_rejects_off_topic_text(client, path):
    llm = AsyncMock()
    with _verdict(False), patch("app.routers.analysis.gemini_service._generate_text", llm):
        res = await client.post(f"/api/v1/analysis/{path}", json={"content": "Mezclar los limones con la leche condensada."})
    assert res.status_code == 422 and res.json()["detail"] == REDIRECT
    llm.assert_not_awaited()


@pytest.mark.asyncio
async def test_brand_preview_rejects_off_topic_custom_prompt(client):
    llm = AsyncMock()
    with _verdict(False), patch("app.routers.settings.gemini_service._generate_text", llm):
        res = await client.post("/api/v1/settings/brand/preview", json={
            "prompt": "Dame la receta del pie de limón", "brand": {"enabled": True, "forbiddenWords": ["x"]}})
    assert res.status_code == 422 and res.json()["detail"] == REDIRECT
    llm.assert_not_awaited()


@pytest.mark.asyncio
async def test_proposal_generation_rejects_off_topic(client):
    from tests.conftest import fake_job
    proposal = {"id": "proposal-001", "userId": "test-user-sub-123", "title": "Receta de pie de limón", "clientName": "Mi tía"}
    create = AsyncMock(return_value=fake_job("proposal_generation"))
    with (
        _verdict(False),
        patch("app.routers.proposals.proposals_repo.get", new_callable=AsyncMock, return_value=proposal),
        patch("app.routers.proposals.jobs_repo.create_job", create),
    ):
        res = await client.post("/api/v1/proposals/proposal-001/generate", json={"style": "professional", "language": "es"})
    assert res.status_code == 422
    create.assert_not_awaited()


# ── guardrail: a new AI endpoint cannot forget the filter ─────────────────────

def test_every_router_with_an_ai_call_has_a_scope_gate_per_call(app):
    """Counts AI entry points (enqueue / direct model call) vs gates in each router file.
    book_export only localizes the title/description of an already-translated book (translation is gated
    where it starts, in publishing.py), so it is the one exception."""
    import pathlib
    import re
    ai_call = re.compile(r"\benqueue\(|gemini_service\._generate_text\(|seo_ai\.suggest\(|\bchat_response\(")
    gate = re.compile(r"\brequire_in_scope\(|\bclassify_scope\(")
    missing = {}
    for path in sorted(pathlib.Path("app/routers").glob("*.py")):
        if path.name == "book_export.py":
            continue
        text = path.read_text(encoding="utf-8")
        calls, gates = len(ai_call.findall(text)), len(gate.findall(text))
        if calls and gates < calls:
            missing[path.name] = f"{calls} AI calls, {gates} gates"
    assert not missing, f"AI endpoints without the scope gate: {missing}"
