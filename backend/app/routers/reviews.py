"""Content review router (RF-MKT-05) — approve / reject generated content before publishing.

  POST /reviews/{kind}/{id}    kind = chapter | asset | publication
                               body: {decision: approve|reject|reopen, note?, bookId? (chapters)}

The current review of each piece is also returned, derived, by the endpoints
that read it (chapters list, assets, publications) under `review`.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.review import ReviewKind, ReviewOut, ReviewRequest
from app.services import review
from app.services.firestore_service import assets_repo, books_repo, publications_repo

router = APIRouter(prefix="/reviews", tags=["Reviews"])


def _owned(doc: Optional[Dict[str, Any]], user: CurrentUser, what: str) -> Dict[str, Any]:
    if not doc:
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


def _display_name(user: CurrentUser) -> str:
    return user.name or user.preferred_username or user.email or "Usuario"


@router.post("/{kind}/{item_id}", response_model=ReviewOut)
async def decide(
    kind:    ReviewKind,
    item_id: str,
    body:    ReviewRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    if kind == ReviewKind.chapter:
        if not body.bookId:
            raise HTTPException(status_code=422, detail="bookId es obligatorio para revisar un capítulo.")
        _owned(await books_repo.get(body.bookId), user, "Book")
        chapters = await books_repo.get_chapters(body.bookId)
        doc = next((c for c in chapters if c.get("id") == item_id), None)
        if not doc:
            raise HTTPException(status_code=404, detail="Chapter not found.")
    elif kind == ReviewKind.asset:
        doc = _owned(await assets_repo.get(item_id), user, "Asset")
    else:
        doc = _owned(await publications_repo.get(item_id), user, "Publication")
        if doc.get("status") == "published" and body.decision != "approve":
            raise HTTPException(status_code=409, detail="Una publicación ya publicada no se puede rechazar ni reabrir.")

    try:
        stored = review.decide(kind.value, doc, body.decision, body.note, user.sub, _display_name(user))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if kind == ReviewKind.chapter:
        await books_repo.update_chapter(body.bookId, item_id, {"review": stored})
    elif kind == ReviewKind.asset:
        await assets_repo.update(item_id, {"review": stored})
    else:
        await publications_repo.update(item_id, {"review": stored})

    return review.effective(kind.value, {**doc, "review": stored})
