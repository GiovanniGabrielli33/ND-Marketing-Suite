"""Content library router (RF-MKT-04) — store, categorize, search and reuse.

  GET    /library                            search everything the user has (books, chapters,
                                             assets, templates, publications, brand assets)
  PATCH  /library/items/{type}/{id}          set category / tags of an item
  POST   /library/brand-assets               upload a logo, image or PDF (multipart)
  GET    /library/brand-assets               list brand assets
  GET    /library/brand-assets/{id}          metadata
  PUT    /library/brand-assets/{id}          rename / re-label
  DELETE /library/brand-assets/{id}          delete metadata and file
  GET    /library/brand-assets/{id}/file     the file itself (?download=true to save it)
"""
from __future__ import annotations

import asyncio
import logging
import unicodedata
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.library import (
    TAGGABLE_TYPES, BrandAssetKind, BrandAssetOut, BrandAssetUpdate, LibraryItemType,
    LibraryMetaUpdate, LibraryResponse, clean_category, clean_tags,
)
from app.services import library_service as lib
from app.services.firestore_service import (
    assets_repo, books_repo, brand_assets_repo, publications_repo, templates_repo,
)
from app.services.library_storage import InvalidFile, library_store, max_bytes, sniff

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/library", tags=["Library"])

# Served files must never be treated as a page by the browser (an SVG can carry script).
_FILE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "Cache-Control": "private, max-age=300",
}


# ── Helpers ───────────────────────────────────────────────────────────────────
def _repo(item_type: LibraryItemType):
    # Resolved at call time (not in a module-level dict) so tests can patch the repos.
    return {
        LibraryItemType.book:        books_repo,
        LibraryItemType.asset:       assets_repo,
        LibraryItemType.template:    templates_repo,
        LibraryItemType.publication: publications_repo,
        LibraryItemType.brand_asset: brand_assets_repo,
    }[item_type]


def _owned(doc: Optional[Dict[str, Any]], user: CurrentUser, what: str) -> Dict[str, Any]:
    if not doc:
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


async def _mine(repo, user: CurrentUser) -> List[Dict[str, Any]]:
    # Owner filter only: no composite index needed (see library_service docstring).
    return await repo.list(filters=[("userId", "==", user.sub)], limit=lib.SCAN_CAP)


async def _chapters(books: List[Dict[str, Any]]) -> List[lib.Entry]:
    async def one(book):
        try:
            return [lib.from_chapter(c, book) for c in await books_repo.get_chapters(book["id"])]
        except Exception as exc:  # noqa: BLE001 — one broken book must not break the search
            logger.warning("library: could not read chapters of %s: %s", book.get("id"), exc)
            return []
    groups = await asyncio.gather(*(one(b) for b in books[:lib.CHAPTER_BOOKS_CAP]))
    return [e for g in groups for e in g]


def _parse_tags(raw: Optional[str]) -> List[str]:
    """Tags from a multipart form: comma-separated."""
    try:
        return clean_tags((raw or "").split(","))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _clean_filename(name: Optional[str]) -> str:
    base = (name or "archivo").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if unicodedata.category(ch)[0] != "C").strip()
    return (base or "archivo")[:120]


def _content_disposition(filename: str, download: bool) -> str:
    kind = "attachment" if download else "inline"
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "") or "archivo"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


# ── Search ────────────────────────────────────────────────────────────────────
@router.get("", response_model=LibraryResponse)
async def search_library(
    q:        Optional[str]                  = Query(None, max_length=200),
    types:    Optional[List[LibraryItemType]] = Query(None, alias="type"),
    category: Optional[str]                  = Query(None, max_length=50),
    tag:      Optional[str]                  = Query(None, max_length=30),
    limit:    int                            = Query(24, ge=1, le=100),
    offset:   int                            = Query(0, ge=0),
    user:     CurrentUser                    = Depends(get_current_user),
):
    books, assets, own_templates, public_templates, publications, brand = await asyncio.gather(
        _mine(books_repo, user),
        _mine(assets_repo, user),
        _mine(templates_repo, user),
        templates_repo.list(filters=[("isPublic", "==", True)], limit=50),
        _mine(publications_repo, user),
        _mine(brand_assets_repo, user),
    )
    seen = {t["id"] for t in own_templates}
    templates = own_templates + [t for t in public_templates if t["id"] not in seen]

    entries: List[lib.Entry] = (
        [lib.from_book(b) for b in books]
        + [lib.from_asset(a) for a in assets]
        + [lib.from_template(t, user.sub) for t in templates]
        + [lib.from_publication(p) for p in publications]
        + [lib.from_brand_asset(b) for b in brand]
    )
    # Chapters are many and only worth reading when the user searches their text.
    if (q and q.strip()) or (types and LibraryItemType.chapter in types):
        entries += await _chapters(books)

    truncated = any(len(docs) >= lib.SCAN_CAP for docs in (books, assets, own_templates, publications, brand)) \
        or len(books) > lib.CHAPTER_BOOKS_CAP

    matched = lib.search(entries, q)
    result = lib.apply_filters(matched, types, category, tag)
    return LibraryResponse(
        items=[e.item for e in result[offset: offset + limit]],
        total=len(result),
        facets=lib.facets(matched),
        truncated=truncated,
    )


