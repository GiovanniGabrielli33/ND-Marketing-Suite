"""Publications router (RF-MKT-08) — prepare, schedule and record multichannel publishing.

  GET    /publications                 list (filter by status / channel / campaign / book)
  POST   /publications                 create a publication for one channel
  GET    /publications/{id}            get
  PUT    /publications/{id}            partial update; scheduledAt schedules / unschedules
  DELETE /publications/{id}            delete (the source content is untouched)
  POST   /publications/{id}/publish    record it as published (manual export or integration)
  POST   /publications/{id}/adapt      write the channel version with AI (async job)
  GET    /publications/{id}/export     download it for manual publishing (txt / md / html / eml)

Datetimes are stored as UTC `datetime` (Firestore timestamps), so ordering by
date works regardless of the client's timezone.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.job import JobAccepted
from app.schemas.publication import (
    CHANNEL_LIMITS, MAX_HISTORY,
    AdaptRequest, MarkPublished, PublicationChannel, PublicationCreate, PublicationListResponse,
    PublicationOut, PublicationSource, PublicationStatus, PublicationUpdate, SourceType,
    _check_content,
)
from app.services import channel_adapter, content_agents, publication_export, review
from app.services.domain_guard import require_in_scope
from app.services.firestore_service import (
    assets_repo, books_repo, campaigns_repo, jobs_repo, now_utc, publications_repo,
)
from app.workers.tasks.publication_tasks import task_adapt_publication

router = APIRouter(prefix="/publications", tags=["Publications"])

# Tolerance for client clocks slightly ahead of the server when recording publishedAt.
_CLOCK_SKEW = timedelta(minutes=5)


# ── Helpers ───────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    return value.astimezone(timezone.utc) if value else None


def _as_utc(value: Any) -> Optional[datetime]:
    """Stored timestamps may come back as datetime (Firestore) or ISO strings."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _event(action: str, note: Optional[str] = None) -> Dict[str, Any]:
    return {"at": _now(), "action": action, "note": note}


def _append(history: Optional[List[Dict[str, Any]]], *events: Dict[str, Any]) -> List[Dict[str, Any]]:
    return (list(history or []) + list(events))[-MAX_HISTORY:]


def _with_derived(doc: Dict[str, Any]) -> Dict[str, Any]:
    channel = PublicationChannel(doc["channel"])
    return {
        **doc,
        "review":         review.effective("publication", doc),
        "characterCount": len(doc.get("content") or ""),
        "characterLimit": CHANNEL_LIMITS[channel],
    }


def _future_or_422(when: datetime) -> datetime:
    if when <= _now():
        raise HTTPException(status_code=422, detail="scheduledAt must be in the future.")
    return _utc(when) or when


def _owned(doc: Optional[Dict[str, Any]], user: CurrentUser, what: str) -> Dict[str, Any]:
    if not doc:
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


async def _get_publication_for_user(publication_id: str, user: CurrentUser) -> Dict[str, Any]:
    return _owned(await publications_repo.get(publication_id), user, "Publication")


async def _resolve_source(source: PublicationSource, user: CurrentUser) -> Dict[str, Any]:
    """Check the source content exists and is the user's; return it with a title snapshot."""
    if source.type == SourceType.book:
        book = _owned(await books_repo.get(source.refId), user, "Book")
        return {"type": "book", "refId": source.refId, "bookId": source.refId,
                "title": (book.get("title") or "").strip()}

    if source.type == SourceType.chapter:
        _owned(await books_repo.get(source.bookId), user, "Book")
        chapters = await books_repo.get_chapters(source.bookId)
        chapter = next((c for c in chapters if c.get("id") == source.refId), None)
        if not chapter:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return {"type": "chapter", "refId": source.refId, "bookId": source.bookId,
                "title": (chapter.get("title") or "").strip()}

    asset = _owned(await assets_repo.get(source.refId), user, "Asset")
    return {"type": "asset", "refId": source.refId, "bookId": asset.get("bookId"),
            "title": (asset.get("title") or "").strip()}


async def _check_campaign(campaign_id: str, item_id: Optional[str], user: CurrentUser) -> None:
    campaign = _owned(await campaigns_repo.get(campaign_id), user, "Campaign")
    if item_id and not any(i.get("id") == item_id for i in campaign.get("items") or []):
        raise HTTPException(status_code=404, detail="Campaign item not found.")


def _sort_key(doc: Dict[str, Any]) -> datetime:
    """Most relevant date first: when it goes out, when it went out, or last edit."""
    for field in ("scheduledAt", "publishedAt", "updatedAt", "createdAt"):
        value = _as_utc(doc.get(field))
        if value:
            return value
    return datetime.min.replace(tzinfo=timezone.utc)


