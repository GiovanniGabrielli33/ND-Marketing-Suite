"""Campaigns router (RF-MKT-12) — plan campaigns: objectives, schedule and content.

  GET    /campaigns                                list (filter by status / search)
  POST   /campaigns                                create
  GET    /campaigns/{id}                           get
  PUT    /campaigns/{id}                           partial update (lists replace)
  DELETE /campaigns/{id}                           delete (content itself is untouched)
  POST   /campaigns/{id}/items                     associate a book / chapter / asset
  DELETE /campaigns/{id}/items/{item_id}           remove an association
  PATCH  /campaigns/{id}/milestones/{milestone_id} mark a milestone done / not done

RF-MKT-11: an objective whose metric is a counter the analytics measure
("Leads", "Impresiones", "Clics"…) gets its `currentValue` from the figures of
the campaign's published pieces, once at least one of them has been measured
(`autoTracked: true`). Ratios ("Tasa de interacción") stay manual.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.campaign import (
    MAX_ITEMS,
    CampaignCreate, CampaignItemCreate, CampaignItemType, CampaignListResponse,
    CampaignMilestone, CampaignOut, CampaignUpdate, MilestoneToggle, _check_window,
)
from app.services import analytics
from app.services.firestore_service import (
    assets_repo, books_repo, campaigns_repo, new_id, publications_repo,
)

router = APIRouter(prefix="/campaigns", tags=["Campaigns"])

# Fields that cannot be cleared with an explicit null (dates and description can).
_NOT_NULLABLE = ("name", "status", "channels", "objectives", "milestones")


# ── Helpers ───────────────────────────────────────────────────────────────────
def _with_progress(doc: Dict[str, Any], performance: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Add derived read-only fields (progress, item count, tracked objectives) to a stored campaign."""
    milestones = doc.get("milestones") or []
    done = sum(1 for m in milestones if m.get("done"))
    return {
        **doc,
        "objectives": analytics.track_objectives(doc.get("objectives") or [], performance),
        "milestoneProgress": (done / len(milestones)) if milestones else 0.0,
        "itemCount": len(doc.get("items") or []),
    }


async def _performance(user: CurrentUser) -> Dict[str, Dict[str, Any]]:
    """Analytics totals of the user's published pieces, by campaign (RF-MKT-11).

    Best-effort: the campaign pages must keep working if this read fails, so an
    error only means the objectives keep their manual values.
    """
    try:
        pubs = await publications_repo.list(filters=[("userId", "==", user.sub)], limit=1000)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("campaign analytics lookup failed; objectives stay manual")
        return {}
    by_campaign: Dict[str, List[Dict[str, Any]]] = {}
    for p in analytics.filter_publications(pubs):
        if p.get("campaignId"):
            by_campaign.setdefault(p["campaignId"], []).append(p)
    return {cid: analytics.totals(items) for cid, items in by_campaign.items()}


async def _present(doc: Dict[str, Any], user: CurrentUser) -> Dict[str, Any]:
    return _with_progress(doc, (await _performance(user)).get(doc.get("id")))


