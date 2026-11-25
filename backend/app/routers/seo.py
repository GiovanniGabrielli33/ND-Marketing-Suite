"""SEO of a stored piece (RF-MKT-06): its metadata, its evaluation and AI suggestions.

  GET  /seo/{kind}/{id}?bookId=     stored SEO data + fresh evaluation of the current content
  PUT  /seo/{kind}/{id}             save focus keyword / meta title / meta description / slug
  POST /seo/{kind}/{id}/suggest     AI proposals (keywords, meta title, meta description, slug); not saved

kind = chapter | asset | publication. SEO applies to long-form content: book
chapters, AI assets of type article / newsletter / one-pager / whitepaper and
blog publications (not social posts, infographics or emails).
The `seo` object is outside the review hash: editing metadata does not reopen
an approval of the text.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.seo import SeoFields, SeoState, SeoSuggestions, SeoSuggestRequest
from app.services import content_agents, seo, seo_ai
from app.services.brand_service import brand_context, load_brand
from app.services.domain_guard import require_in_scope
from app.services.firestore_service import assets_repo, books_repo, now_utc, publications_repo

router = APIRouter(prefix="/seo", tags=["SEO"])

SEO_ASSET_TYPES = {"article", "newsletter", "one_pager", "whitepaper"}
SEO_CHANNELS = {"blog"}
KINDS = ("chapter", "asset", "publication")


@dataclass
class _Piece:
    kind:     str
    id:       str
    doc:      Dict[str, Any]
    ctype:    str
    language: str
    save:     Callable[[Dict[str, Any]], Awaitable[Any]]

    @property
    def stored(self) -> Dict[str, Any]:
        return dict(self.doc.get("seo") or {})


def _owned(doc: Optional[Dict[str, Any]], user: CurrentUser, what: str) -> Dict[str, Any]:
    if not doc:
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


async def _piece(kind: str, item_id: str, book_id: Optional[str], user: CurrentUser) -> _Piece:
    if kind not in KINDS:
        raise HTTPException(status_code=422, detail="kind debe ser chapter, asset o publication.")
    if kind == "chapter":
        if not book_id:
            raise HTTPException(status_code=422, detail="bookId es obligatorio para un capítulo.")
        book = _owned(await books_repo.get(book_id), user, "Book")
        doc = next((c for c in await books_repo.get_chapters(book_id) if c.get("id") == item_id), None)
        if not doc:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return _Piece(kind, item_id, doc, "chapter", doc.get("language") or book.get("language") or "es",
                      lambda data: books_repo.update_chapter(book_id, item_id, data))
    if kind == "asset":
        doc = _owned(await assets_repo.get(item_id), user, "Asset")
        if doc.get("type") not in SEO_ASSET_TYPES:
            raise HTTPException(status_code=422, detail="El análisis SEO aplica a artículos, newsletters, one-pagers y whitepapers.")
        return _Piece(kind, item_id, doc, doc["type"], doc.get("language") or "es",
                      lambda data: assets_repo.update(item_id, data))
    doc = _owned(await publications_repo.get(item_id), user, "Publication")
    if doc.get("channel") not in SEO_CHANNELS:
        raise HTTPException(status_code=422, detail="El análisis SEO aplica a publicaciones de blog.")
    return _Piece(kind, item_id, doc, "blog", doc.get("language") or "es",
                  lambda data: publications_repo.update(item_id, data))


def _report(piece: _Piece, data: Dict[str, Any]) -> Dict[str, Any]:
    return seo.analyze(
        str(piece.doc.get("content") or ""),
        title=data.get("metaTitle") or piece.doc.get("title") or "",
        keyword=data.get("focusKeyword") or "", meta_description=data.get("metaDescription") or "",
        slug=data.get("slug") or "", language=piece.language, content_type=piece.ctype,
    )


def _state(piece: _Piece, data: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    return {"kind": piece.kind, "id": piece.id, "title": piece.doc.get("title") or "",
            "contentType": piece.ctype, "seo": data, "report": report}


@router.get("/{kind}/{item_id}", response_model=SeoState)
async def get_seo(
    kind:    str,
    item_id: str,
    bookId:  Optional[str] = Query(None),
    user:    CurrentUser = Depends(get_current_user),
):
    piece = await _piece(kind, item_id, bookId, user)
    data = piece.stored
    return _state(piece, data, _report(piece, data))


@router.put("/{kind}/{item_id}", response_model=SeoState)
async def save_seo(
    kind:    str,
    item_id: str,
    body:    SeoFields,
    user:    CurrentUser = Depends(get_current_user),
):
    piece = await _piece(kind, item_id, body.bookId, user)
    data = piece.stored
    for field in ("focusKeyword", "metaTitle", "metaDescription"):
        value = getattr(body, field)
        if value is not None:
            data[field] = " ".join(value.split())
    if body.slug is not None:
        data["slug"] = seo.slugify(body.slug)
    report = _report(piece, data)
    data.update(lastScore=report["score"], updatedAt=now_utc())
    await piece.save({"seo": data})
    return _state(piece, data, report)


@router.post("/{kind}/{item_id}/suggest", response_model=SeoSuggestions)
async def suggest_seo(
    kind:    str,
    item_id: str,
    body:    SeoSuggestRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    piece = await _piece(kind, item_id, body.bookId, user)
    keyword = body.focusKeyword if body.focusKeyword is not None else piece.stored.get("focusKeyword", "")
    await require_in_scope(piece.doc.get("title"), str(piece.doc.get("content") or ""))
    try:
        with brand_context(await load_brand(user.sub)):          # RF-MKT-07 applies to the suggestions too
            return await seo_ai.suggest(
                str(piece.doc.get("content") or ""), title=piece.doc.get("title") or "", keyword=keyword,
                language_name=content_agents.language_name(piece.language), content_type=piece.ctype,
            )
    except seo_ai.SuggestionError as exc:
        raise HTTPException(status_code=422 if "corto" in str(exc) else 502, detail=str(exc)) from exc