# ── List ──────────────────────────────────────────────────────────────────────
@router.get("", response_model=PublicationListResponse)
async def list_publications(
    status:     Optional[PublicationStatus]  = Query(None),
    channel:    Optional[PublicationChannel] = Query(None),
    campaignId: Optional[str]                = Query(None),
    bookId:     Optional[str]                = Query(None),
    limit:      int                          = Query(20, ge=1, le=100),
    offset:     int                          = Query(0, ge=0),
    user:       CurrentUser                  = Depends(get_current_user),
):
    # Only the owner filter goes to Firestore (no composite index needed);
    # a user has tens of publications, so the rest is filtered here.
    docs = await publications_repo.list(filters=[("userId", "==", user.sub)], limit=1000)
    if status:
        docs = [d for d in docs if d.get("status") == status.value]
    if channel:
        docs = [d for d in docs if d.get("channel") == channel.value]
    if campaignId:
        docs = [d for d in docs if d.get("campaignId") == campaignId]
    if bookId:
        docs = [d for d in docs if (d.get("source") or {}).get("bookId") == bookId]
    docs.sort(key=_sort_key, reverse=True)
    page = docs[offset: offset + limit]
    return PublicationListResponse(items=[_with_derived(d) for d in page], total=len(docs))


# ── Create ────────────────────────────────────────────────────────────────────
@router.post("", response_model=PublicationOut, status_code=201)
async def create_publication(
    body: PublicationCreate,
    user: CurrentUser = Depends(get_current_user),
):
    source = await _resolve_source(body.source, user)
    if body.campaignId:
        await _check_campaign(body.campaignId, body.campaignItemId, user)

    scheduled_at = _future_or_422(body.scheduledAt) if body.scheduledAt else None
    history = [_event("created")]
    if scheduled_at:
        history.append(_event("scheduled", scheduled_at.isoformat()))

    created = await publications_repo.create({
        "userId":         user.sub,
        "source":         source,
        "channel":        body.channel.value,
        "title":          body.title or source["title"],
        "content":        body.content,
        "subject":        body.subject,
        "preheader":      body.preheader,
        "status":         (PublicationStatus.scheduled if scheduled_at else PublicationStatus.draft).value,
        "approvalStatus": "not_required",
        "scheduledAt":    scheduled_at,
        "publishedAt":    None,
        "externalUrl":    None,
        "error":          None,
        "campaignId":     body.campaignId,
        "campaignItemId": body.campaignItemId,
        "history":        history,
    })
    return _with_derived(created)


# ── Get one ───────────────────────────────────────────────────────────────────
@router.get("/{publication_id}", response_model=PublicationOut)
async def get_publication(
    publication_id: str,
    user:           CurrentUser = Depends(get_current_user),
):
    return _with_derived(await _get_publication_for_user(publication_id, user))