def _stamp_ids(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Give every objective / milestone an id (clients send them without one)."""
    return [{**e, "id": e.get("id") or new_id()} for e in entries]


async def _get_campaign_for_user(campaign_id: str, user: CurrentUser) -> Dict[str, Any]:
    campaign = await campaigns_repo.get(campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if campaign.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return campaign


def _validate_window(start, end, milestone_dicts: List[Dict[str, Any]]) -> None:
    """Run the same coherence rules as the create schema on merged data → 422."""
    try:
        _check_window(start, end, [CampaignMilestone.model_validate(m) for m in milestone_dicts])
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _as_date(value) -> Optional[date]:
    """Stored dates are ISO strings; tolerate datetime/date too."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _sort_key(doc: Dict[str, Any]) -> datetime:
    ts = doc.get("updatedAt") or doc.get("createdAt")
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


async def _resolve_item(body: CampaignItemCreate, user: CurrentUser) -> Dict[str, Any]:
    """
    Check that the referenced content exists and belongs to the user, and return
    the item fields to store (title is a snapshot so the campaign still reads
    well if the source is later deleted).
    """
    if body.type == CampaignItemType.book:
        book = await books_repo.get(body.refId)
        if not book:
            raise HTTPException(status_code=404, detail="Book not found.")
        if book.get("userId") != user.sub:
            raise HTTPException(status_code=403, detail="Access denied.")
        return {"bookId": body.refId, "title": book.get("title", "")}

    if body.type == CampaignItemType.chapter:
        book = await books_repo.get(body.bookId)
        if not book:
            raise HTTPException(status_code=404, detail="Book not found.")
        if book.get("userId") != user.sub:
            raise HTTPException(status_code=403, detail="Access denied.")
        chapters = await books_repo.get_chapters(body.bookId)
        chapter = next((c for c in chapters if c.get("id") == body.refId), None)
        if not chapter:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return {"bookId": body.bookId, "title": chapter.get("title", "")}

    asset = await assets_repo.get(body.refId)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found.")
    if asset.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return {"bookId": asset.get("bookId"), "title": asset.get("title", "")}


# ── List ──────────────────────────────────────────────────────────────────────
@router.get("", response_model=CampaignListResponse)
async def list_campaigns(
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit:  int           = Query(20, ge=1, le=100),
    offset: int           = Query(0, ge=0),
    user:   CurrentUser   = Depends(get_current_user),
):
    # Equality-only filters (no composite index needed); ordering and paging are
    # done here — a user has a handful of campaigns, not thousands.
    filters = [("userId", "==", user.sub)]
    if status:
        filters.append(("status", "==", status))
    docs = await campaigns_repo.list(filters=filters, limit=500)

    if search:
        s = search.lower()
        docs = [
            d for d in docs
            if s in d.get("name", "").lower() or s in (d.get("description") or "").lower()
        ]
    docs.sort(key=_sort_key, reverse=True)
    page = docs[offset: offset + limit]
    performance = await _performance(user) if page else {}
    return CampaignListResponse(
        items=[_with_progress(d, performance.get(d.get("id"))) for d in page], total=len(docs),
    )


# ── Create ────────────────────────────────────────────────────────────────────
@router.post("", response_model=CampaignOut, status_code=201)
async def create_campaign(
    body: CampaignCreate,
    user: CurrentUser = Depends(get_current_user),
):
    data = body.model_dump(mode="json")
    data["objectives"] = _stamp_ids(data["objectives"])
    data["milestones"] = _stamp_ids(data["milestones"])
    data["items"] = []
    data["userId"] = user.sub
    created = await campaigns_repo.create(data)
    return await _present(created, user)


# ── Get one ───────────────────────────────────────────────────────────────────
@router.get("/{campaign_id}", response_model=CampaignOut)
async def get_campaign(
    campaign_id: str,
    user:        CurrentUser = Depends(get_current_user),
):
    return await _present(await _get_campaign_for_user(campaign_id, user), user)


# ── Update ────────────────────────────────────────────────────────────────────
@router.put("/{campaign_id}", response_model=CampaignOut)
async def update_campaign(
    campaign_id: str,
    body:        CampaignUpdate,
    user:        CurrentUser = Depends(get_current_user),
):
    current = await _get_campaign_for_user(campaign_id, user)

    changes = body.model_dump(mode="json", exclude_unset=True)
    for key in _NOT_NULLABLE:
        if key in changes and changes[key] is None:
            del changes[key]
    if "objectives" in changes:
        changes["objectives"] = _stamp_ids(changes["objectives"])
    if "milestones" in changes:
        changes["milestones"] = _stamp_ids(changes["milestones"])

    # Validate dates against the *merged* document, not just what was sent.
    merged = {**current, **changes}
    _validate_window(
        body.startDate if "startDate" in body.model_fields_set else _as_date(current.get("startDate")),
        body.endDate if "endDate" in body.model_fields_set else _as_date(current.get("endDate")),
        merged.get("milestones") or [],
    )

    if not changes:
        return await _present(current, user)
    return await _present(await campaigns_repo.update(campaign_id, changes), user)


# ── Delete ────────────────────────────────────────────────────────────────────
@router.delete("/{campaign_id}", status_code=204)
async def delete_campaign(
    campaign_id: str,
    user:        CurrentUser = Depends(get_current_user),
):
    await _get_campaign_for_user(campaign_id, user)
    await campaigns_repo.delete(campaign_id)


# ── Associated content ────────────────────────────────────────────────────────
@router.post("/{campaign_id}/items", response_model=CampaignOut, status_code=201)
async def add_campaign_item(
    campaign_id: str,
    body:        CampaignItemCreate,
    user:        CurrentUser = Depends(get_current_user),
):
    campaign = await _get_campaign_for_user(campaign_id, user)
    items = list(campaign.get("items") or [])

    if any(i.get("type") == body.type.value and i.get("refId") == body.refId for i in items):
        raise HTTPException(status_code=409, detail="This content is already in the campaign.")
    if len(items) >= MAX_ITEMS:
        raise HTTPException(status_code=409, detail=f"A campaign can have at most {MAX_ITEMS} items.")

    if body.scheduledDate:
        start, end = _as_date(campaign.get("startDate")), _as_date(campaign.get("endDate"))
        if (start and body.scheduledDate < start) or (end and body.scheduledDate > end):
            raise HTTPException(
                status_code=422,
                detail="scheduledDate is outside the campaign dates.",
            )

    resolved = await _resolve_item(body, user)
    items.append({
        "id": new_id(),
        "type": body.type.value,
        "refId": body.refId,
        "channel": body.channel,
        "scheduledDate": body.scheduledDate.isoformat() if body.scheduledDate else None,
        **resolved,
    })
    return await _present(await campaigns_repo.update(campaign_id, {"items": items}), user)


@router.delete("/{campaign_id}/items/{item_id}", response_model=CampaignOut)
async def remove_campaign_item(
    campaign_id: str,
    item_id:     str,
    user:        CurrentUser = Depends(get_current_user),
):
    campaign = await _get_campaign_for_user(campaign_id, user)
    items = campaign.get("items") or []
    remaining = [i for i in items if i.get("id") != item_id]
    if len(remaining) == len(items):
        raise HTTPException(status_code=404, detail="Item not found in this campaign.")
    return await _present(await campaigns_repo.update(campaign_id, {"items": remaining}), user)


# ── Milestones ────────────────────────────────────────────────────────────────
@router.patch("/{campaign_id}/milestones/{milestone_id}", response_model=CampaignOut)
async def toggle_milestone(
    campaign_id:  str,
    milestone_id: str,
    body:         MilestoneToggle,
    user:         CurrentUser = Depends(get_current_user),
):
    campaign = await _get_campaign_for_user(campaign_id, user)
    milestones = campaign.get("milestones") or []
    if not any(m.get("id") == milestone_id for m in milestones):
        raise HTTPException(status_code=404, detail="Milestone not found.")
    updated = [{**m, "done": body.done} if m.get("id") == milestone_id else m for m in milestones]
    return await _present(await campaigns_repo.update(campaign_id, {"milestones": updated}), user)
