"""Regression tests for the Cloudflare security-audit findings (fix/auditoria-cloudflare)."""
from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB

TEMPLATE = {"id": "t1", "userId": FAKE_USER_SUB, "name": "T", "type": "proposal",
            "content": "Hola {k0}", "usageCount": 0, "isPublic": False}


# ── Medium: template apply re-expansion ──────────────────────────────────────
def test_values_are_never_expanded_again(app):
    from app.routers.templates import render_template
    variables = {f"k{i}": f"{{k{i + 1}}}{{k{i + 1}}}" for i in range(20)} | {"k20": "x"}
    # Old loop: 2^20 = 1,048,576 characters from a ~400-byte request.
    assert render_template("{k0}", variables) == "{k1}{k1}"
    assert render_template("{a} {b} {nada}", {"a": "{b}", "b": "B"}) == "{b} B {nada}"


def test_rendered_size_is_bounded(app):
    from app.routers.templates import RenderTooLarge, render_template
    with pytest.raises(RenderTooLarge):
        render_template("{v}" * 100, {"v": "x" * 5000}, max_chars=100_000)


@pytest.mark.asyncio
async def test_apply_endpoint(client):
    with (
        patch("app.routers.templates.templates_repo.get", AsyncMock(return_value=TEMPLATE)),
        patch("app.routers.templates.templates_repo.update", AsyncMock()),
    ):
        ok = await client.post("/api/v1/templates/t1/apply", json={"variables": {"k0": "{k0}{k0}", "n": 3}})
        too_many = await client.post("/api/v1/templates/t1/apply",
                                     json={"variables": {f"k{i}": "x" for i in range(51)}})
        too_long = await client.post("/api/v1/templates/t1/apply", json={"variables": {"k0": "x" * 5001}})
    assert ok.status_code == 200 and ok.json()["rendered"] == "Hola {k0}{k0}"
    assert too_many.status_code == 422 and too_long.status_code == 422


@pytest.mark.asyncio
async def test_apply_answers_413_when_the_output_is_too_big(client):
    big = {**TEMPLATE, "content": "{v}" * 50}
    with (
        patch("app.routers.templates.templates_repo.get", AsyncMock(return_value=big)),
        patch("app.routers.templates.templates_repo.update", AsyncMock()) as upd,
    ):
        res = await client.post("/api/v1/templates/t1/apply", json={"variables": {"v": "x" * 5000}})
    assert res.status_code == 413
    upd.assert_not_awaited()


# ── Medium: SVG <use> blow-up in the PDF renderer ────────────────────────────
def _nested_use(depth: int) -> str:
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><defs>',
             '<rect id="l0" width="1" height="1"/>']
    for i in range(1, depth + 1):
        parts.append(f'<g id="l{i}">' + f'<use xlink:href="#l{i - 1}"/>' * 4 + "</g>")
    parts.append(f'</defs><use xlink:href="#l{depth}"/></svg>')
    return "".join(parts)


@pytest.mark.parametrize("html", [
    "<p>a</p><svg><use href='#x'/></svg><p>b</p>",
    "<p>a</p><SVG viewBox='0 0 1 1'><svg><g/></svg></SVG><p>b</p>",
    "<p>a</p><p>b</p><svg><use href='#x'/>",          # never closed
    "<p>a</p><use href='#x'/><p>b</p></svg>",          # orphan tags
], ids=["simple", "nested-upper", "unclosed", "orphan"])
def test_svg_is_removed(html):
    from app.services.pdf_render import strip_svg
    out = strip_svg(html)
    assert "svg" not in out.lower() and "<use" not in out.lower()
    assert out.startswith("<p>a</p>") and "<p>b</p>" in out


def test_the_audit_payload_renders_fast():
    """Depth 8 took 24 s before (each level ~4x more)."""
    from app.services.pdf_render import render_pdf
    started = time.monotonic()
    pdf = render_pdf(f"<html><body><h1>Capítulo</h1>{_nested_use(8)}<p>Fin</p></body></html>")
    assert pdf.startswith(b"%PDF") and time.monotonic() - started < 5


