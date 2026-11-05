"""Analytics router (RF-MKT-11) — performance of the published content.

  GET    /analytics/summary                           KPIs of a period vs the previous one,
                                                      by channel, trend and top pieces
  GET    /analytics/publications/{id}/metrics         measurements and current totals of a piece
  POST   /analytics/publications/{id}/metrics         record a measurement by hand
  DELETE /analytics/publications/{id}/metrics/{mid}   remove a wrong measurement
  POST   /analytics/import                            import a CSV (our template or a network export)
  GET    /analytics/import/template                   CSV template with the user's published pieces

Only published publications take metrics. Dates of the summary are local dates
(`tz`, America/Santiago by default) compared with `publishedAt`.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.analytics import (
    METRIC_FIELDS, AnalyticsSummary, ImportReport, MetricSnapshotIn, PublicationMetricsOut,
)
from app.schemas.publication import PublicationChannel
from app.services import analytics
from app.services.firestore_service import campaigns_repo, publications_repo

router = APIRouter(prefix="/analytics", tags=["Analytics"])

DEFAULT_TZ = "America/Santiago"
DEFAULT_DAYS = 90
MAX_RANGE_DAYS = 366
MAX_PUBLICATIONS = 2000


# ── Helpers ───────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        if name == DEFAULT_TZ:                      # host without tz database
            return timezone(timedelta(hours=-3))
        raise HTTPException(status_code=422, detail=f"Zona horaria desconocida: {name}.")


def _owned(doc: Optional[Dict[str, Any]], user: CurrentUser, what: str) -> Dict[str, Any]:
    if not doc:
        raise HTTPException(status_code=404, detail=f"{what} not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


async def _publication(publication_id: str, user: CurrentUser) -> Dict[str, Any]:
    return _owned(await publications_repo.get(publication_id), user, "Publication")


def _published_or_409(publication: Dict[str, Any]) -> None:
    if publication.get("status") != analytics.PUBLISHED:
        raise HTTPException(status_code=409, detail="Solo las publicaciones publicadas registran métricas.")


async def _user_publications(user: CurrentUser, published_only: bool = True) -> List[Dict[str, Any]]:
    filters = [("userId", "==", user.sub)]
    if published_only:
        filters.append(("status", "==", analytics.PUBLISHED))
    return await publications_repo.list(filters=filters, limit=MAX_PUBLICATIONS)


async def _save(publication: Dict[str, Any], snapshots: List[Dict[str, Any]]) -> Dict[str, Any]:
    return await publications_repo.update(publication["id"], {
        "metrics":          snapshots,
        "metricsUpdatedAt": _now(),
    })


# ── Summary ───────────────────────────────────────────────────────────────────
@router.get("/summary", response_model=AnalyticsSummary)
async def summary(
    dateFrom:   Optional[date]               = Query(None),
    dateTo:     Optional[date]               = Query(None),
    channel:    Optional[PublicationChannel] = Query(None),
    campaignId: Optional[str]                = Query(None),
    tz:         str                          = Query(DEFAULT_TZ, max_length=64),
    user:       CurrentUser                  = Depends(get_current_user),
):
    zone = _zone(tz)
    end = dateTo or _now().astimezone(zone).date()
    start = dateFrom or end - timedelta(days=DEFAULT_DAYS - 1)
    if start > end:
        raise HTTPException(status_code=422, detail="dateFrom must be on or before dateTo.")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail=f"El período no puede superar {MAX_RANGE_DAYS} días.")
    if campaignId:
        _owned(await campaigns_repo.get(campaignId), user, "Campaign")

    result = analytics.summarize(
        await _user_publications(user), start, end, zone,
        channel=channel.value if channel else None, campaign_id=campaignId,
    )
    return {**result, "timezone": tz}


# ── Metrics of one publication ────────────────────────────────────────────────
@router.get("/publications/{publication_id}/metrics", response_model=PublicationMetricsOut)
async def get_metrics(publication_id: str, user: CurrentUser = Depends(get_current_user)):
    return analytics.publication_metrics(await _publication(publication_id, user))


@router.post("/publications/{publication_id}/metrics", response_model=PublicationMetricsOut, status_code=201)
async def add_metrics(
    publication_id: str,
    body:           MetricSnapshotIn,
    user:           CurrentUser = Depends(get_current_user),
):
    publication = await _publication(publication_id, user)
    _published_or_409(publication)
    now = _now()
    measured_at = body.measuredAt.astimezone(timezone.utc) if body.measuredAt else now
    reason = analytics.check_measured_at(publication, measured_at, now)
    if reason:
        raise HTTPException(status_code=422, detail=reason[0].upper() + reason[1:] + ".")
    values = {f: getattr(body, f) for f in METRIC_FIELDS}
    snapshots, _ = analytics.merge_snapshot(publication.get("metrics") or [], values, measured_at,
                                            "manual", body.note)
    return analytics.publication_metrics(await _save(publication, snapshots))


@router.delete("/publications/{publication_id}/metrics/{metric_id}", response_model=PublicationMetricsOut)
async def delete_metric(publication_id: str, metric_id: str, user: CurrentUser = Depends(get_current_user)):
    publication = await _publication(publication_id, user)
    snapshots = publication.get("metrics") or []
    kept = [s for s in snapshots if s.get("id") != metric_id]
    if len(kept) == len(snapshots):
        raise HTTPException(status_code=404, detail="Measurement not found.")
    return analytics.publication_metrics(await _save(publication, kept))


# ── CSV import ────────────────────────────────────────────────────────────────
@router.post("/import", response_model=ImportReport)
async def import_metrics(
    file:          UploadFile    = File(...),
    dryRun:        bool          = Form(False),
    publicationId: Optional[str] = Form(None),
    tz:            str           = Form(DEFAULT_TZ),
    user:          CurrentUser   = Depends(get_current_user),
):
    """Preview (`dryRun`) or apply a CSV. `publicationId` sends every row to that piece."""
    zone = _zone(tz)
    if publicationId:
        _published_or_409(await _publication(publicationId, user))
    data = await file.read(analytics.MAX_IMPORT_BYTES + 1)
    try:
        fmt, rows = analytics.parse_csv(data)
    except analytics.ImportFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    publications = await _user_publications(user, published_only=False)
    plan = analytics.plan_import(rows, publications, _now(), zone, forced_publication_id=publicationId)
    if not dryRun:
        by_id = {p["id"]: p for p in publications}
        for pid, snapshots in plan.updates.items():
            await _save(by_id[pid], snapshots)

    results = sorted(plan.results, key=lambda r: (r["status"] != "skipped", r["row"]))
    counts = Counter(r["status"] for r in plan.results)
    return {
        "dryRun":    dryRun,
        "format":    fmt,
        "totalRows": len(rows),
        "imported":  counts["imported"],
        "updated":   counts["updated"],
        "skipped":   counts["skipped"],
        "rows":      results[:analytics.MAX_REPORT_ROWS],
    }


@router.get("/import/template")
async def import_template(user: CurrentUser = Depends(get_current_user)):
    content = analytics.template_csv(await _user_publications(user))
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="plantilla_metricas.csv"'},
    )
