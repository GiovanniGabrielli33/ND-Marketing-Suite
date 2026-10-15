"""
Book export router — download a book (or one of its versions) as a PDF.

  POST /books/{book_id}/export/pdf    body: {"chapterIds": [...]} (optional)

Without chapterIds the original book is exported (translations and segment
variants left out). The editor sends the chapter ids of the version on screen,
so a translation or a buyer-segment variant can be downloaded on its own.

The PDF is rendered synchronously with WeasyPrint (a book of 15 chapters takes
a second or two), off the event loop, and streamed back.

Translated versions are exported fully in their language: the book title and
description are translated once and cached on the book (`translations[lang]`),
chapter titles that were never translated (old translations, "overwrite" mode)
are translated and saved back (`titleLanguage`), and the fixed labels
(Contents / Chapter / Version…) come from a small per-language table.
"""
from __future__ import annotations

import asyncio
import html
import io
import logging
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.dependencies.auth import CurrentUser, get_current_user
from app.services import gemini_service
from app.services.brand_service import brand_context, load_brand
from app.services.firestore_service import books_repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/books", tags=["Export"])

MAX_EXPORT_CHAPTERS = 200


class PdfExportRequest(BaseModel):
    chapterIds: Optional[List[str]] = Field(
        None, max_length=MAX_EXPORT_CHAPTERS,
        description="Chapters to include, in book order. Defaults to the original chapters.",
    )


# ── Helpers ───────────────────────────────────────────────────────────────────
async def _get_book_for_user(book_id: str, user_id: str) -> dict:
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Libro no encontrado.")
    if book.get("userId") != user_id:
        raise HTTPException(status_code=403, detail="No tienes acceso a este libro.")
    return book


def _strip_tag(title: str, tag: Optional[str]) -> str:
    """'Intro [English]' → 'Intro' (the version is shown once, on the cover)."""
    if title and tag and title.endswith(f" [{tag}]"):
        return title[: -len(f" [{tag}]")]
    return title or ""


# ── Per-language fixed texts ──────────────────────────────────────────────────
_LABELS = {
    "es": {"contents": "Contenido", "chapter": "Capítulo", "chapters": "capítulos", "version": "Versión",
           "segment": "Segmento", "empty": "(Capítulo sin contenido todavía)", "untitled": "Libro sin título"},
    "en": {"contents": "Contents", "chapter": "Chapter", "chapters": "chapters", "version": "Version",
           "segment": "Segment", "empty": "(No content yet)", "untitled": "Untitled book"},
    "pt": {"contents": "Sumário", "chapter": "Capítulo", "chapters": "capítulos", "version": "Versão",
           "segment": "Segmento", "empty": "(Capítulo ainda sem conteúdo)", "untitled": "Livro sem título"},
    "fr": {"contents": "Sommaire", "chapter": "Chapitre", "chapters": "chapitres", "version": "Version",
           "segment": "Segment", "empty": "(Pas encore de contenu)", "untitled": "Livre sans titre"},
    "de": {"contents": "Inhalt", "chapter": "Kapitel", "chapters": "Kapitel", "version": "Version",
           "segment": "Segment", "empty": "(Noch kein Inhalt)", "untitled": "Buch ohne Titel"},
    "it": {"contents": "Indice", "chapter": "Capitolo", "chapters": "capitoli", "version": "Versione",
           "segment": "Segmento", "empty": "(Capitolo ancora senza contenuto)", "untitled": "Libro senza titolo"},
}
for _code, _lb in _LABELS.items():
    _lb["code"] = _code

_LANG_ALIASES = {
    "es": ("spanish", "español", "espanol", "castellano", "es"),
    "en": ("english", "inglés", "ingles", "en"),
    "pt": ("portuguese", "portugués", "portugues", "português", "pt"),
    "fr": ("french", "français", "francais", "francés", "frances", "fr"),
    "de": ("german", "deutsch", "alemán", "aleman", "de"),
    "it": ("italian", "italiano", "it"),
}


def labels_for(language: Optional[str]) -> dict:
    """'Portuguese (Brazil)' / 'pt-BR' / 'English' → label set. No language = the
    original book (Spanish). Unknown languages fall back to English labels."""
    if not language:
        return _LABELS["es"]
    name = language.strip().lower()
    for key, aliases in _LANG_ALIASES.items():
        if any(name == a or name.startswith(a + " ") or name.startswith(a + "-") or name.startswith(a + "(")
               for a in aliases):
            return _LABELS[key]
    return _LABELS["en"]


