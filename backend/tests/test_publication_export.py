"""Export of publications for manual publishing (RF-MKT-08)."""
from __future__ import annotations

import email
import time
from email import policy

import pytest

from tests.test_publications import API, _create, repo  # noqa: F401  (fixture)

POST = "Primera línea gancho.\nSegunda línea.\n\nInsight <clave> & dato.\n\n#VentasB2B #IA"
BLOG_HTML = ("<h1>Guía B2B</h1><p>Intro con <strong>negrita</strong> y <em>énfasis</em>.</p>"
             "<h2>Pasos</h2><ol><li>Uno</li><li>Dos</li></ol><ul><li>A <a href=\"https://nd.cl\">link</a></li></ul>"
             "<blockquote><p>Cita</p></blockquote>")
EMAIL_HTML = "<h1>Novedades</h1><p>Hola equipo,</p><p><strong>Agenda una demo</strong></p>"


@pytest.fixture
def ex(app):
    from app.services import publication_export
    return publication_export


# ── Converters ────────────────────────────────────────────────────────────────
def test_markdown_conversion(ex):
    md = ex.html_to_markdown(BLOG_HTML)
    assert md.startswith("# Guía B2B\n\nIntro con **negrita** y *énfasis*.")
    assert "## Pasos" in md and "1. Uno\n2. Dos" in md
    assert "- A [link](https://nd.cl)" in md and "> Cita" in md


def test_text_conversion_has_no_markup(ex):
    txt = ex.html_to_text(BLOG_HTML)
    assert "<" not in txt and "**" not in txt and "#" not in txt
    assert "Guía B2B" in txt and "1. Uno" in txt and "• A link (https://nd.cl)" in txt


def test_post_exports_keep_text_and_escape_html(ex):
    pub = {"channel": "linkedin", "title": "Guía", "content": POST}
    assert ex.to_txt(pub) == POST + "\n"
    page = ex.to_html(pub)
    assert "<p>Primera línea gancho.<br>Segunda línea.</p>" in page
    assert "Insight &lt;clave&gt; &amp; dato." in page and "<title>Guía</title>" in page


def test_email_txt_and_md_carry_subject_and_preheader(ex):
    pub = {"channel": "email", "content": EMAIL_HTML, "subject": "IA en ventas", "preheader": "Lo nuevo"}
    assert ex.to_txt(pub).startswith("Asunto: IA en ventas\nPreheader: Lo nuevo\n\n")
    assert ex.to_markdown(pub).startswith("**Asunto:** IA en ventas\n\n*Lo nuevo*\n\n# Novedades")


def test_eml_is_a_draft_with_text_and_html(ex):
    pub = {"channel": "email", "content": EMAIL_HTML, "subject": "IA en ventas B2B", "preheader": "Lo nuevo"}
    msg = email.message_from_bytes(ex.to_eml(pub), policy=policy.default)
    assert msg["Subject"] == "IA en ventas B2B" and msg["X-Unsent"] == "1"
    assert msg.get_body(("plain",)).get_content().startswith("Novedades")
    html_part = msg.get_body(("html",)).get_content()
    assert "display:none" in html_part and "Lo nuevo" in html_part and "<h1>Novedades</h1>" in html_part


def test_eml_only_for_email(ex):
    with pytest.raises(ValueError):
        ex.export({"channel": "linkedin", "content": "x"}, "eml")


def test_filename_is_ascii_slug(ex):
    assert ex.filename({"title": "Guía de ventas B2B con IA ", "channel": "x"}, "md") == "guia-de-ventas-b2b-con-ia_x.md"
    assert ex.filename({"channel": "email"}, "eml") == "publicacion_email.eml"


def test_converter_is_linear_on_huge_input(ex):
    big = "<p>" + ("palabra " * 200_000) + "</p>" + "<li>x</li>" * 5_000
    start = time.perf_counter()
    ex.html_to_markdown(big)
    ex.to_html({"channel": "x", "content": ("línea\n" * 50_000)})
    assert time.perf_counter() - start < 3


# ── Endpoint ──────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("fmt, media", [("txt", "text/plain"), ("md", "text/markdown"), ("html", "text/html")])
async def test_export_endpoint_formats(client, repo, fmt, media):  # noqa: F811
    body = await _create(client, content="Post listo para LinkedIn. #IA")
    resp = await client.get(f"{API}/{body['id']}/export", params={"format": fmt})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(media)
    assert resp.headers["content-disposition"] == f'attachment; filename="guia-b2b-de-ia_linkedin.{fmt}"'
    assert "Post listo para LinkedIn." in resp.text


@pytest.mark.asyncio
async def test_export_eml_endpoint(client, repo):  # noqa: F811
    body = await _create(client, channel="email", content=EMAIL_HTML, subject="Asunto de prueba")
    resp = await client.get(f"{API}/{body['id']}/export", params={"format": "eml"})
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("message/rfc822")
    assert email.message_from_bytes(resp.content, policy=policy.default)["Subject"] == "Asunto de prueba"


@pytest.mark.asyncio
async def test_export_rejects_eml_for_posts_bad_format_and_empty(client, repo):  # noqa: F811
    post = await _create(client)
    assert (await client.get(f"{API}/{post['id']}/export", params={"format": "eml"})).status_code == 422
    assert (await client.get(f"{API}/{post['id']}/export", params={"format": "pdf"})).status_code == 422
    empty = await _create(client, content="")
    assert (await client.get(f"{API}/{empty['id']}/export")).status_code == 422


@pytest.mark.asyncio
async def test_export_foreign_publication_is_forbidden(client, repo):  # noqa: F811
    body = await _create(client)
    repo.docs[body["id"]]["userId"] = "someone-else"
    assert (await client.get(f"{API}/{body['id']}/export")).status_code == 403


def test_blog_exports_include_seo_metadata(ex):
    pub = {"channel": "blog", "title": "Post", "content": "<h1>Post</h1><p>Texto</p>",
           "seo": {"metaTitle": "Ventas B2B con IA", "metaDescription": 'Guía "práctica" <de> ventas',
                   "slug": "ventas-b2b-ia", "focusKeyword": "ventas B2B"}}
    page = ex.to_html(pub)
    assert "<title>Ventas B2B con IA</title>" in page
    assert '<meta name="description" content="Guía &quot;práctica&quot; &lt;de&gt; ventas">' in page
    md = ex.to_markdown(pub)
    assert md.startswith('---\ntitle: "Ventas B2B con IA"\ndescription: "Guía \'práctica\' <de> ventas"\n')
    assert 'slug: "ventas-b2b-ia"' in md and "# Post" in md
    plain = ex.to_markdown({**pub, "seo": {}})
    assert not plain.startswith("---") and "<meta name=\"description\"" not in ex.to_html({**pub, "seo": {}})
