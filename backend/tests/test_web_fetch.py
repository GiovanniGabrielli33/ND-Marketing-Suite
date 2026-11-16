"""Reference URLs for the research agent (RF-MKT-03): read public pages only."""
from __future__ import annotations

import socket
from unittest.mock import patch

import httpx
import pytest

from app.services import web_fetch

PAGE = "<html><head><title>x</title></head><body><h1>Estudio de ventas</h1><p>" + "Dato útil sobre ventas B2B. " * 30 + "</p></body></html>"


def _dns(mapping):
    async def fake(host, port, type=0):
        if host not in mapping:
            raise socket.gaierror("nope")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host], 0))]
    return patch("asyncio.base_events.BaseEventLoop.getaddrinfo", side_effect=fake)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


@pytest.mark.parametrize("url, reason", [
    ("http://localhost/x", "pública"), ("http://interno.cl/x", "pública"), ("http://metadata.cl/", "pública"),
    ("ftp://ejemplo.cl/x", "http"), ("http://ejemplo.cl:8080/x", "puerto"), ("http://noexiste.cl/", "no existe"),
], ids=["localhost", "privada", "metadata-nube", "ftp", "puerto", "dns"])
async def test_only_public_http_addresses(url, reason):
    with _dns({"localhost": "127.0.0.1", "interno.cl": "10.0.0.5", "metadata.cl": "169.254.169.254",
               "ejemplo.cl": "93.184.216.34"}):
        with pytest.raises(web_fetch.FetchError, match=reason):
            await web_fetch.fetch_page(url, _client(lambda r: httpx.Response(200, text=PAGE)))


async def test_reads_the_text_of_a_public_page():
    with _dns({"ejemplo.cl": "93.184.216.34"}):
        page = await web_fetch.fetch_page("https://ejemplo.cl/estudio", _client(
            lambda r: httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"})))
    assert page["title"] == "x" and "Dato útil sobre ventas B2B" in page["text"]     # <title> wins
    assert "<p>" not in page["text"]


async def test_redirect_to_a_private_address_is_blocked():
    def handler(request):
        if request.url.host == "ejemplo.cl":
            return httpx.Response(302, headers={"location": "http://interno.cl/admin"})
        return httpx.Response(200, text=PAGE)
    with _dns({"ejemplo.cl": "93.184.216.34", "interno.cl": "192.168.1.10"}):
        with pytest.raises(web_fetch.FetchError, match="pública"):
            await web_fetch.fetch_page("https://ejemplo.cl/", _client(handler))


@pytest.mark.parametrize("response, reason", [
    (httpx.Response(404, text="no"), "404"),
    (httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}), "texto"),
    (httpx.Response(200, text="<p>Hola</p>", headers={"content-type": "text/html"}), "legible"),
], ids=["404", "pdf", "sin-texto"])
async def test_unusable_pages(response, reason):
    with _dns({"ejemplo.cl": "93.184.216.34"}):
        with pytest.raises(web_fetch.FetchError, match=reason):
            await web_fetch.fetch_page("https://ejemplo.cl/", _client(lambda r: response))


async def test_fetch_all_never_raises():
    async def fake(url, client=None):
        if "malo" in url:
            raise web_fetch.FetchError("la página respondió 500")
        return {"url": url, "title": "T", "text": "x"}
    with patch.object(web_fetch, "fetch_page", side_effect=fake):
        out = await web_fetch.fetch_all(["https://bueno.cl", "https://malo.cl"])
    assert out[0]["title"] == "T" and out[1] == {"url": "https://malo.cl", "error": "la página respondió 500"}


def test_title_falls_back_to_h1_not_to_a_menu_heading():
    from app.services.web_fetch import _readable
    page = _readable("<nav><h3>Blogs</h3></nav><h1>Qué es lead scoring</h1><p>" + "Texto. " * 60 + "</p>")
    assert page["title"] == "Qué es lead scoring"
    assert _readable("<head><title>Lead Scoring &amp; más | Blog</title></head><h3>Blogs</h3><p>x</p>")["title"] == \
        "Lead Scoring & más | Blog"