def _version_label(chapters: List[dict], lb: dict) -> Optional[str]:
    first = chapters[0]
    if first.get("segmentLabel"):
        lang = f" · {first['language']}" if first.get("language") else ""
        return f"{lb['segment']}: {first['segmentLabel']}{lang}"
    return first.get("language") or None


# ── Localization of a translated version ─────────────────────────────────────
_LANG_SUFFIX_RE = re.compile(r"\s*\[[^\]]+\]\s*$")
_TAG_RE = re.compile(r"<[^>]+>")
_MAX_PARALLEL_LLM = 4


async def _translated_book_texts(book: dict, lang: str) -> tuple[str, str]:
    """Book title + description in `lang`, cached on the book. Falls back to the
    original texts if the model fails — the PDF must still come out."""
    title, desc = book.get("title") or "", book.get("description") or ""
    cache = (book.get("translations") or {}).get(lang) or {}
    if cache.get("sourceTitle") == title and cache.get("sourceDescription") == desc and cache.get("title"):
        return cache["title"], cache.get("description", desc)
    try:
        new_title = (await gemini_service.translate_title(title=title, target_language=lang)).strip() or title
        new_desc = desc
        if desc.strip():
            raw = await gemini_service.translate_content(content=desc, target_language=lang,
                                                         adapt_cultural_nuances=False)
            new_desc = re.sub(r"\s+", " ", _TAG_RE.sub(" ", raw or "")).strip() or desc
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF export: book title translation failed (%s): %s", lang, exc)
        return title, desc
    translations = {**(book.get("translations") or {}), lang: {
        "title": new_title, "description": new_desc, "sourceTitle": title, "sourceDescription": desc}}
    try:
        await books_repo.update(book["id"], {"translations": translations})
    except Exception as exc:  # noqa: BLE001 — cache only
        logger.warning("PDF export: could not cache book translation: %s", exc)
    return new_title, new_desc


async def _ensure_translated_titles(book_id: str, chapters: List[dict], lang: str) -> None:
    """Translate (and save) chapter titles still in the source language. A chapter
    whose title was translated carries `titleLanguage == language`."""
    todo = [c for c in chapters if c.get("titleLanguage") != lang]
    if not todo:
        return
    sem = asyncio.Semaphore(_MAX_PARALLEL_LLM)

    async def fix(ch: dict) -> None:
        base = _LANG_SUFFIX_RE.sub("", ch.get("title") or "").strip() or (ch.get("title") or "")
        async with sem:
            try:
                translated = (await gemini_service.translate_title(title=base, target_language=lang)).strip()
            except Exception as exc:  # noqa: BLE001
                logger.warning("PDF export: title translation failed for %s: %s", ch.get("id"), exc)
                return
        if not translated:
            return
        # New-version translations keep the "[English]" suffix the editor relies on.
        new_title = f"{translated} [{lang}]" if ch.get("sourceChapterId") else translated
        ch["title"], ch["titleLanguage"] = new_title, lang
        try:
            await books_repo.update_chapter(book_id, ch["id"], {"title": new_title, "titleLanguage": lang})
        except Exception as exc:  # noqa: BLE001 — the PDF still uses the fixed title
            logger.warning("PDF export: could not save translated title for %s: %s", ch.get("id"), exc)

    await asyncio.gather(*(fix(c) for c in todo))


async def localize_version(book: dict, chapters: List[dict]) -> dict:
    """Book texts for the cover of this version (translated when it has a language)."""
    lang = chapters[0].get("language")
    if not lang:
        return book
    await _ensure_translated_titles(book["id"], chapters, lang)
    title, desc = await _translated_book_texts(book, lang)
    return {**book, "title": title, "description": desc}


def _safe_filename(title: str) -> str:
    base = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9]+", "-", base).strip("-").lower()[:80] or "libro"
    return f"{base}.pdf"


def _deny_remote_resources(url: str, *args, **kwargs):
    """Chapter HTML is user-editable: never let the renderer fetch URLs
    (internal services, file://, tracking pixels). Inline data: URIs are fine."""
    if url.startswith("data:"):
        from weasyprint.urls import default_url_fetcher
        return default_url_fetcher(url, *args, **kwargs)
    raise ValueError(f"Recurso externo bloqueado en el PDF: {url[:80]}")


