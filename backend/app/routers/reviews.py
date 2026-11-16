"""Content review and approval workflow router (RF-MKT-05 + RF-MKT-10).

  GET  /reviews/me                    roles of the current user and the mode (individual / roles)
  GET  /reviews/queue?scope=todo|mine shared queue: what waits for me / what I sent
  GET  /reviews/{kind}/{id}?bookId=   one piece as a reviewer sees it, with the allowed actions
  POST /reviews/{kind}/{id}           body: {decision, note?, bookId? (chapters)}
                                      decision = submit | review | request_changes | approve | reject | reopen
  kind = chapter | asset | publication

Content stays private to its author; a reviewer / approver can read and act on
another user's piece only once it has been sent to review. The rules of the
workflow live in app/services/review.py; the `review_queue` collection is just
an index of the pieces waiting for someone (it self-heals on read).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.review import (
    QueueEntry, QueueResponse, ReviewerProfile, ReviewItem, ReviewKind, ReviewOut, ReviewRequest,
)
from app.services import review
from app.services.firestore_service import assets_repo, books_repo, publications_repo, review_queue_repo

router = APIRouter(prefix="/reviews", tags=["Reviews"])

QUEUE_LIMIT = 200


def _display_name(user: CurrentUser) -> str:
    return user.name or user.preferred_username or user.email or "Usuario"


def _actor(user: CurrentUser) -> review.Actor:
    return review.Actor.of(user.sub, _display_name(user), user.roles)


def _queue_key(kind: str, item_id: str, book_id: Optional[str]) -> str:
    return f"{kind}:{book_id}:{item_id}" if kind == ReviewKind.chapter.value else f"{kind}:{item_id}"


# ── Loading ───────────────────────────────────────────────────────────────────
async def _fetch(kind: str, item_id: str, book_id: Optional[str],
                 chapters_cache: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict], Optional[str], Dict]:
    """(document, owner id, context) without access checks; document None if missing."""
    if kind == ReviewKind.chapter.value:
        if not book_id:
            raise HTTPException(status_code=422, detail="bookId es obligatorio para revisar un capítulo.")
        cache = chapters_cache if chapters_cache is not None else {}
        if book_id not in cache:
            book = await books_repo.get(book_id)
            cache[book_id] = (book, await books_repo.get_chapters(book_id) if book else [])
        book, chapters = cache[book_id]
        if not book:
            return None, None, {}
        doc = next((c for c in chapters if c.get("id") == item_id), None)
        return doc, book.get("userId"), {"bookTitle": book.get("title")}
    repo = assets_repo if kind == ReviewKind.asset.value else publications_repo
    doc = await repo.get(item_id)
    return doc, (doc or {}).get("userId"), {}


async def _load(kind: ReviewKind, item_id: str, book_id: Optional[str],
                actor: review.Actor) -> Tuple[Dict[str, Any], Optional[str], Dict[str, Any]]:
    doc, owner_id, ctx = await _fetch(kind.value, item_id, book_id)
    if not doc:
        what = {"chapter": "Chapter", "asset": "Asset", "publication": "Publication"}[kind.value]
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if owner_id != actor.sub:
        submitted = review.status_of(kind.value, doc) != review.ReviewStatus.pending.value
        if not (actor.can_review_others and submitted):
            raise HTTPException(status_code=403, detail="Access denied.")
    return doc, owner_id, ctx


def _review_out(kind: str, doc: Dict[str, Any], actor: review.Actor, owner_id: Optional[str]) -> Dict[str, Any]:
    return {**review.effective(kind, doc), "actions": review.allowed_actions(kind, doc, actor, owner_id)}


def _title_and_detail(kind: str, doc: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    if kind == ReviewKind.chapter.value:
        return doc.get("title") or "Capítulo", ctx.get("bookTitle")
    if kind == ReviewKind.asset.value:
        return doc.get("title") or "Contenido", doc.get("type")
    return doc.get("title") or "Publicación", doc.get("channel")


async def _sync_queue(kind: str, item_id: str, book_id: Optional[str], owner_id: Optional[str],
                      doc: Dict[str, Any], ctx: Dict[str, Any], stored: Dict[str, Any]) -> None:
    key = _queue_key(kind, item_id, book_id)
    if stored["status"] not in review.QUEUE_STATUSES:
        await review_queue_repo.delete(key)
        return
    title, detail = _title_and_detail(kind, doc, ctx)
    await review_queue_repo.create({
        "kind":          kind,
        "itemId":        item_id,
        "bookId":        book_id if kind == ReviewKind.chapter.value else None,
        "ownerId":       owner_id,
        "ownerName":     stored.get("submittedByName"),
        "title":         title[:300],
        "detail":        (detail or None) and str(detail)[:300],
        "stage":         stored["status"],
        "submittedAt":   stored.get("submittedAt"),
        "lastActorName": stored.get("decidedByName"),
    }, doc_id=key)


# ── Endpoints ─────────────────────────────────────────────────────────────────
@router.get("/me", response_model=ReviewerProfile)
async def me(user: CurrentUser = Depends(get_current_user)):
    actor = _actor(user)
    return ReviewerProfile(mode="individual" if actor.individual else "roles",
                           roles=sorted(actor.roles), queueStatuses=actor.queue_statuses())


@router.get("/queue", response_model=QueueResponse)
async def queue(
    scope: Literal["todo", "mine"] = Query("todo"),
    user:  CurrentUser = Depends(get_current_user),
):
    actor = _actor(user)
    if scope == "mine":
        entries = await review_queue_repo.list(filters=[("ownerId", "==", actor.sub)], limit=QUEUE_LIMIT)
    else:
        entries = []
        for stage in actor.queue_statuses():
            entries += await review_queue_repo.list(filters=[("stage", "==", stage)], limit=QUEUE_LIMIT)
        entries = [e for e in entries if e.get("ownerId") != actor.sub]

    cache: Dict[str, Any] = {}
    items: List[QueueEntry] = []
    for e in entries[:QUEUE_LIMIT]:
        doc, _, ctx = await _fetch(e["kind"], e["itemId"], e.get("bookId"), cache)
        status = review.status_of(e["kind"], doc) if doc else None
        if doc is None or status is None or status != e.get("stage"):   # edited, withdrawn or deleted since: drop it
            await review_queue_repo.delete(e["id"])
            continue
        title, detail = _title_and_detail(e["kind"], doc, ctx)
        items.append(QueueEntry(
            kind=e["kind"], id=e["itemId"], bookId=e.get("bookId"), title=title, detail=detail,
            status=status, ownerName=e.get("ownerName"), isOwner=e.get("ownerId") == actor.sub,
            submittedAt=e.get("submittedAt"), updatedAt=e.get("updatedAt"),
            lastActorName=e.get("lastActorName"),
        ))
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    items.sort(key=lambda i: i.submittedAt or oldest, reverse=scope == "mine")
    return QueueResponse(items=items, total=len(items))


@router.get("/{kind}/{item_id}", response_model=ReviewItem)
async def get_item(
    kind:    ReviewKind,
    item_id: str,
    bookId:  Optional[str] = Query(None),
    user:    CurrentUser = Depends(get_current_user),
):
    actor = _actor(user)
    doc, owner_id, ctx = await _load(kind, item_id, bookId, actor)
    stored = doc.get("review") or {}
    return ReviewItem(
        kind=kind, id=item_id, bookId=bookId if kind == ReviewKind.chapter else None,
        bookTitle=ctx.get("bookTitle"), title=doc.get("title") or "", content=str(doc.get("content") or ""),
        channel=doc.get("channel"), subject=doc.get("subject"), preheader=doc.get("preheader"),
        type=doc.get("type"), mimeType=doc.get("mimeType"),
        ownerName=stored.get("submittedByName") or (_display_name(user) if owner_id == actor.sub else None),
        isOwner=owner_id == actor.sub, review=_review_out(kind.value, doc, actor, owner_id),
    )


@router.post("/{kind}/{item_id}", response_model=ReviewOut)
async def decide(
    kind:    ReviewKind,
    item_id: str,
    body:    ReviewRequest,
    user:    CurrentUser = Depends(get_current_user),
):
    actor = _actor(user)
    doc, owner_id, ctx = await _load(kind, item_id, body.bookId, actor)
    if (kind == ReviewKind.publication and doc.get("status") == "published"
            and body.decision != review.ReviewDecision.approve):
        raise HTTPException(status_code=409, detail="Una publicación ya publicada no se puede rechazar ni reabrir.")

    try:
        stored = review.decide(kind.value, doc, body.decision, body.note, actor.sub, actor.name,
                               roles=actor.roles, owner_id=owner_id)
    except review.ReviewPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if kind == ReviewKind.chapter:
        await books_repo.update_chapter(body.bookId or "", item_id, {"review": stored})   # bookId checked in _fetch
    elif kind == ReviewKind.asset:
        await assets_repo.update(item_id, {"review": stored})
    else:
        await publications_repo.update(item_id, {"review": stored})
    await _sync_queue(kind.value, item_id, body.bookId, owner_id, doc, ctx, stored)

    return _review_out(kind.value, {**doc, "review": stored}, actor, owner_id)
