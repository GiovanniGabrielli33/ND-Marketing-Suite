"""
HTML -> PDF with WeasyPrint for user-editable content (books, assets, proposals).

Three guards, all needed because any user can put arbitrary HTML in a chapter:
  * no resource fetching: file:// and network URLs would read server files or
    reach internal services; only raster data: URIs are allowed;
  * no SVG: nested <use> references render at exponential cost (a 1 KB chapter
    took 24 s), and the product never puts SVG in a document;
  * a process-wide cap of concurrent renders, so a burst of exports cannot take
    every threadpool thread and CPU of the API worker.
"""
from __future__ import annotations

import re
import threading

MAX_CONCURRENT_RENDERS = 2
RENDER_WAIT_SECONDS = 30

_SVG_BLOCK = re.compile(r"<svg\b.*?(?:</svg\s*>|$)", re.I | re.S)
_SVG_TAGS = re.compile(r"</?(?:svg|use|symbol)\b[^>]*>", re.I)
_RASTER_DATA_URI = re.compile(r"data:image/(?:png|jpe?g|gif|webp)[;,]", re.I)

_slots = threading.BoundedSemaphore(MAX_CONCURRENT_RENDERS)


class RenderBusy(Exception):
    """Every render slot stayed busy for RENDER_WAIT_SECONDS."""


def strip_svg(document_html: str) -> str:
    out = _SVG_BLOCK.sub("", document_html)
    return _SVG_TAGS.sub("", out)       # stray closing tags or orphan <use>


def deny_remote_resources(url: str, *args, **kwargs):
    """URL fetcher for WeasyPrint: only inline raster images (data:image/png…)."""
    if _RASTER_DATA_URI.match(url):
        from weasyprint.urls import default_url_fetcher
        return default_url_fetcher(url, *args, **kwargs)
    raise ValueError(f"Recurso bloqueado en el PDF: {url[:80]}")


def render_pdf(document_html: str) -> bytes:
    """Blocking: call it through run_in_threadpool."""
    if not _slots.acquire(timeout=RENDER_WAIT_SECONDS):
        raise RenderBusy()
    try:
        from weasyprint import HTML
        return HTML(string=strip_svg(document_html), url_fetcher=deny_remote_resources).write_pdf()
    finally:
        _slots.release()
