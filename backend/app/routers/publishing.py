"""
Book translation router (RF-MKT-09).

  POST   /books/{book_id}/translate   — translate all (or selected) chapters

The publishing endpoints of the base code (POST /books/{id}/publish and
GET /books/{id}/publish/status) were removed on 22-oct-2026: they published
nothing (social channels only saved the book description as a draft). Multichannel
publishing is RF-MKT-08 → routers/publications.py.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.job import JobAccepted
from app.services.firestore_service import books_repo, jobs_repo
from app.services.domain_guard import require_in_scope, subject
from app.workers.tasks.content_tasks import task_translate_book

router = APIRouter(prefix="/books", tags=["Publishing"])


# ── Schemas ───────────────────────────────────────────────────────────────────

class TranslateRequest(BaseModel):
    targetLanguage: str = Field(
        ...,
        description="BCP-47 language code or plain name, e.g. 'es', 'French', 'pt-BR'.",
        examples=["Spanish"],
    )
    chapterIds: Optional[List[str]] = Field(
        None,
        description="Subset of chapter IDs to translate. Defaults to all chapters.",
    )
    adaptCulturalNuances: bool = Field(
        True,
        description="Adapt idioms and cultural references (true) vs. literal translation (false).",
    )
    saveAs: str = Field(
        "new_version",
        description="How to store the translation: 'new_version' appends a copy, 'overwrite' replaces content.",
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _assert_owner(book: dict, user_id: str) -> None:
    if book.get("userId") != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")


async def _get_book_for_user(book_id: str, user_id: str) -> dict:
    book = await books_repo.get(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found.")
    _assert_owner(book, user_id)
    return book


# ── Translate ─────────────────────────────────────────────────────────────────

@router.post("/{book_id}/translate", response_model=JobAccepted, status_code=202)
async def translate_book(
    book_id: str,
    body:    TranslateRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    """
    Schedule async translation of all (or selected) chapters to a target language.

    - saveAs='new_version'  → creates new chapter documents with a language suffix
    - saveAs='overwrite'    → replaces existing chapter content in-place
    """
    book = await _get_book_for_user(book_id, user.sub)

    chapters = await books_repo.get_chapters(book_id)
    if body.chapterIds:
        chapters = [c for c in chapters if c["id"] in body.chapterIds]
    else:
        # "Whole book" means the original chapters only — translating the
        # existing translations too would duplicate every chapter per language.
        chapters = [c for c in chapters if not c.get("sourceChapterId")]

    if not chapters:
        raise HTTPException(status_code=422, detail="No chapters available to translate.")

    active = await jobs_repo.find_active_job(user.sub, "book_translation", book_id)
    if active:
        if (active.get("metadata") or {}).get("targetLanguage") == body.targetLanguage:
            # Same translation already running → let the client poll that job.
            return JobAccepted(job_id=active["id"], status=active.get("status", "pending"),
                               message="Ya hay un trabajo en curso para este libro.")
        # Two translations of one book in parallel would race on chapter creation.
        raise HTTPException(
            status_code=409,
            detail="Ya hay una traducción en curso para este libro. Espera a que termine.",
        )

    await require_in_scope(subject(book, "title", "description", "keywords"))
    job = await jobs_repo.create_job(
        "book_translation",
        user.sub,
        {
            "bookId":         book_id,
            "targetLanguage": body.targetLanguage,
        },
    )

    await enqueue(task_translate_book, job, job["id"], book, chapters, body.model_dump())

    return JobAccepted(job_id=job["id"])
