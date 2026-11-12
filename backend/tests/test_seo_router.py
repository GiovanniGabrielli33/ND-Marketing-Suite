"""SEO of stored pieces (RF-MKT-06): metadata, evaluation and AI suggestions."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB
from tests.test_library import FakeRepo

API = "/api/v1/seo"
BODY = ("<h1>Guía de ventas B2B con IA</h1><p>Las ventas B2B cambian con la inteligencia artificial. "
        + "Los equipos comerciales priorizan prospectos y ahorran tiempo con datos. " * 30 + "</p>")
GOOD = {"keywords": [{"keyword": "ventas B2B", "reason": "Tema central"}, {"keyword": "Ventas b2b", "reason": "dup"},
                     {"keyword": "prospección con IA", "reason": "Búsqueda frecuente"}, "lead scoring"],
        "metaTitle": "Ventas B2B con IA: guía práctica para equipos comerciales",
        "metaDescription": "Aprende a aplicar la IA en ventas B2B: prioriza prospectos, ahorra tiempo y cierra más "
                           "negocios con esta guía práctica.",
        "slug": "Ventas B2B con IA!"}


@pytest.fixture
def repos():
    r = {"assets": FakeRepo("asset"), "pubs": FakeRepo("pub")}
    r["assets"].seed(id="a1", type="article", title="Guía de ventas B2B con IA", content=BODY, status="ready", language="Español")
    r["assets"].seed(id="posts", type="social_post", title="Posts", content="[]", status="ready")
    r["assets"].seed(id="other", userId="someone-else", type="article", title="Ajeno", content=BODY)
    r["pubs"].seed(id="blog1", channel="blog", title="Post de blog", content=BODY, language="English")
    r["pubs"].seed(id="li1", channel="linkedin", title="Post", content="Hola")
    chapters = [{"id": "c1", "title": "Intro", "content": BODY, "language": "es"}]

    async def update_chapter(book_id, chapter_id, data):
        chapters[0].update(data)
        return dict(chapters[0])

    with (
        patch("app.routers.seo.assets_repo", r["assets"]),
        patch("app.routers.seo.publications_repo", r["pubs"]),
        patch("app.routers.seo.books_repo.get", new_callable=AsyncMock,
              return_value={"id": "b1", "userId": FAKE_USER_SUB, "title": "Libro"}),
        patch("app.routers.seo.books_repo.get_chapters", new_callable=AsyncMock, side_effect=lambda b: [dict(c) for c in chapters]),
        patch("app.routers.seo.books_repo.update_chapter", new_callable=AsyncMock, side_effect=update_chapter),
        patch("app.routers.seo.load_brand", new_callable=AsyncMock, return_value=None),
    ):
        r["chapters"] = chapters
        yield r


def _llm(*answers):
    return patch("app.services.seo_ai.gemini_service._chat_completion",
                 AsyncMock(side_effect=[a if isinstance(a, str) else json.dumps(a) for a in answers]))


async def test_get_evaluates_current_content(client, repos):
    r = await client.get(f"{API}/asset/a1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["contentType"] == "article" and body["seo"] == {
        "focusKeyword": "", "metaTitle": "", "metaDescription": "", "slug": "", "lastScore": None, "updatedAt": None}
    assert {c["id"]: c["status"] for c in body["report"]["checks"]}["meta_description"] == "fail"


async def test_save_improves_score_and_is_stored(client, repos):
    before = (await client.get(f"{API}/asset/a1")).json()["report"]["score"]
    r = await client.put(f"{API}/asset/a1", json={"focusKeyword": "  ventas   B2B ", "metaDescription": GOOD["metaDescription"],
                                                  "slug": "Guía Ventas B2B"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["seo"]["focusKeyword"] == "ventas B2B" and body["seo"]["slug"] == "guia-ventas-b2b"
    assert body["report"]["score"] > before and body["seo"]["lastScore"] == body["report"]["score"]
    stored = repos["assets"].docs["a1"]["seo"]
    assert stored["metaDescription"] == GOOD["metaDescription"] and stored["updatedAt"]
    # partial update keeps the rest; "" clears
    r = await client.put(f"{API}/asset/a1", json={"slug": ""})
    assert r.json()["seo"]["slug"] == "" and r.json()["seo"]["focusKeyword"] == "ventas B2B"


async def test_meta_title_is_used_as_the_seo_title(client, repos):
    await client.put(f"{API}/asset/a1", json={"focusKeyword": "prospección", "metaTitle": "Prospección con IA para B2B"})
    checks = {c["id"]: c for c in (await client.get(f"{API}/asset/a1")).json()["report"]["checks"]}
    assert checks["keyword_in_title"]["status"] == "pass"


async def test_chapter_and_blog_publication(client, repos):
    assert (await client.get(f"{API}/chapter/c1")).status_code == 422          # bookId missing
    r = await client.put(f"{API}/chapter/c1", json={"focusKeyword": "ventas B2B", "bookId": "b1"})
    assert r.status_code == 200 and r.json()["contentType"] == "chapter"
    assert repos["chapters"][0]["seo"]["focusKeyword"] == "ventas B2B"
    blog = (await client.get(f"{API}/publication/blog1")).json()
    assert blog["contentType"] == "blog" and blog["report"]["language"] == "en"


@pytest.mark.parametrize("path, code", [
    ("asset/posts", 422), ("publication/li1", 422), ("asset/other", 403), ("asset/nope", 404), ("book/a1", 422),
], ids=["posts", "linkedin", "ajeno", "no-existe", "kind-invalido"])
async def test_not_applicable_or_not_allowed(client, repos, path, code):
    assert (await client.get(f"{API}/{path}")).status_code == code


async def test_saving_seo_does_not_reopen_an_approval(client, repos):
    from app.services import review
    doc = repos["assets"].docs["a1"]
    doc["review"] = review.decide("asset", doc, review.ReviewDecision.approve, None, FAKE_USER_SUB, "Test")
    await client.put(f"{API}/asset/a1", json={"metaDescription": "Nueva"})
    assert review.is_approved("asset", repos["assets"].docs["a1"])


# ── AI suggestions ────────────────────────────────────────────────────────────
async def test_suggest_cleans_the_model_output(client, repos):
    with _llm("```json\n" + json.dumps(GOOD) + "\n```") as chat:
        r = await client.post(f"{API}/asset/a1/suggest", json={})
    assert r.status_code == 200, r.text
    s = r.json()
    assert [k["keyword"] for k in s["keywords"]] == ["ventas B2B", "prospección con IA", "lead scoring"]
    assert s["slug"] == "ventas-b2b-con-ia" and s["warnings"] == []
    assert chat.await_count == 1
    assert "Español" in chat.await_args.args[0][0]["content"]
    assert "seo" not in repos["assets"].docs["a1"]                  # suggestions are not saved


async def test_suggest_keeps_the_chosen_keyword_and_retries_when_missing(client, repos):
    await client.put(f"{API}/asset/a1", json={"focusKeyword": "prospección"})
    bad = {**GOOD, "keywords": []}
    fixed = {**GOOD, "metaTitle": "Prospección con IA: guía de ventas B2B para tu equipo",
             "metaDescription": "Mejora la prospección con IA en ventas B2B: prioriza cuentas, ahorra tiempo y cierra más "
                                "negocios con esta guía práctica."}
    with _llm(bad, fixed) as chat:
        s = (await client.post(f"{API}/asset/a1/suggest", json={})).json()
    assert chat.await_count == 2
    assert 'must contain "prospección"' in chat.await_args.args[0][0]["content"]
    assert s["keywords"][0]["keyword"] == "prospección" and s["warnings"] == []
    assert s["metaTitle"].startswith("Prospección")


async def test_suggest_warns_when_the_model_does_not_comply(client, repos):
    with _llm(GOOD, GOOD):
        s = (await client.post(f"{API}/asset/a1/suggest", json={"focusKeyword": "embudo de ventas"})).json()
    assert any("embudo de ventas" in w for w in s["warnings"])


async def test_suggest_clips_long_texts_at_a_word_boundary(client, repos):
    long_ = {**GOOD, "metaTitle": "Ventas B2B " + "con inteligencia artificial " * 5,
             "metaDescription": GOOD["metaDescription"] + " Incluye ejemplos, plantillas y casos reales de empresas."}
    with _llm(long_):
        s = (await client.post(f"{API}/asset/a1/suggest", json={})).json()
    assert len(s["metaTitle"]) <= 60 and len(s["metaDescription"]) <= 155
    assert not s["metaDescription"].endswith((" ", ","))
    assert s["metaDescription"] in long_["metaDescription"]


async def test_suggest_invalid_output_twice_is_502(client, repos):
    with _llm("no es json", '{"keywords": []}'):
        r = await client.post(f"{API}/asset/a1/suggest", json={})
    assert r.status_code == 502


async def test_suggest_needs_enough_content(client, repos):
    repos["assets"].docs["a1"]["content"] = "<p>Muy corto.</p>"
    with _llm(GOOD) as chat:
        r = await client.post(f"{API}/asset/a1/suggest", json={})
    assert r.status_code == 422 and chat.await_count == 0


def test_clip_and_language_helpers(app):
    from app.services import seo, seo_ai
    assert seo.clip("uno dos tres cuatro", 9) == "uno dos"
    assert seo.clip("palabrasinespacios", 5) == "palab"
    assert [seo.analysis_language(v) for v in ("es", "Español", "Spanish", "English", "pt", None)] == \
        ["es", "es", "es", "en", "en", "es"]
    assert seo_ai.MAX_KEYWORDS == 5