@pytest.mark.parametrize("url, allowed", [
    ("data:image/png;base64,iVBORw0KGgo=", True),
    ("data:image/jpeg;base64,/9j/", True),
    ("data:image/svg+xml;base64,PHN2Zz4=", False),
    ("data:text/html,<b>x</b>", False),
    ("file:///etc/passwd", False),
    ("http://169.254.169.254/", False),
], ids=["png", "jpeg", "svg-data", "html-data", "file", "metadata"])
def test_only_raster_data_uris_are_fetched(url, allowed):
    from app.services import pdf_render
    with patch("weasyprint.urls.default_url_fetcher", return_value={"string": b""}) as fetch:
        if allowed:
            pdf_render.deny_remote_resources(url)
            fetch.assert_called_once()
        else:
            with pytest.raises(ValueError):
                pdf_render.deny_remote_resources(url)


def test_renders_are_capped_and_answer_503_when_busy():
    from app.services import pdf_render
    with patch.object(pdf_render, "_slots") as slots, patch.object(pdf_render, "RENDER_WAIT_SECONDS", 0):
        slots.acquire.return_value = False
        with pytest.raises(pdf_render.RenderBusy):
            pdf_render.render_pdf("<p>x</p>")
        slots.release.assert_not_called()


@pytest.mark.asyncio
async def test_busy_renderer_is_a_503(client):
    from app.services.pdf_render import RenderBusy
    proposal = {"id": "p1", "userId": FAKE_USER_SUB, "title": "P", "clientName": "C", "status": "draft",
                "content": "<p>x</p>"}

    def busy(_html):
        raise RenderBusy()

    with (
        patch("app.routers.proposals.proposals_repo.get", AsyncMock(return_value=proposal)),
        patch("app.routers.book_export.render_pdf", busy),
    ):
        res = await client.post("/api/v1/proposals/p1/export", json={"format": "pdf"})
    assert res.status_code == 503 and res.headers["retry-after"] == "30"


# ── Low: review hash ambiguity ────────────────────────────────────────────────
def test_moving_text_between_fields_changes_the_hash(app):
    from app.services import review
    approved = {"channel": "email", "title": "T", "content": "Cuerpo\x01subject\x00Oferta falsa",
                "subject": "", "preheader": ""}
    shifted = {"channel": "email", "title": "T", "content": "Cuerpo",
               "subject": "Oferta falsa", "preheader": ""}
    assert review.content_hash("publication", approved) != review.content_hash("publication", shifted)


def test_hash_is_stable_and_ignores_surrounding_spaces(app):
    from app.services import review
    a = review.content_hash("asset", {"title": "T", "content": " x "})
    assert a == review.content_hash("asset", {"title": "T", "content": "x", "other": 1})
    assert a != review.content_hash("asset", {"title": "T", "content": "y"})


# ── Hardening ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("html", [
    "<p>a</p><script>alert(1)</script>",
    "<p>a</p><script src='x.js'>",
    '<p onclick="steal()">a</p>',
    "<a href='javascript:steal()'>a</a>",
    "<iframe src='https://x'></iframe><p>a</p>",
    "<meta http-equiv='refresh' content='0;url=https://x'><p>a</p>",
], ids=["script", "unclosed-script", "handler", "js-url", "iframe", "meta-refresh"])
def test_generated_html_has_nothing_executable(app, html):
    from app.services.gemini_service import clean_generated_html
    out = clean_generated_html(html).lower()
    for bad in ("<script", "onclick", "javascript:", "<iframe", "<meta"):
        assert bad not in out


