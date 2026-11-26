"""
Personalization router — RF-MKT-02 "Personalización por segmento".

  POST /books/{book_id}/personalize
      Adapt existing chapters to one or more buyer segments (industry, company
      size, buyer-persona role). One variant per chapter x segment, generated
      by ADAPTING the existing content, not rewriting it from scratch.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.routers.books import _get_book_for_user
from app.schemas.job import JobAccepted
from app.schemas.personalization import PersonalizeRequest
from app.services.firestore_service import books_repo, jobs_repo
from app.services.domain_guard import require_in_scope, subject
from app.services.segments import normalize_segment, segment_key, segment_label
from app.workers.tasks.content_tasks import task_personalize_content

router = APIRouter(prefix="/books", tags=["Personalization"])

JOB_TYPE = "book_personalization"


@router.post("/{book_id}/personalize", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
async def personalize_book(
    book_id: str,
    body:    PersonalizeRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    book = await _get_book_for_user(book_id, user.sub)

    chapters = await books_repo.get_chapters(book_id)
    if body.chapterIds:
        chapters = [c for c in chapters if c["id"] in body.chapterIds]
    else:
        # Whole book = the original chapters (not translations or other variants).
        chapters = [c for c in chapters if not c.get("sourceChapterId")]
    chapters = [c for c in chapters if (c.get("content") or "").strip()]
    if not chapters:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No hay capítulos con contenido para personalizar. Genera el contenido primero.",
        )

    segments = [normalize_segment(s.model_dump()) for s in body.segments]
    segment_keys = sorted(segment_key(s) for s in segments)
    chapter_ids = sorted(c["id"] for c in chapters)

    active = await jobs_repo.find_active_job(user.sub, JOB_TYPE, book_id)
    if active:
        meta = active.get("metadata") or {}
        if sorted(meta.get("segmentKeys") or []) == segment_keys and sorted(meta.get("chapterIds") or []) == chapter_ids:
            # Same request already running → let the client poll that job.
            return JobAccepted(job_id=active["id"], status=active.get("status", "pending"),
                               message="Ya hay un trabajo en curso para este libro.")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya hay una personalización en curso para este libro. Espera a que termine.",
        )

    await require_in_scope(subject(book, "title", "description", "keywords"))
    job = await jobs_repo.create_job(
        JOB_TYPE,
        user.sub,
        {
            "bookId":      book_id,
            "segmentKeys": segment_keys,
            "segments":    [segment_label(s) for s in segments],
            "chapterIds":  chapter_ids,
        },
    )
    await enqueue(task_personalize_content, job, job["id"], book, chapters, segments)
    return JobAccepted(job_id=job["id"])