# ── Category / tags of any item ───────────────────────────────────────────────
@router.patch("/items/{item_type}/{item_id}")
async def update_item_meta(
    item_type: LibraryItemType,
    item_id:   str,
    body:      LibraryMetaUpdate,
    user:      CurrentUser = Depends(get_current_user),
):
    if item_type not in TAGGABLE_TYPES:
        raise HTTPException(status_code=422, detail="Los capítulos usan la categoría y etiquetas de su libro.")
    repo = _repo(item_type)
    _owned(await repo.get(item_id), user, "Item")
    changes = body.model_dump(exclude_unset=True)
    if "tags" in changes and changes["tags"] is None:
        changes["tags"] = []
    if not changes:
        raise HTTPException(status_code=422, detail="Nada que actualizar.")
    updated = await repo.update(item_id, changes)
    return {"type": item_type.value, "id": item_id,
            "category": updated.get("category"), "tags": updated.get("tags") or []}


# ── Brand assets ──────────────────────────────────────────────────────────────
@router.post("/brand-assets", response_model=BrandAssetOut, status_code=201)
async def upload_brand_asset(
    file:        UploadFile               = File(...),
    name:        Optional[str]            = Form(None, max_length=120),
    kind:        Optional[BrandAssetKind] = Form(None),
    description: Optional[str]            = Form(None, max_length=500),
    category:    Optional[str]            = Form(None),
    tags:        Optional[str]            = Form(None),
    user:        CurrentUser              = Depends(get_current_user),
):
    data = await file.read(max_bytes() + 1)
    try:
        info = sniff(data)
        category = clean_category(category)
    except (InvalidFile, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    tag_list = _parse_tags(tags)

    filename = _clean_filename(file.filename)
    if "." not in filename:
        filename = f"{filename}.{info.extension}"
    display = " ".join((name or "").split()) or filename.rsplit(".", 1)[0]
    if kind is None:
        kind = BrandAssetKind.document if info.mime_type == "application/pdf" else BrandAssetKind.image

    file_id = library_store.new_file_id()
    await asyncio.to_thread(library_store.save, user.sub, file_id, data, info.mime_type)
    try:
        return await brand_assets_repo.create({
            "userId": user.sub, "name": display[:120], "kind": kind.value,
            "description": (description or "").strip() or None,
            "category": category, "tags": tag_list,
            "fileId": file_id, "fileName": filename, "mimeType": info.mime_type,
            "sizeBytes": len(data), "width": info.width, "height": info.height,
        })
    except Exception:
        await asyncio.to_thread(library_store.delete, user.sub, file_id)
        raise


@router.get("/brand-assets", response_model=List[BrandAssetOut])
async def list_brand_assets(
    kind: Optional[BrandAssetKind] = Query(None),
    user: CurrentUser              = Depends(get_current_user),
):
    docs = await _mine(brand_assets_repo, user)
    if kind:
        docs = [d for d in docs if d.get("kind") == kind.value]
    docs.sort(key=lambda d: lib.as_dt(d.get("createdAt")) or lib.MIN_DATE, reverse=True)
    return docs


@router.get("/brand-assets/{asset_id}", response_model=BrandAssetOut)
async def get_brand_asset(asset_id: str, user: CurrentUser = Depends(get_current_user)):
    return _owned(await brand_assets_repo.get(asset_id), user, "Brand asset")


@router.put("/brand-assets/{asset_id}", response_model=BrandAssetOut)
async def update_brand_asset(
    asset_id: str,
    body:     BrandAssetUpdate,
    user:     CurrentUser = Depends(get_current_user),
):
    _owned(await brand_assets_repo.get(asset_id), user, "Brand asset")
    changes = body.model_dump(exclude_unset=True, mode="json")
    if changes.get("name") is None:
        changes.pop("name", None)
    if changes.get("kind") is None:
        changes.pop("kind", None)
    if "tags" in changes and changes["tags"] is None:
        changes["tags"] = []
    if not changes:
        raise HTTPException(status_code=422, detail="Nada que actualizar.")
    return await brand_assets_repo.update(asset_id, changes)


@router.delete("/brand-assets/{asset_id}", status_code=204)
async def delete_brand_asset(asset_id: str, user: CurrentUser = Depends(get_current_user)):
    doc = _owned(await brand_assets_repo.get(asset_id), user, "Brand asset")
    await brand_assets_repo.delete(asset_id)
    try:
        await asyncio.to_thread(library_store.delete, user.sub, doc["fileId"])
    except Exception as exc:  # noqa: BLE001 — the record is gone; an orphan file is harmless
        logger.warning("library: could not delete file of %s: %s", asset_id, exc)


@router.get("/brand-assets/{asset_id}/file")
async def download_brand_asset(
    asset_id: str,
    download: bool        = Query(False),
    user:     CurrentUser = Depends(get_current_user),
):
    doc = _owned(await brand_assets_repo.get(asset_id), user, "Brand asset")
    try:
        data = await asyncio.to_thread(library_store.read, user.sub, doc["fileId"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="El archivo ya no está disponible.") from exc
    headers = {**_FILE_HEADERS,
               "Content-Disposition": _content_disposition(doc.get("fileName") or "archivo", download)}
    return Response(content=data, media_type=doc["mimeType"], headers=headers)
