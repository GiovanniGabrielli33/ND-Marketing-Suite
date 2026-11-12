"""SEO evaluation (RF-MKT-06): deterministic score and checklist with suggestions.

Replaces the legacy endpoint that asked an LLM for a score (Sonar S930 was about
its signature); the evaluation must not call any model."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.services import seo

FILLER = "Los equipos comerciales priorizan prospectos y ahorran tiempo con datos. "
META = "Aprende a usar la IA en ventas B2B con esta guía práctica: prioriza prospectos, ahorra tiempo y cierra más negocios este año."


def _article(n_filler=80, keyword_uses=6, h1="Guía práctica de ventas B2B con inteligencia artificial"):
    body = "".join(f"<p>{FILLER * (n_filler // 8)}Las ventas B2B mejoran con método.</p>" for _ in range(keyword_uses - 2))
    return (f"<h1>{h1}</h1><p>Las ventas B2B cambian con la IA. Esta guía explica cómo empezar.</p>"
            f"<h2>Por qué usar IA en ventas B2B</h2>{body}<h2>Cómo medir</h2>"
            f"<p>Mide cada semana. Revisa <a href='https://noondalton.com'>la guía</a>.</p>")


def _check(report, id_):
    return next(c for c in report["checks"] if c["id"] == id_)


def _analyze(html=None, **kw):
    kw.setdefault("keyword", "ventas B2B")
    kw.setdefault("meta_description", META)
    return seo.analyze(_article() if html is None else html, **kw)


# ── Service ───────────────────────────────────────────────────────────────────
class TestScore:
    def test_good_article_scores_high_and_is_deterministic(self):
        a, b = _analyze(slug="guia-ventas-b2b-ia"), _analyze(slug="guia-ventas-b2b-ia")
        assert a == b
        assert a["score"] >= 80 and a["grade"] == "good", [(c["id"], c["status"]) for c in a["checks"]]
        assert _check(a, "keyword_in_title")["status"] == "pass"
        assert _check(a, "keyword_in_intro")["status"] == "pass"
        assert _check(a, "keyword_in_headings")["status"] == "pass"
        assert a["stats"]["headings"] == {"h1": 1, "h2": 2, "h3": 0}

    def test_bad_content_scores_low_with_suggestions(self):
        r = seo.analyze("<p>Texto corto sin nada.</p>", keyword="ventas B2B")
        assert r["score"] < 30 and r["grade"] == "poor"
        assert _check(r, "meta_description")["status"] == "fail"
        assert _check(r, "length")["status"] == "fail"
        assert r["suggestions"][0].startswith(("Densidad", "Palabra clave", "Meta", "Extensión", "Largo"))
        assert any("meta descripción" in s.lower() for s in r["suggestions"])

    def test_missing_keyword_fails_keyword_checks(self):
        r = _analyze(keyword="")
        for id_ in ("keyword_density", "keyword_in_title", "keyword_in_intro"):
            assert _check(r, id_)["status"] == "fail"
            assert "palabra clave" in _check(r, id_)["suggestion"].lower()

    def test_score_ignores_checks_that_do_not_apply(self):
        r = _analyze()
        assert _check(r, "image_alt")["status"] == "na" and _check(r, "slug")["status"] == "na"
        total = sum(c["weight"] for c in r["checks"] if c["status"] != "na")
        points = sum(c["weight"] * {"pass": 1, "warn": .5, "fail": 0}[c["status"]] for c in r["checks"] if c["status"] != "na")
        assert r["score"] == round(100 * points / total)


class TestCriteria:
    @pytest.mark.parametrize("uses, status", [(1, "fail"), (6, "pass"), (90, "fail")],
                             ids=["muy-poca", "justa", "relleno"])
    def test_keyword_density_bands(self, uses, status):
        filler = "<p>" + FILLER * 120 + "</p>"
        html = "<h1>Ventas B2B</h1>" + filler + "<p>" + "Las ventas B2B. " * uses + "</p>"
        assert _check(seo.analyze(html, keyword="ventas B2B"), "keyword_density")["status"] == status

    def test_keyword_match_ignores_case_and_accents(self):
        r = seo.analyze("<p>La PROSPECCION digital. La prospección asistida.</p>", keyword="Prospección")
        assert r["stats"]["keywordCount"] == 2

    def test_key_phrase_matches_naturally_written_variants(self):
        text = ("<h1>Lead scoring con IA</h1><p>El scoring de leads con IA ordena la cartera. "
                "Con IA, el lead scoring se vuelve predictivo. El scoring tradicional no basta.</p>")
        r = seo.analyze(text, keyword="lead scoring con ia", meta_description="Aplica lead scoring con IA hoy.")
        assert r["stats"]["keywordCount"] == 3                # h1 + 2 sentences; the 3rd lacks "lead" and "IA"
        assert _check(r, "keyword_in_title")["status"] == "pass"
        assert seo.keyword_terms("Lead scoring con IA") == ["lead", "scoring", "ia"]
        assert seo.keyword_terms("de la") == ["de", "la"]     # only stopwords: keep them
        assert seo.contains_keyword("prospectos calificados", seo.keyword_terms("prospecto calificado"))

    def test_density_message_names_the_words_and_suggests_a_shorter_keyword(self):
        r = seo.analyze("<p>" + FILLER * 30 + "Los leads B2B de las pymes.</p>", keyword="leads b2b en pymes")
        c = _check(r, "keyword_density")
        assert c["message"].startswith("1 oración o título menciona «leads», «b2b» y «pymes» juntas")
        assert "más corta" in c["suggestion"]
        short = _check(seo.analyze("<p>" + FILLER * 30 + "</p>", keyword="pymes"), "keyword_density")
        assert "«pymes» (" in short["message"] and "más corta" not in short["suggestion"]

    @pytest.mark.parametrize("ctype, words_, status", [
        ("article", 1000, "pass"), ("article", 700, "warn"), ("article", 200, "fail"),
        ("newsletter", 250, "pass"), ("whitepaper", 1200, "warn"),
    ])
    def test_length_depends_on_content_type(self, ctype, words_, status):
        html = "<p>" + "palabra " * words_ + "</p>"
        assert _check(seo.analyze(html, content_type=ctype), "length")["status"] == status

    @pytest.mark.parametrize("meta, status", [
        ("", "fail"), ("Corta.", "fail"), (META, "pass"), (META + " " + META, "fail"),
        ("Una meta descripción de largo correcto pero sin mencionar el tema principal del texto para nada, lo que resta.", "warn"),
    ], ids=["vacia", "corta", "buena", "larga", "sin-keyword"])
    def test_meta_description(self, meta, status):
        assert _check(_analyze(meta_description=meta), "meta_description")["status"] == status

    def test_headings_structure(self):
        assert _check(seo.analyze("<h1>A</h1><h1>B</h1><p>x</p>"), "headings")["status"] == "fail"
        assert _check(seo.analyze("<h1>A</h1><h3>B</h3><p>x</p>"), "headings")["status"] == "warn"
        long_ = "<p>" + "palabra " * 400 + "</p>"
        assert _check(seo.analyze(long_), "headings")["status"] == "warn"

    def test_images_links_and_slug(self):
        r = seo.analyze("<p>x</p><img src='a.png'><img src='b.png' alt='Gráfico'>", keyword="ventas", slug="Mi Slug!")
        assert _check(r, "image_alt")["status"] == "fail" and _check(r, "image_alt")["value"] == 1
        assert _check(r, "links")["status"] == "warn"
        assert _check(r, "slug")["status"] == "fail" and "mi-slug" in _check(r, "slug")["suggestion"]
        assert _check(seo.analyze("<p>x</p>", keyword="ventas b2b", slug="guia-ventas-b2b"), "slug")["status"] == "pass"
        assert _check(seo.analyze("<p>x</p>", content_type="chapter"), "links")["status"] == "na"

    def test_plain_text_and_markdown(self):
        r = seo.analyze("# Título\n\nPrimer párrafo con ventas.\n\n## Sección\n\nOtro párrafo.", keyword="ventas")
        assert r["stats"]["headings"] == {"h1": 1, "h2": 1, "h3": 0} and r["stats"]["paragraphs"] == 2

    def test_script_content_is_ignored(self):
        r = seo.analyze("<p>Hola mundo</p><script>var ventas = 1;</script>", keyword="ventas")
        assert r["stats"]["keywordCount"] == 0 and r["stats"]["words"] == 2


class TestReadability:
    @pytest.mark.parametrize("word, n", [("inteligencia", 5), ("país", 2), ("guía", 2), ("que", 1),
                                         ("aéreo", 4), ("prospección", 3), ("pingüino", 3)])
    def test_spanish_syllables(self, word, n):
        assert seo.syllables_es(word) == n

    def test_easy_text_beats_hard_text(self):
        easy = "<p>" + "El equipo vende más. Usa datos simples. Mide cada mes. " * 10 + "</p>"
        hard = "<p>" + ("La implementación metodológica de herramientas computacionales interdisciplinarias "
                        "posibilita consideraciones estratégicas extraordinariamente complejas. ") * 10 + "</p>"
        e, h = seo.analyze(easy), seo.analyze(hard)
        assert e["stats"]["readability"] > 70 > 35 > h["stats"]["readability"]
        assert _check(e, "readability")["status"] == "pass" and _check(h, "readability")["status"] == "fail"
        assert _check(h, "long_sentences")["status"] == "pass"   # short in words, hard in syllables

    def test_english_uses_flesch(self):
        r = seo.analyze("<p>" + "The team sells more. Use simple data. Measure every month. " * 10 + "</p>", language="en")
        assert r["language"] == "en" and "Flesch" in _check(r, "readability")["label"]
        assert r["stats"]["readability"] > 70

    def test_typical_b2b_paragraph_is_acceptable(self):
        text = ("<p>Sin embargo, implementar estas herramientas exige una estrategia clara. Primero, es fundamental "
                "definir el perfil de cliente ideal. Luego, conviene integrar las fuentes de datos disponibles y "
                "establecer métricas que permitan evaluar los resultados de forma objetiva. Los equipos comerciales "
                "dedican así su tiempo a conversaciones de valor.</p>")
        assert _check(seo.analyze(text), "readability")["status"] in ("pass", "warn")

    def test_short_text_has_no_readability(self):
        assert _check(seo.analyze("<p>Hola.</p>"), "readability")["status"] == "na"


def test_slugify():
    assert seo.slugify("  Guía de Ventas B2B: ¡con IA! ") == "guia-de-ventas-b2b-con-ia"
    assert len(seo.slugify("palabra " * 30)) <= 75 and not seo.slugify("palabra " * 30).endswith("-")


# ── Endpoint ──────────────────────────────────────────────────────────────────
async def test_seo_endpoint_is_deterministic_and_never_calls_the_llm(client):
    from app.services import gemini_service as g
    body = {"content": _article(), "title": "Guía práctica de ventas B2B con inteligencia artificial",
            "focusKeyword": "ventas B2B", "metaDescription": META, "contentType": "blog"}
    with patch.object(g, "_chat_completion", AsyncMock()) as chat:
        r1 = await client.post("/api/v1/analysis/seo", json=body)
        r2 = await client.post("/api/v1/analysis/seo", json=body)
    assert r1.status_code == 200, r1.text
    assert r1.json() == r2.json() and r1.json()["contentType"] == "blog"
    assert {c["id"] for c in r1.json()["checks"]} >= {"keyword_density", "length", "meta_description"}
    chat.assert_not_awaited()


@pytest.mark.parametrize("body", [{}, {"content": "x", "contentType": "tiktok"}, {"content": "x", "focusKeyword": "k" * 101}],
                         ids=["sin-contenido", "tipo-invalido", "keyword-larga"])
async def test_seo_endpoint_validation(client, body):
    assert (await client.post("/api/v1/analysis/seo", json=body)).status_code == 422
