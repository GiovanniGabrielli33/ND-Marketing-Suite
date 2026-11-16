"""Read a public web page given by the user (RF-MKT-03, research agent).

The research agent only uses sources it was given: the brief, a book of the
library and up to a few reference URLs. This module downloads those URLs and
keeps the readable text.

Server-side requests to user-supplied URLs are an SSRF risk, so:
  * only http / https on the default ports;
  * every hop (including redirects, followed by hand, at most 3) must resolve
    only to public IP addresses — no localhost, private ranges, link-local
    (cloud metadata), multicast or reserved addresses;
  * at most 2 MB are read, HTML or plain text only, 10 s timeout.
"""
from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from typing import Dict, List
from urllib.parse import urljoin, urlsplit

import httpx

from app.services import seo

MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 8000
MAX_REDIRECTS = 3
TIMEOUT = 10.0
_TEXT_TYPES = ("text/html", "text/plain", "application/xhtml+xml")
_HEADERS = {"User-Agent": "NoonDalton-Marketing-Suite/1.0 (research agent)",
            "Accept": "text/html,text/plain;q=0.9"}


class FetchError(Exception):
    """The page could not be read; the message is shown to the user."""


async def _public_or_raise(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("solo se aceptan enlaces http o https")
    if parts.port not in (None, 80, 443):
        raise FetchError("puerto no permitido")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError("el dominio no existe") from exc
    for info in infos:
        ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        if not ip.is_global:
            raise FetchError("la dirección no es pública")


_TITLE_RE = re.compile(r"<title[^>]*>([^<]{1,300})</title>", re.I)


def _readable(html_or_text: str) -> Dict[str, str]:
    doc = seo.extract(html_or_text)
    m = _TITLE_RE.search(html_or_text[:20000])            # <title> beats the first heading (often a menu)
    h1 = next((t for lvl, t in doc.headings if lvl == 1), "")
    title = " ".join(html.unescape(m.group(1)).split()) if m else (h1 or next((t for _, t in doc.headings), ""))
    text = "\n".join([t for _, t in doc.headings[:1]] + doc.blocks)
    return {"title": title[:200], "text": seo.clip(text, MAX_TEXT) if len(text) > MAX_TEXT else text}


async def fetch_page(url: str, client: httpx.AsyncClient | None = None) -> Dict[str, str]:
    """{url, title, text}. Raises FetchError with a short reason in Spanish."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, headers=_HEADERS)
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await _public_or_raise(current)
            async with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                if resp.status_code != 200:
                    raise FetchError(f"la página respondió {resp.status_code}")
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype and ctype not in _TEXT_TYPES:
                    raise FetchError(f"no es una página de texto ({ctype})")
                body = b""
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                text = body[:MAX_BYTES].decode(resp.encoding or "utf-8", errors="replace")
                page = _readable(text)
                if len(seo.words(page["text"])) < 50:
                    raise FetchError("la página casi no tiene texto legible")
                return {"url": current, **page}
        raise FetchError("demasiadas redirecciones")
    except httpx.HTTPError as exc:
        raise FetchError("no se pudo conectar") from exc
    finally:
        if own:
            await client.aclose()


async def fetch_all(urls: List[str]) -> List[Dict[str, str]]:
    """Each result is {url, title, text} or {url, error}. Never raises."""
    async def one(u: str) -> Dict[str, str]:
        try:
            return await fetch_page(u)
        except FetchError as exc:
            return {"url": u, "error": str(exc)}
    return list(await asyncio.gather(*(one(u) for u in urls)))
