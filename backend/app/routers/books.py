"""
Book Concepts router — full CRUD + chapter management + LLM generation.

Endpoints:
  GET    /books                               list (paginated + filtered)
  POST   /books                               create
  GET    /books/{id}                          get with chapters
  GET    /books/{id}/chapters                 list chapters only
  PUT    /books/{id}                          update
  DELETE /books/{id}                          delete (cascade)
  POST   /books/{id}/chapters/generate        async LLM chapter generation
  POST   /books/{id}/chapters                 add chapter manually
  PUT    /books/{id}/chapters/{cid}           update chapter
  PUT    /books/{id}/chapters/reorder         bulk reorder
  DELETE /books/{id}/chapters/{cid}           delete chapter
  POST   /books/{id}/content/generate         async full content generation
  POST   /books/{id}/chapters/{cid}/content/generate  single chapter regen
  POST   /books/{id}/chapters/{cid}/content/refine    refine (no save)
  PUT    /books/{id}/chapters/{cid}/content   save editor content
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.book import (
    BookCreate, BookListResponse, BookUpdate,
    ChapterContentSave, ChapterCreate, ChapterReorder, ChapterUpdate,
    GenerateChaptersRequest, GenerateContentRequest, RefineContentRequest,
)
from app.schemas.job import JobAccepted
from app.services import review
from app.services.domain_guard import require_in_scope, subject
from app.services.firestore_service import books_repo, jobs_repo
from app.workers.tasks.content_tasks import (
    task_generate_chapters,
    task_generate_all_content,
    task_generate_single_chapter,
    task_refine_chapter,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/books", tags=["Books"])


# ── Helpers ───────────────────────────────────────────────────────────────────
def _assert_owner(book: dict, user_id: str):
    if book.get("userId") != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")


async def _get_book_for_user(book_id: str, user_id: str) -> dict:
    try:
        book = await books_repo.get_or_404(book_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Book '{book_id}' not found.")
    _assert_owner(book, user_id)
    return book


def _has_content(chapter: dict) -> bool:
    return bool(chapter.get("contentAvailable") or (chapter.get("content") or "").strip())


async def _get_chapter_for_user(book_id: str, chapter_id: str, user_id: str) -> dict:
    await _get_book_for_user(book_id, user_id)  # verify ownership
    chapters = await books_repo.get_chapters(book_id)
    chapter = next((c for c in chapters if c["id"] == chapter_id), None)
    if not chapter:
        raise HTTPException(status_code=404, detail=f"Chapter '{chapter_id}' not found.")
    return chapter


# ─────────────────────────────────────────────────────────────────────────────
# Book CRUD
# ─────────────────────────────────────────────────────────────────────────────
@router.get("", response_model=BookListResponse)
async def list_books(
    page:   int            = Query(1,  ge=1),
    limit:  int            = Query(20, ge=1, le=100),
    status: Optional[str]  = Query(None),
    search: Optional[str]  = Query(None),
    sort:   str            = Query("updatedAt"),
    order:  str            = Query("desc"),
    user:   CurrentUser    = Depends(get_current_user),
):
    offset = (page - 1) * limit
    books = await books_repo.list_by_user(
        user_id=user.sub,
        status=status,
        search=search,
        limit=limit,
        offset=offset,
    )
    total = await books_repo.count(
        filters=[("userId", "==", user.sub)]
        + ([("status", "==", status)] if status else [])
    )
    return BookListResponse(data=books, total=total, page=page, limit=limit)


@router.post("", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_book(
    body: BookCreate,
    user: CurrentUser = Depends(get_current_user),
):
    book = await books_repo.create({
        "title":          body.title,
        "description":    body.description,
        "keywords":       body.keywords,
        "writingStyle":   body.writing_style or "professional",
        "contentType":    body.document_type,
        "targetAudience": body.target_audience,
        "chapterCount":   body.chapter_count,
        "status":         "draft",
        "userId":         user.sub,
    })
    return book


@router.get("/{book_id}", response_model=dict)
async def get_book(
    book_id: str,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user.sub)
    book["chapters"] = await books_repo.get_chapters(book_id)
    return book


@router.put("/{book_id}", response_model=dict)
async def update_book(
    book_id: str,
    body:    BookUpdate,
    user:    CurrentUser = Depends(get_current_user),
):
    await _get_book_for_user(book_id, user.sub)
    update_data = body.model_dump(exclude_none=True, by_alias=True)
    if not update_data:
        raise HTTPException(status_code=422, detail="No fields to update.")
    return await books_repo.update(book_id, update_data)


@router.delete("/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_book(
    book_id: str,
    user:    CurrentUser = Depends(get_current_user),
):
    await _get_book_for_user(book_id, user.sub)
    # Delete all chapters first
    chapters = await books_repo.get_chapters(book_id)
    for ch in chapters:
        await books_repo.delete_chapter(book_id, ch["id"])
    await books_repo.delete(book_id)


# ─────────────────────────────────────────────────────────────────────────────
# Chapter generation (async)
# ─────────────────────────────────────────────────────────────────────────────
@router.post("/{book_id}/chapters/generate", response_model=JobAccepted, status_code=202)
async def generate_chapters_endpoint(
    book_id: str,
    body:    GenerateChaptersRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user.sub)
    active = await jobs_repo.find_active_job(user.sub, "generate_chapters", book_id)
    if active:
        return JobAccepted(job_id=active["id"], status=active.get("status", "pending"),
                           message="Ya hay un trabajo en curso para este libro.")
    # A new outline replaces the current chapters. Never do that implicitly:
    # editing a book used to append a second set of chapters.
    existing = await books_repo.get_chapters(book_id)
    if existing and not body.replace:
        originals = sum(1 for c in existing if not c.get("sourceChapterId"))
        raise HTTPException(status_code=409, detail={
            "code": "CHAPTERS_EXIST",
            "message": f"El libro ya tiene {originals} capítulos. Confirma que quieres reemplazarlos.",
            "chapters": originals,
        })
    await require_in_scope(subject(book, "title", "description", "keywords"))
    job = await jobs_repo.create_job(
        job_type="generate_chapters",
        user_id=user.sub,
        metadata={"bookId": book_id, "chapterCount": body.chapter_count, "replace": body.replace},
    )
    # Enqueue Celery task (it clears the old chapters only once the new outline exists)
    await enqueue(task_generate_chapters, job, job["id"], book_id, book, body.chapter_count)
    return JobAccepted(job_id=job["id"])


# ─────────────────────────────────────────────────────────────────────────────
# Chapter CRUD
# ─────────────────────────────────────────────────────────────────────────────
@router.get("/{book_id}/chapters", response_model=list)
async def list_chapters(
    book_id: str,
    user:    CurrentUser = Depends(get_current_user),
):
    """Return the chapters for a book as a flat list (used by the frontend
    after chapter-generation jobs complete and by the chapter editor)."""
    await _get_book_for_user(book_id, user.sub)  # verify ownership
    return [review.with_review("chapter", c) for c in await books_repo.get_chapters(book_id)]


@router.post("/{book_id}/chapters", response_model=dict, status_code=201)
async def add_chapter(
    book_id: str,
    body:    ChapterCreate,
    user:    CurrentUser = Depends(get_current_user),
):
    await _get_book_for_user(book_id, user.sub)
    existing = await books_repo.get_chapters(book_id)
    order_index = len(existing)
    chapter = await books_repo.create_chapter(book_id, {
        "title":          body.title,
        "description":    body.description or "",
        "orderIndex":     order_index,
        "status":         "pending",
        "wordCount":      0,
        "contentAvailable": False,
    })
    return chapter


@router.put("/{book_id}/chapters/reorder", response_model=dict)
async def reorder_chapters(
    book_id: str,
    body:    ChapterReorder,
    user:    CurrentUser = Depends(get_current_user),
):
    await _get_book_for_user(book_id, user.sub)
    existing = await books_repo.get_chapters(book_id)
    existing_ids = {c["id"] for c in existing}
    incoming_ids = set(body.chapter_ids)

    if existing_ids != incoming_ids:
        raise HTTPException(
            status_code=400,
            detail={
                "code":    "INCOMPLETE_CHAPTER_LIST",
                "message": "chapterIds must include exactly all existing chapter IDs.",
            },
        )

    for index, chapter_id in enumerate(body.chapter_ids):
        await books_repo.update_chapter(book_id, chapter_id, {"orderIndex": index})

    chapters = await books_repo.get_chapters(book_id)
    return {"message": "Chapters reordered successfully", "chapters": chapters}


@router.put("/{book_id}/chapters/{chapter_id}", response_model=dict)
async def update_chapter(
    book_id:    str,
    chapter_id: str,
    body:       ChapterUpdate,
    user:       CurrentUser = Depends(get_current_user),
):
    await _get_chapter_for_user(book_id, chapter_id, user.sub)
    update_data = body.model_dump(exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=422, detail="No fields to update.")
    return await books_repo.update_chapter(book_id, chapter_id, update_data)


@router.delete("/{book_id}/chapters/{chapter_id}", status_code=204)
async def delete_chapter(
    book_id:    str,
    chapter_id: str,
    user:       CurrentUser = Depends(get_current_user),
):
    await _get_chapter_for_user(book_id, chapter_id, user.sub)
    # Cascade: translations / segment variants of this chapter would be orphans.
    derived = [c["id"] for c in await books_repo.get_chapters(book_id)
               if c.get("sourceChapterId") == chapter_id and c.get("id")]
    for cid in derived:
        await books_repo.delete_chapter(book_id, cid)
    await books_repo.delete_chapter(book_id, chapter_id)


# ─────────────────────────────────────────────────────────────────────────────
# Content generation
# ─────────────────────────────────────────────────────────────────────────────
@router.post("/{book_id}/content/generate", response_model=JobAccepted, status_code=202)
async def generate_all_content(
    book_id: str,
    body:    GenerateContentRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user.sub)
    # Only original chapters: translations / segment variants are derived from them
    # and must not be regenerated from scratch.
    chapters = [c for c in await books_repo.get_chapters(book_id) if not c.get("sourceChapterId")]
    if not chapters:
        raise HTTPException(status_code=409, detail={"code": "NO_CHAPTERS", "message": "No chapters found."})
    if body.only_missing:
        chapters = [c for c in chapters if not _has_content(c)]
        if not chapters:
            raise HTTPException(status_code=409, detail={
                "code": "NOTHING_TO_GENERATE",
                "message": "Todos los capítulos ya tienen contenido.",
            })

    active = await jobs_repo.find_active_job(user.sub, "generate_all_content", book_id)
    if active:
        return JobAccepted(job_id=active["id"], status=active.get("status", "pending"),
                           message="Ya hay un trabajo en curso para este libro.")

    await require_in_scope(subject(book, "title", "description", "keywords"))
    job = await jobs_repo.create_job(
        job_type="generate_all_content",
        user_id=user.sub,
        metadata={"bookId": book_id, "contentType": body.content_type, "style": body.style},
    )
    await enqueue(task_generate_all_content, job, job["id"], book_id, book, chapters, body.content_type, body.style)
    return JobAccepted(job_id=job["id"])


@router.post("/{book_id}/chapters/{chapter_id}/content/generate", response_model=JobAccepted, status_code=202)
async def generate_single_chapter_content(
    book_id:    str,
    chapter_id: str,
    body:       GenerateContentRequest,
    user:       CurrentUser = Depends(get_current_user),
):
    book    = await _get_book_for_user(book_id, user.sub)
    chapter = await _get_chapter_for_user(book_id, chapter_id, user.sub)

    await require_in_scope(subject(book, "title", "description", "keywords"), subject(chapter, "title", "description"))
    job = await jobs_repo.create_job(
        job_type="generate_single_chapter",
        user_id=user.sub,
        metadata={"bookId": book_id, "chapterId": chapter_id},
    )
    await enqueue(task_generate_single_chapter, job,
                  job["id"], book_id, book, chapter, body.content_type, body.style)
    # Same shape as every other async endpoint (frontend reads `job_id`).
    return JobAccepted(job_id=job["id"])


@router.post("/{book_id}/chapters/{chapter_id}/content/refine", response_model=JobAccepted, status_code=202)
async def refine_chapter_content(
    book_id:    str,
    chapter_id: str,
    body:       RefineContentRequest,
    user:       CurrentUser = Depends(get_current_user),
):
    """
    Async: enqueue the rewrite and return a job id. A full-chapter rewrite on
    the LLM can take well over a minute — doing it inline blocked the request
    and hit client timeouts. Poll GET /jobs/{id}; result.refinedContent holds
    the preview (not persisted).
    """
    import re

    chapter = await _get_chapter_for_user(book_id, chapter_id, user.sub)
    existing = body.current_content or chapter.get("content") or ""
    if not re.sub(r"<[^>]+>", "", existing).strip():
        raise HTTPException(status_code=400, detail="El capítulo no tiene contenido para refinar.")

    await require_in_scope(subject(chapter, "title"), body.instruction)
    job = await jobs_repo.create_job(
        job_type="refine_chapter",
        user_id=user.sub,
        metadata={"bookId": book_id, "chapterId": chapter_id, "instruction": body.instruction},
    )
    await enqueue(task_refine_chapter, job, job["id"], existing, body.instruction)
    return JobAccepted(job_id=job["id"])


@router.put("/{book_id}/chapters/{chapter_id}/content", response_model=dict)
async def save_chapter_content(
    book_id:    str,
    chapter_id: str,
    body:       ChapterContentSave,
    user:       CurrentUser = Depends(get_current_user),
):
    await _get_chapter_for_user(book_id, chapter_id, user.sub)

    # Simple word count (strip HTML tags)
    import re
    text = re.sub(r"<[^>]+>", " ", body.content)
    word_count = len(text.split())

    updated = await books_repo.update_chapter(book_id, chapter_id, {
        "content":          body.content,
        "format":           body.format,
        "wordCount":        word_count,
        "status":           "edited",
        "contentAvailable": True,
    })
    try:  # the chapter is saved; the book status is a best-effort follow-up
        await books_repo.mark_generated_if_complete(book_id)
    except Exception:
        logger.warning("Could not refresh status of book %s", book_id, exc_info=True)
    return review.with_review("chapter", updated)
