"""
Assets router — generate and manage marketing assets.

Endpoints:
  GET    /assets                           — list user's assets
  GET    /assets/{asset_id}               — get one asset
  PUT    /assets/{asset_id}/content       — RF-MKT-05: edit the generated text (HTML or posts)
  DELETE /assets/{asset_id}               — delete asset
  GET    /assets/{asset_id}/download      — download as PDF (rendered on demand)
  POST   /assets/generate                          — RF-MKT-01: article / newsletter /
                                                     one-pager / whitepaper / social posts
                                                     from a brief OR a book (async)
  POST   /books/{book_id}/assets/one-pager         — generate one-pager (async)
  POST   /books/{book_id}/assets/whitepaper        — generate whitepaper (async)
  POST   /books/{book_id}/assets/social-posts      — generate social posts (async)
  POST   /books/{book_id}/assets/infographic       — generate infographic data (async)
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timezone
import logging
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, StreamingResponse

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.asset import (
    AssetOut, AssetListResponse, AssetContentUpdate,
    GenerateOnePagerRequest, GenerateWhitepaperRequest,
    GenerateSocialPostsRequest, GenerateInfographicRequest, GenerateAssetRequest,
)
from app.schemas.job import JobAccepted
from app.services.firestore_service import AIQuotaExceeded, assets_repo, jobs_repo, books_repo, now_utc
from app.services import content_agents, review
from app.services.domain_guard import require_in_scope, subject
from app.services.storage_service import storage_service
from app.workers.tasks.asset_tasks import (
    task_generate_content_asset,
    task_generate_social_posts,
    task_generate_infographic,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Assets"])

_language_name = content_agents.language_name


def _assert_owner(asset: dict, user: CurrentUser) -> None:
    if asset.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")


async def _get_book_for_user(book_id: Optional[str], user: CurrentUser) -> dict:
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found.")
    if book.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return book


# ── List all assets ───────────────────────────────────────────────────────────
@router.get("/assets", response_model=AssetListResponse)
async def list_assets(
    asset_type: Optional[str] = Query(None),
    book_id:    Optional[str] = Query(None),
    limit:      int           = Query(20, ge=1, le=100),
    offset:     int           = Query(0, ge=0),
    user:       CurrentUser   = Depends(get_current_user),
):
    filters = [("userId", "==", user.sub)]
    if asset_type:
        filters.append(("type", "==", asset_type))
    if book_id:
        filters.append(("bookId", "==", book_id))
    assets = await assets_repo.list(
        filters=filters, order_by="createdAt",
        order_direction="DESCENDING", limit=limit, offset=offset,
    )
    total = await assets_repo.count(filters=[("userId", "==", user.sub)])
    return AssetListResponse(items=[review.with_review("asset", expire_stuck(a)) for a in assets], total=total)


STUCK_MESSAGE = "La generación no terminó (el servicio de tareas no respondió). Elimínalo y vuelve a intentarlo."


def expire_stuck(asset: dict) -> dict:
    """A placeholder still "pending"/"generating" long after any job could run
    (worker down, task lost) is shown as an error, so the card stops spinning
    and can be deleted. Same cut-off as the AI job limit."""
    if asset.get("status") not in ("pending", "generating"):
        return asset
    last = asset.get("updatedAt") or asset.get("createdAt")
    if isinstance(last, datetime):
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last < now_utc() - jobs_repo.ACTIVE_JOB_STALE_AFTER:
            return {**asset, "status": "error", "error": asset.get("error") or STUCK_MESSAGE}
    return asset


# ── Get one ───────────────────────────────────────────────────────────────────
@router.get("/assets/{asset_id}", response_model=AssetOut)
async def get_asset(
    asset_id: str,
    user:     CurrentUser = Depends(get_current_user),
):
    asset = await assets_repo.get(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    _assert_owner(asset, user)
    return review.with_review("asset", expire_stuck(asset))


# ── Edit the generated text (RF-MKT-05) ───────────────────────────────────────
_HTML_TYPES = {"article", "newsletter", "one_pager", "whitepaper"}


def _edited_posts(stored: str, edits) -> str:
    try:
        posts = json.loads(stored or "[]")
    except ValueError:
        posts = None
    if not isinstance(posts, list):
        raise HTTPException(status_code=422, detail="Las publicaciones guardadas no tienen un formato editable.")
    by_platform = {str(p.get("platform", "")).lower(): p for p in posts if isinstance(p, dict)}
    for edit in edits:
        post = by_platform.get(edit.platform.lower())
        if post is None:
            raise HTTPException(status_code=422, detail=f"No hay un post de {edit.platform} en este asset.")
        text = edit.content.strip()
        if not text:
            raise HTTPException(status_code=422, detail=f"El post de {edit.platform} no puede quedar vacío.")
        post["content"] = text
        post["characterCount"] = len(text)
    return json.dumps(posts, ensure_ascii=False)


@router.put("/assets/{asset_id}/content", response_model=AssetOut)
async def update_asset_content(
    asset_id: str,
    body:     AssetContentUpdate,
    user:     CurrentUser = Depends(get_current_user),
):
    asset = await assets_repo.get(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    _assert_owner(asset, user)
    if asset.get("status") != "ready":
        raise HTTPException(status_code=409, detail="El asset todavía no está listo para editarse.")

    changes = {}
    if body.title is not None:
        changes["title"] = " ".join(body.title.split())
    if body.content is not None:
        if asset.get("type") not in _HTML_TYPES:
            raise HTTPException(status_code=422, detail="Este tipo de asset no se edita como documento.")
        if not body.content.strip():
            raise HTTPException(status_code=422, detail="El contenido no puede quedar vacío.")
        changes["content"] = body.content
    if body.posts is not None:
        if asset.get("type") != "social_post":
            raise HTTPException(status_code=422, detail="Solo los posts sociales se editan por plataforma.")
        changes["content"] = _edited_posts(asset.get("content") or "", body.posts)

    # Editing changes the content hash, so an earlier approval no longer applies (review.py).
    updated = await assets_repo.update(asset_id, {**changes, "editedAt": now_utc()})
    return review.with_review("asset", updated)


# ── Delete ────────────────────────────────────────────────────────────────────
@router.delete("/assets/{asset_id}", status_code=204)
async def delete_asset(
    asset_id: str,
    user:     CurrentUser = Depends(get_current_user),
):
    asset = await assets_repo.get(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    _assert_owner(asset, user)
    if asset.get("storagePath"):
        try:
            await storage_service.delete_file(asset["storagePath"])
        except Exception as exc:  # noqa: BLE001 — storage may not be configured
            logger.warning("Could not delete stored file %s: %s", asset["storagePath"], exc)
    await assets_repo.delete(asset_id)


# ── Download ──────────────────────────────────────────────────────────────────
@router.get("/assets/{asset_id}/download")
async def download_asset(
    asset_id:   str,
    user:       CurrentUser = Depends(get_current_user),
):
    """PDF of the asset, rendered from its stored content (no external storage
    needed). Legacy assets that only have a stored file are redirected to it."""
    asset = await assets_repo.get(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    _assert_owner(asset, user)
    if asset.get("status") != "ready":
        raise HTTPException(status_code=409, detail="El asset todavía no está listo.")
    if asset.get("content"):
        from app.routers.book_export import _safe_filename, render_pdf
        try:
            pdf = await run_in_threadpool(render_pdf, content_agents.asset_document_html(asset))
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"No se pudo generar el PDF: {exc}") from exc
        filename = _safe_filename(asset.get("title") or asset.get("type") or "asset")
        return StreamingResponse(
            io.BytesIO(pdf), media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}"},
        )
    if asset.get("storagePath"):
        url = await storage_service.get_signed_url(asset["storagePath"], expires_in=300)
        return RedirectResponse(url=url)
    raise HTTPException(status_code=404, detail="El asset no tiene contenido para descargar.")


async def _job_for_asset(job_type: str, user: CurrentUser, asset: dict, extra: Optional[dict] = None) -> dict:
    """Create the job of a just-created asset; if an AI limit blocks it (429),
    remove the asset so no placeholder stays "pending" forever."""
    try:
        return await jobs_repo.create_job(job_type, user.sub, {"assetId": asset["id"], **(extra or {})})
    except AIQuotaExceeded:
        await assets_repo.delete(asset["id"])
        raise


# ── RF-MKT-01: generate from a brief or a book ────────────────────────────────
async def _source_for(body_book_id: Optional[str], brief, user: CurrentUser) -> tuple[str, dict]:
    if brief:
        return content_agents.brief_context(brief.model_dump()), {"source": "brief", "brief": brief.model_dump()}
    book = await _get_book_for_user(body_book_id, user)
    chapters = await books_repo.get_chapters(body_book_id)
    if not any(not c.get("sourceChapterId") for c in chapters) and len(book.get("description") or "") < 20:
        raise HTTPException(status_code=422, detail="El libro no tiene capítulos ni descripción suficiente para usarlo como fuente.")
    return content_agents.book_context(book, chapters), {"source": "book", "bookId": body_book_id, "bookTitle": book.get("title")}


async def _enqueue_content_asset(asset_type: str, source_text: str, meta: dict, options: dict,
                                 user: CurrentUser, fallback_title: str) -> JobAccepted:
    await require_in_scope(source_text)
    asset = await assets_repo.create({
        "type": asset_type, "bookId": meta.get("bookId"), "userId": user.sub,
        "status": "pending", "title": fallback_title,
        "source": meta.get("source"), "brief": meta.get("brief"), "language": options["language"],
    })
    job = await _job_for_asset("content_asset_generation", user, asset, {"assetType": asset_type})
    await enqueue(task_generate_content_asset, job, job["id"], asset["id"], asset_type, source_text, options,
                  cleanup=lambda: assets_repo.update(asset["id"], {"status": "error", "error": "No se pudo iniciar la generación."}))
    return JobAccepted(job_id=job["id"])


_TYPE_LABEL = {"social_post": "Social Posts", **{k: a.label for k, a in content_agents.AGENTS.items()}}


@router.post("/assets/generate", response_model=JobAccepted, status_code=202)
async def generate_asset(
    body: GenerateAssetRequest,
    user: CurrentUser = Depends(get_current_user),
):
    source_text, meta = await _source_for(body.bookId, body.brief, user)
    subject = body.brief.topic if body.brief else meta.get("bookTitle", "")
    options = {"language": _language_name(body.language), "tone": body.tone, "platforms": body.platforms}
    return await _enqueue_content_asset(body.type, source_text, meta, options, user,
                                        f"{_TYPE_LABEL[body.type]} — {subject}"[:200])


# ── Generate one-pager (book) ─────────────────────────────────────────────────
@router.post("/books/{book_id}/assets/one-pager", response_model=JobAccepted, status_code=202)
async def generate_one_pager(
    book_id: str,
    body:    GenerateOnePagerRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    source_text, meta = await _source_for(book_id, None, user)
    options = {"language": _language_name(body.language), "tone": body.style}
    return await _enqueue_content_asset("one_pager", source_text, meta, options, user,
                                        f"One-Pager — {meta.get('bookTitle', '')}")


# ── Generate whitepaper (book) ────────────────────────────────────────────────
@router.post("/books/{book_id}/assets/whitepaper", response_model=JobAccepted, status_code=202)
async def generate_whitepaper(
    book_id: str,
    body:    GenerateWhitepaperRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    source_text, meta = await _source_for(book_id, None, user)
    options = {"language": _language_name(body.language), "tone": "professional"}
    return await _enqueue_content_asset("whitepaper", source_text, meta, options, user,
                                        f"Whitepaper — {meta.get('bookTitle', '')}")


# ── Generate social posts ─────────────────────────────────────────────────────
@router.post("/books/{book_id}/assets/social-posts", response_model=JobAccepted, status_code=202)
async def generate_social_posts(
    book_id: str,
    body:    GenerateSocialPostsRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user)
    chapter = None
    if body.chapterId:
        chapters = await books_repo.get_chapters(book_id)
        chapter = next((c for c in chapters if c["id"] == body.chapterId), None)
    await require_in_scope(subject(book, "title", "description", "keywords"), subject(chapter, "title", "description"))
    asset = await assets_repo.create({
        "type": "social_post", "bookId": book_id, "userId": user.sub,
        "status": "pending", "title": f"Social Posts — {book['title']}",
    })
    job = await _job_for_asset("social_posts_generation", user, asset)
    await enqueue(task_generate_social_posts, job, job["id"], asset["id"], book, chapter, body.model_dump(),
                  cleanup=lambda: assets_repo.update(asset["id"], {"status": "error", "error": "No se pudo iniciar la generación."}))
    return JobAccepted(job_id=job["id"])


# ── Generate infographic ──────────────────────────────────────────────────────
@router.post("/books/{book_id}/assets/infographic", response_model=JobAccepted, status_code=202)
async def generate_infographic(
    book_id: str,
    body:    GenerateInfographicRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user)
    await require_in_scope(subject(book, "title", "description", "keywords"))
    asset = await assets_repo.create({
        "type": "infographic", "bookId": book_id, "userId": user.sub,
        "status": "pending", "title": f"Infografía — {book['title']}",
    })
    job = await _job_for_asset("infographic_generation", user, asset)
    await enqueue(task_generate_infographic, job, job["id"], asset["id"], book, body.model_dump(),
                  cleanup=lambda: assets_repo.update(asset["id"], {"status": "error", "error": "No se pudo iniciar la generación."}))
    return JobAccepted(job_id=job["id"])