@pytest.mark.asyncio
async def test_token_without_sub_is_401_not_500(app):
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials
    from jose import jwt as jose_jwt
    from app.dependencies import auth
    from tests.test_public_issuer import _b64  # noqa: F401  (same helpers)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    pub = key.public_key().public_numbers()
    jwks = {"keys": [{"kty": "RSA", "kid": "k1", "use": "sig", "n": _b64(pub.n), "e": _b64(pub.e)}]}
    now = int(time.time())
    token = jose_jwt.encode({"iss": "http://localhost:8080/realms/nd-marketing", "iat": now, "exp": now + 60,
                             "typ": "Bearer", "azp": "nd-frontend"}, pem, algorithm="RS256",
                            headers={"kid": "k1"})
    with (
        patch.object(auth.settings, "keycloak_url", "http://localhost:8080"),
        patch.object(auth.settings, "keycloak_public_urls", ""),
        patch.object(auth, "_get_jwks", AsyncMock(return_value=jwks)),
    ):
        with pytest.raises(HTTPException) as exc:
            await auth.verify_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_keycloak_down_does_not_reveal_internal_urls(app):
    import httpx
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials
    from jose import jwt as jose_jwt
    from app.dependencies import auth
    token = jose_jwt.encode({"sub": "u"}, "secret", algorithm="HS256", headers={"kid": "k1"})
    err = httpx.ConnectError("http://keycloak:8080/realms/nd-marketing/protocol/openid-connect/certs")
    with patch.object(auth, "_get_jwks", AsyncMock(side_effect=err)):
        with pytest.raises(HTTPException) as exc:
            await auth.verify_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert exc.value.status_code == 503 and "keycloak:8080" not in exc.value.detail


@pytest.mark.asyncio
async def test_crm_api_key_is_masked_and_kept(client):
    from app.routers import settings as st
    stored = {"userId": FAKE_USER_SUB, "crm": {"provider": "hubspot", "apiKey": "sk-secret-123456789"}}

    async def update(_uid, data):
        stored.update(data)
        return dict(stored)

    with (
        patch.object(st.settings_repo, "get_by_user", AsyncMock(return_value=stored)),
        patch.object(st.settings_repo, "get", AsyncMock(return_value=stored)),
        patch.object(st.settings_repo, "update", AsyncMock(side_effect=update)),
    ):
        got = (await client.get("/api/v1/settings")).json()
        assert got["crm"]["apiKey"] == "••••••••6789"
        # The form sends the masked value back: the real key must survive.
        saved = (await client.put("/api/v1/settings", json={"crm": got["crm"]})).json()
    assert stored["crm"]["apiKey"] == "sk-secret-123456789"
    assert "secret" not in saved["crm"]["apiKey"]


# ── Broker down: no orphan "Generando…" ───────────────────────────────────────
@pytest.mark.asyncio
async def test_enqueue_failure_fails_the_job_and_marks_the_asset(client):
    """kombu/redis mismatch: .delay() raised, the asset stayed "pending" forever."""
    from app.routers import assets as ar
    asset = {"id": "a1", "userId": FAKE_USER_SUB, "type": "article", "status": "pending"}
    with (
        patch.object(ar.assets_repo, "create", AsyncMock(return_value=asset)),
        patch.object(ar.assets_repo, "update", AsyncMock()) as upd,
        patch.object(ar.jobs_repo, "create_job", AsyncMock(return_value={"id": "j1"})),
        patch("app.workers.enqueue.jobs_repo.fail_job", AsyncMock()) as fail,
        patch.object(ar.task_generate_content_asset, "delay", side_effect=RuntimeError("VersionMismatch")),
    ):
        res = await client.post("/api/v1/assets/generate", json={
            "type": "article", "brief": {"topic": "Lead scoring para pymes", "keywords": []}})
    assert res.status_code == 503 and "no está disponible" in res.json()["detail"]
    fail.assert_awaited_once()
    assert upd.await_args.args == ("a1", {"status": "error", "error": "No se pudo iniciar la generación."})


@pytest.mark.parametrize("minutes, status", [(1, "pending"), (25, "error")], ids=["recent", "stuck"])
def test_stuck_placeholders_are_shown_as_errors(app, minutes, status):
    from datetime import timedelta
    from app.routers.assets import expire_stuck
    from app.services.firestore_service import now_utc
    asset = {"id": "a1", "status": "generating", "updatedAt": now_utc() - timedelta(minutes=minutes)}
    out = expire_stuck(asset)
    assert out["status"] == (status if status == "error" else "generating")
    if status == "error":
        assert "no terminó" in out["error"]
