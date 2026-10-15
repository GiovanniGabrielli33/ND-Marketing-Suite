"""Tests for RF-MKT-02 — personalization by buyer segment."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.services.segments import segment_key, segment_label
from tests.conftest import fake_book, fake_chapter, fake_job

API = "/api/v1/books"
FINTECH_CFO = {"industry": "Fintech", "companySize": "enterprise", "role": "CFO"}


# ── Pure helpers ──────────────────────────────────────────────────────────────

def test_segment_label_and_key():
    assert segment_label(FINTECH_CFO) == "Fintech · Gran empresa · CFO"
    assert segment_label({"role": "  CMO "}) == "CMO"
    # identity is case/whitespace-insensitive → same variant gets replaced
    assert segment_key(FINTECH_CFO) == segment_key({"industry": " fintech", "companySize": "enterprise", "role": "cfo"})
    assert segment_key({"companySize": "huge"}) == "||"   # unknown size ignored


# ── Endpoint ──────────────────────────────────────────────────────────────────

def _chapters():
    return [
        fake_chapter({"id": "ch-1"}),
        fake_chapter({"id": "ch-2", "content": ""}),                                   # no content
        fake_chapter({"id": "ch-1-en", "sourceChapterId": "ch-1", "language": "English"}),  # translation
    ]


@pytest.mark.asyncio
async def test_personalize_whole_book_uses_original_chapters_with_content(client):
    job = fake_job("book_personalization")
    with (
        patch("app.routers.personalization.books_repo.get",          new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.personalization.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.personalization.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.personalization.jobs_repo.create_job",    new_callable=AsyncMock, return_value=job) as create,
        patch("app.routers.personalization.task_personalize_content.delay", return_value=None) as delay,
    ):
        resp = await client.post(f"{API}/book-001/personalize", json={
            "segments": [FINTECH_CFO, {"industry": "FINTECH", "companySize": "enterprise", "role": "cfo"}],
        })
    assert resp.status_code == 202
    assert resp.json()["job_id"] == "job-001"
    _, _, chapters, segments = delay.call_args.args
    assert [c["id"] for c in chapters] == ["ch-1"]          # no translation, no empty chapter
    assert len(segments) == 1                                # duplicate segment removed
    meta = create.call_args.args[2]
    assert meta["chapterIds"] == ["ch-1"] and meta["segments"] == ["Fintech · Gran empresa · CFO"]


@pytest.mark.asyncio
async def test_personalize_single_chapter_scope(client):
    with (
        patch("app.routers.personalization.books_repo.get",          new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.personalization.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.personalization.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.personalization.jobs_repo.create_job",    new_callable=AsyncMock, return_value=fake_job()),
        patch("app.routers.personalization.task_personalize_content.delay", return_value=None) as delay,
    ):
        resp = await client.post(f"{API}/book-001/personalize", json={
            "segments": [{"role": "CMO"}], "chapterIds": ["ch-1-en"],
        })
    assert resp.status_code == 202
    assert [c["id"] for c in delay.call_args.args[2]] == ["ch-1-en"]   # a translation can be personalized


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"segments": []},                                                  # no segments
    {"segments": [{"industry": "  ", "companySize": "", "role": ""}]},  # empty segment
    {"segments": [{"companySize": "huge"}]},                           # invalid size
    {"segments": [{"role": f"R{i}"} for i in range(6)]},               # more than 5
])
async def test_personalize_validation_errors(client, payload):
    resp = await client.post(f"{API}/book-001/personalize", json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_personalize_requires_content(client):
    with (
        patch("app.routers.personalization.books_repo.get",          new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.personalization.books_repo.get_chapters", new_callable=AsyncMock,
              return_value=[fake_chapter({"content": ""})]),
    ):
        resp = await client.post(f"{API}/book-001/personalize", json={"segments": [FINTECH_CFO]})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_personalize_reuses_identical_running_job_and_rejects_different(client):
    running = {**fake_job("book_personalization"), "id": "job-running", "status": "processing",
               "metadata": {"bookId": "book-001", "chapterIds": ["ch-1"], "segmentKeys": [segment_key(FINTECH_CFO)]}}
    common = (
        patch("app.routers.personalization.books_repo.get",          new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.personalization.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.personalization.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=running),
    )
    with common[0], common[1], common[2], \
         patch("app.routers.personalization.task_personalize_content.delay", return_value=None) as delay:
        same = await client.post(f"{API}/book-001/personalize", json={"segments": [FINTECH_CFO]})
        other = await client.post(f"{API}/book-001/personalize", json={"segments": [{"role": "CMO"}]})
    assert same.status_code == 202 and same.json()["job_id"] == "job-running"
    assert other.status_code == 409
    delay.assert_not_called()


@pytest.mark.asyncio
async def test_personalize_book_not_found(client):
    with patch("app.routers.personalization.books_repo.get_or_404", new_callable=AsyncMock, side_effect=KeyError("x")):
        resp = await client.post(f"{API}/nope/personalize", json={"segments": [FINTECH_CFO]})
    assert resp.status_code == 404


# ── Celery task ───────────────────────────────────────────────────────────────

def _run_sync(coro):
    return asyncio.run(coro)


async def _run_task(app, chapters_arg, all_chapters, segments):
    from app.workers.tasks import content_tasks as ct
    with (
        patch.object(ct, "_run", side_effect=_run_sync),
        patch.object(ct.books_repo, "get_chapters",   new_callable=AsyncMock, return_value=all_chapters),
        patch.object(ct.books_repo, "create_chapter", new_callable=AsyncMock) as create,
        patch.object(ct.books_repo, "update_chapter", new_callable=AsyncMock) as update,
        patch.object(ct.jobs_repo, "update_progress", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "complete_job",    new_callable=AsyncMock) as complete,
        patch.object(ct.gemini_service, "personalize_content", new_callable=AsyncMock, return_value="<p>adaptado</p>") as pc,
        patch.object(ct.gemini_service, "personalize_title",   new_callable=AsyncMock, return_value="Título adaptado"),
    ):
        await asyncio.to_thread(ct.task_personalize_content.run, "job-1", fake_book(), chapters_arg, segments)
    return create, update, complete, pc


@pytest.mark.asyncio
async def test_task_creates_new_variants_and_replaces_existing(app):
    original = fake_chapter({"id": "ch-1", "orderIndex": 2})
    existing = fake_chapter({"id": "var-1", "sourceChapterId": "ch-1", "variantType": "segment",
                             "segmentKey": segment_key(FINTECH_CFO)})
    mineria = {"industry": "Minería", "companySize": None, "role": None}

    create, update, complete, _ = await _run_task(app, [original], [original, existing], [FINTECH_CFO, mineria])

    update.assert_awaited_once()
    assert update.call_args.args[1] == "var-1"                         # same segment → replaced
    created = create.call_args.args[1]
    assert created["title"] == "Título adaptado [Minería]"
    assert created["sourceChapterId"] == "ch-1" and created["variantType"] == "segment"
    assert created["segmentKey"] == segment_key(mineria) and created["orderIndex"] == 2002
    result = complete.call_args.args[1]
    assert result["variantsOk"] == 2 and result["variantsError"] == 0


@pytest.mark.asyncio
async def test_task_never_stacks_segments(app):
    original = fake_chapter({"id": "ch-1", "content": "<p>original</p>"})
    variant = fake_chapter({"id": "var-1", "sourceChapterId": "ch-1", "variantType": "segment",
                            "segmentKey": "x||", "content": "<p>variante</p>"})

    create, _, _, pc = await _run_task(app, [variant], [original, variant], [{"role": "CEO"}])

    assert pc.call_args.kwargs["content"] == "<p>original</p>"        # adapted from the source
    assert create.call_args.args[1]["sourceChapterId"] == "ch-1"


# ── Prompt + output validation (personalize_content) ──────────────────────────

_SENTENCES = [f"Esta es la oración número {i} del capítulo y explica un punto distinto del proceso." for i in range(12)]
SOURCE_HTML = (
    "<h2>Por qué automatizar</h2><p>" + " ".join(_SENTENCES[:6]) + "</p>"
    "<h2>Cómo empezar</h2><p>" + " ".join(_SENTENCES[6:]) + "</p>"
)


def _adapted() -> str:
    """A deep adaptation: every sentence is rewritten for the segment."""
    return SOURCE_HTML.replace("Esta es la oración", "Para el CFO, esta es la oración")


def _shallow() -> str:
    """What the model did before: swap a single sentence and keep everything else."""
    return SOURCE_HTML.replace("número 3 del capítulo", "número 3 del retail")


@pytest.mark.asyncio
async def test_personalize_content_sends_segment_and_strips_fences():
    from app.services import gemini_service as gs
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock,
                      return_value=f"```html\n{_adapted()}\n```") as llm:
        out = await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)
    assert out == _adapted() and "```" not in out
    llm.assert_awaited_once()
    prompt = llm.call_args.args[0][1]["content"]
    assert "Industry: Fintech" in prompt and "large enterprise" in prompt and "CFO" in prompt
    assert "NOT a rewrite from scratch" in prompt and SOURCE_HTML in prompt


@pytest.mark.asyncio
async def test_personalize_content_different_segments_get_different_prompts():
    from app.services import gemini_service as gs
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, return_value=_adapted()) as llm:
        await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)
        await gs.personalize_content(SOURCE_HTML, {"industry": "Retail", "companySize": "small", "role": "Gerente Comercial"})
    p1, p2 = (c.args[0][1]["content"] for c in llm.await_args_list)
    assert p1 != p2 and "Retail" in p2 and "small business" in p2 and "Gerente Comercial" in p2


@pytest.mark.asyncio
async def test_personalize_content_retries_once_when_output_is_truncated():
    from app.services import gemini_service as gs
    truncated = SOURCE_HTML[: len(SOURCE_HTML) // 3]            # model hit max_tokens
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, side_effect=[truncated, _adapted()]) as llm:
        out = await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)
    assert out == _adapted() and llm.await_count == 2


@pytest.mark.asyncio
async def test_personalize_content_raises_if_still_incomplete():
    from app.services import gemini_service as gs
    no_headings = SOURCE_HTML.replace("<h2>", "<p>").replace("</h2>", "</p>")   # structure lost
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, return_value=no_headings) as llm:
        with pytest.raises(ValueError, match="incompleta"):
            await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)
    assert llm.await_count == 3          # every attempt came back without the sections


@pytest.mark.asyncio
async def test_changed_ratio_measures_how_much_was_adapted():
    from app.services import gemini_service as gs
    assert gs._changed_ratio(SOURCE_HTML, SOURCE_HTML) == 0
    assert gs._changed_ratio(SOURCE_HTML, _adapted()) == 1
    assert 0 < gs._changed_ratio(SOURCE_HTML, _shallow()) < 0.15
    quarter = SOURCE_HTML.replace("número 1 del capítulo", "número 1 del retail") \
                         .replace("número 4 del capítulo", "número 4 del retail") \
                         .replace("número 8 del capítulo", "número 8 del retail")      # 3 of 12 = 25%
    assert gs._too_shallow(SOURCE_HTML, quarter)                                     # 25% is still not enough (min 30%)
    assert gs._too_shallow(SOURCE_HTML, _shallow()) and not gs._too_shallow(SOURCE_HTML, _adapted())
    assert not gs._too_shallow("<p>Texto corto.</p>", "<p>Texto corto.</p>")      # short texts are not judged


@pytest.mark.asyncio
async def test_personalize_content_retries_with_nudge_when_adaptation_is_shallow():
    from app.services import gemini_service as gs
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, side_effect=[_shallow(), _adapted()]) as llm:
        out = await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)
    assert out == _adapted() and llm.await_count == 2
    first, second = (c.args[0][1]["content"] for c in llm.await_args_list)
    assert "IMPORTANT" not in first
    assert "changed only" in second and "much more deeply" in second
    assert "Industry: Fintech" in second and "CFO" in second                       # the retry restates the segment


@pytest.mark.asyncio
async def test_personalize_content_returns_best_effort_if_it_never_gets_deeper():
    from app.services import gemini_service as gs
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, return_value=_shallow()) as llm:
        out = await gs.personalize_content(SOURCE_HTML, FINTECH_CFO)      # no exception: user still gets a variant
    assert out == _shallow() and llm.await_count == 3


@pytest.mark.asyncio
async def test_task_reports_incomplete_variant_instead_of_saving_it(app):
    from app.workers.tasks import content_tasks as ct
    original = fake_chapter({"id": "ch-1", "content": SOURCE_HTML})
    with (
        patch.object(ct, "_run", side_effect=_run_sync),
        patch.object(ct.books_repo, "get_chapters",   new_callable=AsyncMock, return_value=[original]),
        patch.object(ct.books_repo, "create_chapter", new_callable=AsyncMock) as create,
        patch.object(ct.books_repo, "update_chapter", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "update_progress", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "complete_job",    new_callable=AsyncMock) as complete,
        patch.object(ct.gemini_service, "personalize_content", new_callable=AsyncMock,
                     side_effect=ValueError("La variante salió incompleta")),
        patch.object(ct.gemini_service, "personalize_title", new_callable=AsyncMock, return_value="T"),
    ):
        await asyncio.to_thread(ct.task_personalize_content.run, "job-1", fake_book(), [original], [FINTECH_CFO])
    create.assert_not_awaited()                                     # nothing half-baked is stored
    result = complete.call_args.args[1]
    assert result["variantsOk"] == 0 and result["variantsError"] == 1
    assert "incompleta" in result["errors"][0]["error"]


# ── Protected facts (quotes, links, dates) ────────────────────────────────────

FACTS = (
    "<p>Como dice Max Kreimermann, Product Owner del proyecto: \u201cAntes tratábamos los leads como tickets de soporte.\u201d "
    "Escríbenos a ventas@noondalton.com o visita www.noondalton.com. Medición desde el 15/03/2026.</p>"
)
SOURCE_FACTS = SOURCE_HTML + FACTS


def _adapted_facts(facts: str = FACTS) -> str:
    return (SOURCE_HTML.replace("Esta es la oración", "Para el CFO, esta es la oración")) + facts


def test_missing_protected_detects_reworded_quote_link_and_date():
    from app.services import gemini_service as gs
    assert gs._missing_protected(SOURCE_FACTS, _adapted_facts()) == []
    altered = FACTS.replace("tickets de soporte", "tickets financieros")
    assert gs._missing_protected(SOURCE_FACTS, _adapted_facts(altered)) == ["Antes tratábamos los leads como tickets de soporte."]
    no_date = FACTS.replace("15/03/2026", "15/04/2026").replace("ventas@noondalton.com", "info@x.com")
    assert set(gs._missing_protected(SOURCE_FACTS, _adapted_facts(no_date))) == {"ventas@noondalton.com", "15/03/2026"}
    # a quote that is NOT attributed to a person (e.g. a sample message) may be adapted freely
    plain = SOURCE_HTML + "<p>Le escribes un mensaje que dice: \u201cVi que tu equipo pierde tiempo con X en NoonDalton.\u201d</p>"
    assert gs._missing_protected(plain, plain.replace("equipo", "tienda")) == []


@pytest.mark.asyncio
async def test_personalize_content_retries_when_a_quote_is_altered():
    from app.services import gemini_service as gs
    altered = _adapted_facts(FACTS.replace("tickets de soporte", "tickets financieros"))
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, side_effect=[altered, _adapted_facts()]) as llm:
        out = await gs.personalize_content(SOURCE_FACTS, FINTECH_CFO)
    assert out == _adapted_facts() and llm.await_count == 2
    assert "WORD FOR WORD" in llm.await_args_list[0].args[0][1]["content"]          # rule is in the prompt
    assert "Copy these word for word" in llm.await_args_list[1].args[0][1]["content"]  # and the retry names the quote


@pytest.mark.asyncio
async def test_personalize_content_never_returns_a_falsified_quote():
    from app.services import gemini_service as gs
    altered = _adapted_facts(FACTS.replace("tickets de soporte", "tickets financieros"))
    with patch.object(gs, "_chat_completion", new_callable=AsyncMock, return_value=altered) as llm:
        with pytest.raises(ValueError, match="alteró citas"):
            await gs.personalize_content(SOURCE_FACTS, FINTECH_CFO)
    assert llm.await_count == 3