_CSS = """
@page { size: A4; margin: 2.2cm 2cm 2.4cm;
        @bottom-center { content: counter(page); font-size: 9pt; color: #6b7280; } }
@page :first { @bottom-center { content: none; } }
body { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif;
       font-size: 10.5pt; line-height: 1.55; color: #111827; }
.cover { page-break-after: always; padding-top: 7cm; }
.cover h1 { font-size: 26pt; line-height: 1.2; margin: 0 0 .4cm; color: #312e81; }
.cover .desc { font-size: 12pt; color: #374151; }
.cover .meta { margin-top: 1.2cm; font-size: 9.5pt; color: #6b7280; }
.toc { page-break-after: always; }
.toc h2 { font-size: 16pt; color: #312e81; }
.toc ol { padding-left: 1.2em; } .toc li { margin: .15cm 0; }
.chapter { page-break-before: always; }
.chapter:first-of-type { page-break-before: auto; }
.chapter > h1 { font-size: 18pt; color: #312e81; margin: 0 0 .5cm; }
.chapter .num { display: block; font-size: 9.5pt; color: #6b7280; text-transform: uppercase;
                letter-spacing: .05em; margin-bottom: .1cm; }
h2 { font-size: 13.5pt; margin-top: .6cm; } h3 { font-size: 11.5pt; }
blockquote { border-left: 3px solid #c7d2fe; margin-left: 0; padding-left: .4cm; color: #374151; }
table { border-collapse: collapse; width: 100%; } td, th { border: 1px solid #e5e7eb; padding: 4px 6px; }
img { max-width: 100%; }
.empty { color: #9ca3af; font-style: italic; }
"""


def build_book_html(book: dict, chapters: List[dict]) -> str:
    lb = labels_for(chapters[0].get("language"))
    tag = chapters[0].get("segmentLabel") or chapters[0].get("language")
    version = _version_label(chapters, lb)
    title = html.escape(book.get("title") or lb["untitled"])
    desc = html.escape(book.get("description") or "")
    date = datetime.now(ZoneInfo("America/Santiago")).strftime("%d-%m-%Y")

    meta = f"{len(chapters)} {lb['chapters']} · {date}"
    if version:
        meta = f"{lb['version']}: {html.escape(version)} · {meta}"

    toc = "".join(f"<li>{html.escape(_strip_tag(c.get('title', ''), tag))}</li>" for c in chapters)
    body = []
    for i, ch in enumerate(chapters, 1):
        content = ch.get("content") or f'<p class="empty">{lb["empty"]}</p>'
        body.append(
            f'<section class="chapter"><span class="num">{lb["chapter"]} {i}</span>'
            f"<h1>{html.escape(_strip_tag(ch.get('title', ''), tag))}</h1>{content}</section>"
        )

    return (
        f'<!doctype html><html lang="{lb["code"]}">'
        f'<head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{_CSS}</style></head><body>"
        f'<div class="cover"><h1>{title}</h1><p class="desc">{desc}</p>'
        f'<p class="meta">{meta}<br>NoonDalton AI Marketing Suite</p></div>'
        f'<div class="toc"><h2>{lb["contents"]}</h2><ol>{toc}</ol></div>'
        f"{''.join(body)}</body></html>"
    )


def render_pdf(document_html: str) -> bytes:
    from weasyprint import HTML
    return HTML(string=document_html, url_fetcher=_deny_remote_resources).write_pdf()


# ── Endpoint ──────────────────────────────────────────────────────────────────
@router.post("/{book_id}/export/pdf")
async def export_book_pdf(
    book_id: str,
    body:    PdfExportRequest = PdfExportRequest(),
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user.sub)
    all_chapters = sorted(await books_repo.get_chapters(book_id), key=lambda c: c.get("orderIndex", 0))

    if body.chapterIds:
        wanted = set(body.chapterIds)
        chapters = [c for c in all_chapters if c["id"] in wanted]
        if len(chapters) != len(wanted):
            raise HTTPException(status_code=422, detail="Algunos capítulos no pertenecen a este libro.")
    else:
        chapters = [c for c in all_chapters if not c.get("sourceChapterId")]

    if not chapters:
        raise HTTPException(status_code=422, detail="El libro no tiene capítulos para exportar.")
    if not any((c.get("content") or "").strip() for c in chapters):
        raise HTTPException(status_code=422, detail="Los capítulos aún no tienen contenido. Genera el contenido antes de exportar.")

    # The filename keeps the original title (slugged); the cover uses the localized one.
    # RF-MKT-07: translated titles follow the account's brand guidelines too.
    with brand_context(await load_brand(user.sub)):
        cover_book = await localize_version(book, chapters)
    try:
        pdf_bytes = await run_in_threadpool(render_pdf, build_book_html(cover_book, chapters))
    except Exception as exc:  # WeasyPrint / font problems → readable error, not a bare 500
        raise HTTPException(status_code=500, detail=f"No se pudo generar el PDF: {exc}") from exc

    tag = chapters[0].get("segmentLabel") or chapters[0].get("language")
    filename = _safe_filename(f"{book.get('title') or 'libro'} {tag or ''}")
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}"},
    )