# ── Update ────────────────────────────────────────────────────────────────────
@router.put("/{publication_id}", response_model=PublicationOut)
async def update_publication(
    publication_id: str,
    body:           PublicationUpdate,
    user:           CurrentUser = Depends(get_current_user),
):
    current = await _get_publication_for_user(publication_id, user)
    if current.get("status") == PublicationStatus.published.value:
        raise HTTPException(status_code=409, detail="A published publication cannot be edited.")

    sent = body.model_fields_set
    changes: Dict[str, Any] = {}
    for field in ("title", "content", "subject", "preheader"):
        if field in sent:
            changes[field] = getattr(body, field) if field != "content" else (body.content or "")
    if "channel" in sent and body.channel is not None:
        changes["channel"] = body.channel.value

    # Content must fit the channel it will end up in (either may have changed).
    try:
        _check_content(
            PublicationChannel(changes.get("channel", current["channel"])),
            changes.get("content", current.get("content") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    events = []
    if "scheduledAt" in sent:
        if body.scheduledAt is None:
            changes.update(scheduledAt=None, status=PublicationStatus.draft.value)
            events.append(_event("unscheduled"))
        else:
            when = _future_or_422(body.scheduledAt)
            changes.update(scheduledAt=when, status=PublicationStatus.scheduled.value)
            events.append(_event("scheduled", when.isoformat()))
    elif current.get("status") == PublicationStatus.failed.value and changes:
        # Editing a failed publication puts it back in the queue it came from.
        restored = PublicationStatus.scheduled if current.get("scheduledAt") else PublicationStatus.draft
        changes.update(status=restored.value, error=None)

    if not changes:
        return _with_derived(current)
    content_fields = sorted(set(changes) - {"scheduledAt", "status", "error"})
    if content_fields:
        events.insert(0, _event("updated", ", ".join(content_fields)))
    changes["history"] = _append(current.get("history"), *events)
    return _with_derived(await publications_repo.update(publication_id, changes))


# ── Delete ────────────────────────────────────────────────────────────────────
@router.delete("/{publication_id}", status_code=204)
async def delete_publication(
    publication_id: str,
    user:           CurrentUser = Depends(get_current_user),
):
    await _get_publication_for_user(publication_id, user)
    await publications_repo.delete(publication_id)


# ── Record as published ───────────────────────────────────────────────────────
@router.post("/{publication_id}/publish", response_model=PublicationOut)
async def mark_published(
    publication_id: str,
    body:           MarkPublished,
    user:           CurrentUser = Depends(get_current_user),
):
    current = await _get_publication_for_user(publication_id, user)
    if current.get("status") == PublicationStatus.published.value:
        raise HTTPException(status_code=409, detail="This publication is already published.")
    if not (current.get("content") or "").strip():
        raise HTTPException(status_code=422, detail="Cannot publish empty content.")
    if current.get("channel") == PublicationChannel.email.value and not current.get("subject"):
        raise HTTPException(status_code=422, detail="An email needs a subject before publishing.")
    if not review.is_approved("publication", current):
        raise HTTPException(status_code=409, detail="Aprueba el contenido antes de publicarlo.")

    published_at = _utc(body.publishedAt) or _now()
    if published_at > _now() + _CLOCK_SKEW:
        raise HTTPException(status_code=422, detail="publishedAt cannot be in the future.")
    url = str(body.externalUrl) if body.externalUrl else None
    note = body.note or url
    return _with_derived(await publications_repo.update(publication_id, {
        "status":      PublicationStatus.published.value,
        "publishedAt": published_at,
        "externalUrl": url,
        "error":       None,
        "history":     _append(current.get("history"), _event("published", note)),
    }))


# ── Adapt to the channel with AI ──────────────────────────────────────────────
async def _source_text(publication: Dict[str, Any], user: CurrentUser) -> str:
    """Rebuild the source context from the live content (it may have been edited)."""
    src = publication.get("source") or {}
    kind, ref_id = src.get("type"), src.get("refId")
    if kind == SourceType.asset.value:
        asset = _owned(await assets_repo.get(ref_id), user, "Asset")
        return channel_adapter.asset_source(asset, publication["channel"])

    book_id = src.get("bookId") or ref_id
    book = _owned(await books_repo.get(book_id), user, "Book")
    chapters = await books_repo.get_chapters(book_id)
    if kind == SourceType.chapter.value:
        chapter = next((c for c in chapters if c.get("id") == ref_id), None)
        if not chapter:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return channel_adapter.chapter_source(book, chapter)
    return channel_adapter.book_source(book, chapters)


async def _active_adapt_job(publication: Dict[str, Any]) -> Optional[str]:
    """Re-clicking "Generate" must not queue a second job for the same publication."""
    job_id = publication.get("adaptJobId")
    if not job_id:
        return None
    job = await jobs_repo.get(job_id)
    if not job or job.get("status") not in ("pending", "processing"):
        return None
    last = _as_utc(job.get("updatedAt") or job.get("createdAt"))
    if last and last < now_utc() - jobs_repo.ACTIVE_JOB_STALE_AFTER:
        return None
    return job_id


@router.post("/{publication_id}/adapt", response_model=JobAccepted, status_code=202)
async def adapt_publication(
    publication_id: str,
    body:           AdaptRequest,
    user:           CurrentUser = Depends(get_current_user),
):
    publication = await _get_publication_for_user(publication_id, user)
    if publication.get("status") == PublicationStatus.published.value:
        raise HTTPException(status_code=409, detail="A published publication cannot be regenerated.")

    running = await _active_adapt_job(publication)
    if running:
        return JobAccepted(job_id=running)

    source = await _source_text(publication, user)
    if not channel_adapter.has_enough_source(source):
        raise HTTPException(
            status_code=422,
            detail="La fuente no tiene contenido suficiente para generar la publicación.",
        )

    await require_in_scope(source, body.instructions)
    options = {
        "language":     content_agents.language_name(body.language),
        "tone":         body.tone,
        "instructions": (body.instructions or "").strip() or None,
    }
    job = await jobs_repo.create_job("publication_adapt", user.sub, {
        "publicationId": publication_id,
        "channel":       publication["channel"],
    })
    await publications_repo.update(publication_id, {"adaptJobId": job["id"]})
    await enqueue(task_adapt_publication, job, job["id"], publication_id, source, options)
    return JobAccepted(job_id=job["id"])


# ── Export for manual publishing ──────────────────────────────────────────────
@router.get("/{publication_id}/export")
async def export_publication(
    publication_id: str,
    fmt:            str         = Query("txt", alias="format", pattern="^(txt|md|html|eml)$"),
    user:           CurrentUser = Depends(get_current_user),
):
    """Download the publication to paste or upload it by hand (RF-MKT-08:
    "...o exportarlo para publicación manual"). `eml` = email draft, email only."""
    publication = await _get_publication_for_user(publication_id, user)
    if not (publication.get("content") or "").strip():
        raise HTTPException(status_code=422, detail="La publicación no tiene contenido para exportar.")
    try:
        body = publication_export.export(publication, fmt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    name = publication_export.filename(publication, fmt)
    return Response(
        content=body,
        media_type=publication_export.MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
