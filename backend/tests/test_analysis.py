"""Content analysis router — SEO endpoint (Sonar S930: the router passed a
``language`` argument that ``analyse_seo`` did not accept → TypeError / 500)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

SEO_JSON = '{"score": 72, "breakdown": {"keywordDensity": 60, "readability": 80, "headingStructure": 70, "metaQuality": 75}, "recommendations": ["Usa más subtítulos"]}'


@pytest.mark.asyncio
async def test_seo_endpoint_returns_analysis(client):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value=SEO_JSON)
    with patch.object(g, "_chat_completion", chat):
        r = await client.post("/api/v1/analysis/seo", json={"content": "<p>Texto de prueba</p>"})
    assert r.status_code == 200
    assert r.json()["score"] == 72
    prompt = chat.await_args.args[0][0]["content"]
    assert "recommendation in Spanish" in prompt          # default language "es"


@pytest.mark.asyncio
async def test_seo_endpoint_respects_language(client):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value=SEO_JSON)
    with patch.object(g, "_chat_completion", chat):
        r = await client.post("/api/v1/analysis/seo", json={"content": "<p>Sample text</p>", "language": "en"})
    assert r.status_code == 200
    assert "recommendation in English" in chat.await_args.args[0][0]["content"]


@pytest.mark.asyncio
async def test_analyse_seo_unknown_language_passes_through(app):
    from app.services import gemini_service as g
    chat = AsyncMock(return_value=SEO_JSON)
    with patch.object(g, "_chat_completion", chat):
        await g.analyse_seo("<p>x</p>", language="Italian")
    assert "recommendation in Italian" in chat.await_args.args[0][0]["content"]
