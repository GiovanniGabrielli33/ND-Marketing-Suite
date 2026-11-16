"""Multi-agent orchestration (RF-MKT-03): research → writing → SEO review → design,
with a visible hand-off between stages."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB
from tests.test_library import FakeRepo

API = "/api/v1/orchestration"
WORDS = "La calificación de leads con inteligencia artificial ordena la cartera comercial. "
ARTICLE = ("<h1>Calificación de leads con IA para pymes</h1>"
           "<p>La calificación de leads con IA ayuda a las pymes a priorizar. " + WORDS * 12 + "</p>"
           "<h2>Por qué calificar leads con IA</h2><p>" + WORDS * 15 + "</p>"
           "<h2>Qué datos necesitas</h2><p>" + WORDS * 15 + "</p>"
           "<h2>Cómo empezar</h2><p>" + WORDS * 15 + "</p>"
           "<h2>Qué medir</h2><p>" + WORDS * 15 + "</p>")
BRIEF = {"topic": "Calificar leads con IA", "audience": "Gerentes comerciales de pymes",
         "focusKeyword": "calificar leads", "keywords": ["lead scoring"], "instructions": "", "urls": [],
         "language": "Español", "tone": "professional"}
SOURCES = [{"id": "S1", "kind": "brief", "title": "Brief del usuario", "text": "TOPIC: Calificar leads con IA"},
           {"id": "S2", "kind": "url", "title": "Estudio", "url": "https://ejemplo.com/estudio",
            "text": "El 63% de los equipos que califican leads con datos cierran más rápido."}]
DOSSIER_JSON = {
    "focusKeyword": "lead scoring", "secondaryKeywords": ["priorizar prospectos", "priorizar prospectos"],
    "audience": "Gerentes comerciales", "angle": "La IA permite a una pyme concentrar el tiempo en los leads listos.",
    "audiencePains": ["Poco tiempo comercial"], "keyPoints": ["Qué es", "Cómo empezar", "Qué medir"],
    "outline": ["Qué es calificar leads", "Datos necesarios", "Cómo empezar", "Qué medir"],
    "facts": [{"fact": "El 63% de los equipos que califican leads con datos cierran más rápido", "source": "S2"},
              {"fact": "El 90% de las pymes usa IA", "source": "S2"},            # figure not in S2 → dropped
              {"fact": "Las pymes tienen poco tiempo", "source": "S9"}],         # unknown source → dropped
}


@pytest.fixture
def orch(app):
    from app.services import orchestrator
    return orchestrator


def _llm_by_role(rewrites, meta):
    """SEO tests: answer rewrite prompts from `rewrites` in order, metadata prompts with `meta`."""
    queue = list(rewrites)

    async def answer(messages, *a, **k):
        text = messages[-1]["content"]
        if "SEO editor" in text:
            return queue.pop(0) if queue else rewrites[-1]
        return meta if isinstance(meta, str) else json.dumps(meta)
    return patch("app.services.gemini_service._chat_completion", AsyncMock(side_effect=answer))


def _llm(*answers):
    return patch("app.services.gemini_service._chat_completion",
                 AsyncMock(side_effect=[a if isinstance(a, str) else json.dumps(a) for a in answers]))


# ── 1. Research ───────────────────────────────────────────────────────────────
async def test_research_keeps_only_facts_backed_by_their_source(orch):
    with _llm("no es json", DOSSIER_JSON) as chat:
        d = await orch.research(BRIEF, SOURCES, "Español")
    assert chat.await_count == 2                                      # invalid JSON → one retry
    assert "[S2] Estudio — https://ejemplo.com/estudio" in chat.await_args_list[0].args[0][0]["content"]
    assert d["facts"] == [{"fact": DOSSIER_JSON["facts"][0]["fact"], "source": "S2"}]
    assert d["droppedFacts"] == 2
    assert d["focusKeyword"] == "calificar leads"                     # the user's keyword wins
    assert d["secondaryKeywords"] == ["priorizar prospectos"]
    assert [s["id"] for s in d["sources"]] == ["S1", "S2"] and "text" not in d["sources"][1]
    summary = orch.research_summary(d, [{"url": "https://x.cl", "error": "la dirección no es pública"}])
    assert "1 dato con fuente" in summary and "descartaron 2 datos" in summary and "https://x.cl" in summary


async def test_research_fails_when_the_dossier_is_too_thin(orch):
    with _llm({**DOSSIER_JSON, "outline": ["Uno"]}):
        with pytest.raises(orch.AgentError, match="dossier"):
            await orch.research(BRIEF, SOURCES, "Español")


def test_sources_are_numbered_and_failed_pages_skipped(orch):
    s = orch.build_sources(BRIEF, {"title": "Libro", "text": "capítulos"},
                           [{"url": "https://a.cl", "error": "x"}, {"url": "https://b.cl", "title": "B", "text": "t"}])
    assert [(x["id"], x["kind"]) for x in s] == [("S1", "brief"), ("S2", "book"), ("S3", "url")]
    assert "TOPIC: Calificar leads con IA" in s[0]["text"]


# ── 2. Writing ────────────────────────────────────────────────────────────────
async def test_writer_works_from_the_dossier(orch):
    with _llm("no es json", DOSSIER_JSON):
        d = await orch.research(BRIEF, SOURCES, "Español")
    with _llm(ARTICLE) as chat, \
         patch("app.services.channel_adapter.without_invented_figures", AsyncMock(side_effect=lambda h, *a: h)):
        out = await orch.write(BRIEF, d, "Español", "professional")
    prompt = chat.await_args_list[0].args[0][-1]["content"]
    assert "RESEARCH DOSSIER" in prompt and "63%" in prompt and "90%" not in prompt
    assert "Qué medir" in prompt and "FOCUS KEYWORD: calificar leads" in prompt
    assert 'focus keyword is "calificar leads"' in prompt and "8 to 12 different sentences" in prompt
    assert orch.keyword_rule("") == ""
    assert out["title"] == "Calificación de leads con IA para pymes" and out["words"] > 200
    assert "Borrador «Calificación" in orch.writing_summary(out)


# ── 3. SEO review ─────────────────────────────────────────────────────────────
META = {"keywords": [], "metaTitle": "Calificar leads con IA: guía para pymes",
        "metaDescription": "Aprende a calificar leads con IA en tu pyme: prioriza prospectos, ahorra tiempo comercial "
                           "y concentra al equipo en las oportunidades listas.", "slug": "calificar-leads-ia"}


async def test_seo_agent_rewrites_against_failed_checks_and_keeps_the_better_version(orch):
    short = ARTICLE.replace(WORDS * 15, WORDS * 3)               # too short → length fails
    longer = (ARTICLE.replace(WORDS * 15, (WORDS * 7 + "Calificar leads con datos ahorra tiempo comercial. ") * 2)
              .replace("La calificación de leads con IA ayuda", "Calificar leads con IA ayuda")
              .replace("<h2>Cómo empezar</h2>", "<h2>Cómo calificar leads paso a paso</h2>"))
    with _llm_by_role([longer], META) as chat:
        out = await orch.seo_review(short, "Calificación de leads con IA", "calificar leads", "Español", "fuente")
    fix_prompt = chat.await_args_list[0].args[0][0]["content"]
    assert "Extensión" in fix_prompt and "COMPLETE article" in fix_prompt and "at least as" in fix_prompt
    assert out["rewritten"] and out["rounds"] >= 1 and out["html"] == longer
    assert out["scoreAfter"] > out["scoreBefore"]
    assert out["seo"]["metaDescription"].startswith("Aprende") and out["seo"]["slug"] == "calificar-leads-ia"
    assert "→" in orch.seo_summary(out)


async def test_seo_agent_discards_cut_rewrites_and_added_figures(orch):
    short = ARTICLE.replace(WORDS * 15, WORDS * 3)
    cut = short[: len(short) // 2]
    with_figure = ARTICLE.replace("ayuda a las pymes", "ayuda al 87% de las pymes")
    with _llm_by_role([cut, with_figure], META):
        out = await orch.seo_review(short, "Título", "calificar leads", "Español", "fuente sin cifras")
    assert out["html"] == short and not out["rewritten"] and out["rounds"] == 2
    assert sorted(out["discarded"]) == ["acortaba o cortaba el texto", "agregaba cifras sin fuente"]
    assert "se mantuvo el texto del redactor" in orch.seo_summary(out)


async def test_seo_agent_does_not_rewrite_when_the_score_is_already_good(orch):
    with patch.object(orch, "SEO_TARGET", 0), _llm_by_role(["<p>no</p>"], META) as chat:
        out = await orch.seo_review(ARTICLE, "Calificar leads con IA", "calificar leads", "Español", "")
    assert chat.await_count == 1 and not out["rewritten"] and out["rounds"] == 0
    assert "no necesitó corrección" in orch.seo_summary(out)


async def test_seo_meta_failure_is_reported_not_fatal(orch):
    with patch.object(orch, "SEO_TARGET", 0), _llm_by_role(["x"], "no es json"):
        out = await orch.seo_review(ARTICLE, "Calificar leads", "calificar leads", "Español", "")
    assert out["metaError"] and "Sin metadatos" in orch.seo_summary(out)


# ── 4. Design ─────────────────────────────────────────────────────────────────
DESIGN_JSON = {
    "infographic": {"title": "Calificar leads con IA", "subtitle": "Guía rápida",
                    "sections": [{"heading": "Dato", "stat": "63%", "description": "Cierran más rápido"},
                                 {"heading": "Inventado", "stat": "4x", "description": "x"},
                                 {"heading": "Inventado 2", "stat": "45%", "description": "y"},
                                 {"heading": "", "stat": "", "description": "sin título"}],
                    "keyPoints": ["Priorizar", "Medir"], "callToAction": "Agenda una demo"},
    "featuredImage": {"concept": "Equipo comercial frente a un tablero", "alt": "Equipo revisando leads"},
    "imageSuggestions": [{"afterHeading": "Cómo empezar", "description": "Diagrama", "alt": "Pasos"},
                         {"afterHeading": "No existe", "description": "x", "alt": "x"}],
}


async def test_design_agent_builds_infographic_without_unsupported_figures(orch):
    with _llm(DESIGN_JSON) as chat:
        out = await orch.design("Título", ARTICLE, "Español", "El 63% de los equipos")
    assert "Cómo empezar" in chat.await_args.args[0][0]["content"]
    stats = [s["stat"] for s in out["infographic"]["sections"]]
    assert stats == ["63%", "4x", ""]                    # 45% is not in the sources → removed
    assert [i["afterHeading"] for i in out["imageSuggestions"]] == ["Cómo empezar"]
    assert json.loads(orch.infographic_json(out))["callToAction"] == "Agenda una demo"
    assert orch.design_summary(out).endswith("más 1 imagen sugerida dentro del texto.")


async def test_design_agent_fails_without_sections(orch):
    with _llm({"infographic": {"sections": []}}, {"infographic": {"sections": []}}):
        with pytest.raises(orch.AgentError):
            await orch.design("T", ARTICLE, "Español", "")


# ── Pipeline (Celery task body) ───────────────────────────────────────────────
@pytest.fixture
def pipe(app):
    from app.workers.tasks import orchestration_tasks as t
    runs, assets = FakeRepo("run"), FakeRepo("asset")
    jobs = type("Jobs", (), {})()
    jobs.update_progress, jobs.complete_job, jobs.fail_job = AsyncMock(), AsyncMock(), AsyncMock()
    stages = [{"key": k, "label": lbl, "agent": a, "status": "pending"} for k, lbl, a in t.orch.STAGES]
    runs.seed(id="r1", status="queued", brief=dict(BRIEF), stages=stages, pauseAfterResearch=False,
              assetId=None, infographicAssetId=None, bookSource=None)
    dossier = {**DOSSIER_JSON, "facts": [], "droppedFacts": 0, "sources": [{"id": "S1", "kind": "brief", "title": "B"}]}
    mocks = {
        "fetch": AsyncMock(return_value=[]),
        "research": AsyncMock(return_value=dossier),
        "write": AsyncMock(return_value={"title": "Artículo", "html": ARTICLE, "words": 400, "unsupportedFigures": []}),
        "seo": AsyncMock(return_value={"html": ARTICLE + "<p>mejor</p>", "rounds": 1, "rewritten": True,
                                       "scoreBefore": 55, "scoreText": 70, "scoreAfter": 82, "discarded": [], "grade": "good", "pending": [],
                                       "seo": {"focusKeyword": "lead scoring", "metaTitle": "T", "metaDescription": "D",
                                               "slug": "s", "lastScore": 82}, "metaError": None}),
        "design": AsyncMock(return_value={"infographic": {"title": "I", "sections": [{"heading": "a"}, {"heading": "b"}]},
                                          "featuredImage": {"concept": "c", "alt": "a"}, "imageSuggestions": []}),
    }
    with (
        patch.object(t, "agent_runs_repo", runs), patch.object(t, "assets_repo", assets), patch.object(t, "jobs_repo", jobs),
        patch.object(t.web_fetch, "fetch_all", mocks["fetch"]),
        patch.object(t.orch, "research", mocks["research"]), patch.object(t.orch, "write", mocks["write"]),
        patch.object(t.orch, "seo_review", mocks["seo"]), patch.object(t.orch, "design", mocks["design"]),
    ):
        yield t, runs, assets, jobs, mocks


async def test_pipeline_runs_the_four_agents_and_records_each_hand_off(pipe):
    t, runs, assets, jobs, mocks = pipe
    assert await t.run_pipeline("job-1", "r1") == "done"
    run = runs.docs["r1"]
    assert run["status"] == "done"
    assert [s["status"] for s in run["stages"]] == ["done"] * 4
    assert all(s["summary"] and s["startedAt"] and s["finishedAt"] for s in run["stages"])
    article, info = assets.docs[run["assetId"]], assets.docs[run["infographicAssetId"]]
    assert article["type"] == "article" and article["source"] == "orchestration" and article["userId"] == FAKE_USER_SUB
    assert article["content"].endswith("<p>mejor</p>")                       # the SEO agent's version
    assert article["seo"]["metaDescription"] == "D" and article["designBrief"]["featuredImage"]["alt"] == "a"
    assert "review" not in article                                             # still pending human review
    assert info["type"] == "infographic" and json.loads(info["content"])["title"] == "I"
    # each agent received the previous one's deliverable
    assert mocks["write"].await_args.args[1]["angle"] == DOSSIER_JSON["angle"]
    assert mocks["seo"].await_args.args[0] == ARTICLE and mocks["seo"].await_args.args[2] == "lead scoring"
    assert mocks["design"].await_args.args[1].endswith("<p>mejor</p>")
    jobs.complete_job.assert_awaited_once()
    assert [c.args[1] for c in jobs.update_progress.await_args_list] == [25, 50, 75, 95]


async def test_pipeline_pauses_after_research_and_continues_from_writing(pipe):
    t, runs, assets, jobs, mocks = pipe
    runs.docs["r1"]["pauseAfterResearch"] = True
    assert await t.run_pipeline("job-1", "r1") == "waiting_review"
    assert [s["status"] for s in runs.docs["r1"]["stages"]] == ["done", "pending", "pending", "pending"]
    mocks["write"].assert_not_awaited()
    assert await t.run_pipeline("job-2", "r1", "writing") == "done"
    assert mocks["research"].await_count == 1                                  # the dossier is reused


async def test_failed_stage_keeps_earlier_work_and_retry_resumes_there(pipe):
    t, runs, assets, jobs, mocks = pipe
    mocks["seo"].side_effect = [t.orch.AgentError("sin respuesta"), mocks["seo"].return_value]
    assert await t.run_pipeline("job-1", "r1") == "failed"
    run = runs.docs["r1"]
    assert [s["status"] for s in run["stages"]] == ["done", "done", "failed", "pending"]
    assert run["error"] == "Revisor SEO: sin respuesta" and run["stages"][2]["error"] == "sin respuesta"
    jobs.fail_job.assert_awaited_once()
    asset_id = run["assetId"]
    assert await t.run_pipeline("job-2", "r1", "seo") == "done"
    assert runs.docs["r1"]["assetId"] == asset_id and mocks["write"].await_count == 1
    assert len([a for a in assets.docs.values() if a["type"] == "article"]) == 1


async def test_unexpected_errors_are_not_leaked(pipe):
    t, runs, assets, jobs, mocks = pipe
    mocks["research"].side_effect = KeyError("secret internal detail")
    assert await t.run_pipeline("job-1", "r1") == "failed"
    assert runs.docs["r1"]["stages"][0]["error"] == "Error inesperado del agente."


# ── API ───────────────────────────────────────────────────────────────────────
@pytest.fixture
def api(app):
    runs = FakeRepo("run")
    with (
        patch("app.routers.orchestration.agent_runs_repo", runs),
        patch("app.routers.orchestration.jobs_repo.create_job", new_callable=AsyncMock, return_value={"id": "job-9"}),
        patch("app.routers.orchestration.task_run_orchestration") as task,
        patch("app.routers.orchestration.books_repo.get", new_callable=AsyncMock,
              side_effect=lambda b: {"id": b, "userId": FAKE_USER_SUB if b == "b1" else "otro", "title": "Libro"}),
        patch("app.routers.orchestration.books_repo.get_chapters", new_callable=AsyncMock,
              return_value=[{"id": "c1", "title": "Cap", "content": "<p>Texto del capítulo</p>", "orderIndex": 0}]),
    ):
        yield runs, task


async def test_create_run_queues_the_pipeline(client, api):
    runs, task = api
    r = await client.post(f"{API}/runs", json={"topic": "Calificar leads con IA", "bookId": "b1", "language": "es",
                                               "urls": ["https://ejemplo.com/a"], "keywords": [" a ", ""]})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued" and [s["key"] for s in body["stages"]] == ["research", "writing", "seo", "design"]
    assert body["brief"]["language"] == "Español" and body["brief"]["keywords"] == ["a"]
    stored = runs.docs[body["id"]]
    assert stored["bookSource"]["title"] == "Libro" and "Texto del capítulo" in stored["bookSource"]["text"]
    task.delay.assert_called_once_with("job-9", body["id"], "research")


@pytest.mark.parametrize("payload, code", [
    ({"topic": "x"}, 422),
    ({"topic": "Tema válido", "urls": ["https://a.cl", "https://b.cl", "https://c.cl", "https://d.cl"]}, 422),
    ({"topic": "Tema válido", "urls": ["ftp://a.cl"]}, 422),
    ({"topic": "Tema válido", "bookId": "ajeno"}, 404),
], ids=["tema-corto", "mas-de-3-urls", "url-no-http", "libro-ajeno"])
async def test_create_run_validation(client, api, payload, code):
    assert (await client.post(f"{API}/runs", json=payload)).status_code == code


def _seed(runs, status="waiting_review", **extra):
    from app.services.orchestrator import STAGES
    stages = [{"key": k, "label": lbl, "agent": a, "status": "pending"} for k, lbl, a in STAGES]
    stages[0].update(status="done", summary="Dossier con 3 puntos clave",
                     output={"angle": "Ángulo inicial del artículo", "keyPoints": ["a", "b"], "facts": [],
                             "sources": [{"id": "S1", "kind": "brief", "title": "Brief"}]})
    if status == "failed":
        stages[1].update(status="failed", error="x")
    return runs.seed(id="r1", status=status, brief=BRIEF, stages=stages, pauseAfterResearch=True, **extra)


async def test_edit_dossier_continue_and_rules(client, api):
    runs, task = api
    _seed(runs)
    r = await client.put(f"{API}/runs/r1/dossier", json={"angle": "  Nuevo   ángulo más concreto ",
                                                          "facts": [{"fact": "Dato del brief", "source": "S1"}]})
    assert r.status_code == 200, r.text
    research = r.json()["stages"][0]
    assert research["output"]["angle"] == "Nuevo ángulo más concreto" and research["output"]["keyPoints"] == ["a", "b"]
    assert research["summary"].endswith("(editado por el usuario)")
    bad = await client.put(f"{API}/runs/r1/dossier", json={"facts": [{"fact": "Dato", "source": "S7"}]})
    assert bad.status_code == 422
    r = await client.post(f"{API}/runs/r1/continue")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    task.delay.assert_called_with("job-9", "r1", "writing")
    assert (await client.put(f"{API}/runs/r1/dossier", json={"angle": "Otro ángulo distinto"})).status_code == 409
    assert (await client.post(f"{API}/runs/r1/continue")).status_code == 409


async def test_retry_starts_from_the_failed_stage(client, api):
    runs, task = api
    _seed(runs, status="failed")
    assert (await client.post(f"{API}/runs/r1/retry")).status_code == 202
    task.delay.assert_called_with("job-9", "r1", "writing")
    assert (await client.post(f"{API}/runs/r1/retry")).status_code == 409        # now queued


async def test_list_get_delete_and_ownership(client, api):
    from datetime import datetime, timezone
    runs, _ = api
    _seed(runs, status="done", createdAt=datetime(2026, 11, 1, tzinfo=timezone.utc))
    runs.seed(id="r2", status="running", brief=BRIEF, stages=[], createdAt=datetime(2026, 11, 2, tzinfo=timezone.utc))
    runs.seed(id="otro", userId="someone", status="done", brief=BRIEF, stages=[])
    body = (await client.get(f"{API}/runs")).json()
    assert [r["id"] for r in body["items"]] == ["r2", "r1"]
    assert (await client.get(f"{API}/runs/otro")).status_code == 403
    assert (await client.get(f"{API}/runs/nope")).status_code == 404
    assert (await client.delete(f"{API}/runs/r2")).status_code == 409             # running
    assert (await client.delete(f"{API}/runs/r1")).status_code == 204 and "r1" not in runs.docs
