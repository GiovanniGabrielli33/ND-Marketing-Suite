"""Analytics router (RF-MKT-11) — performance of the published content.

  GET    /analytics/overview                                KPIs, by channel / campaign, timeline, ranking
  GET    /analytics/publications/{id}                       current figures + history of one publication
  POST   /analytics/publications/{id}/metrics               record a snapshot (typed by the user)
  DELETE /analytics/publications/{id}/metrics/{snapshotId}  remove a wrong snapshot
  GET    /analytics/import/template                         CSV with the published pieces, to fill in
  POST   /analytics/import                                  import snapshots from a CSV (dryRun to preview)

Only publications in status "published" (RF-MKT-08) have performance. The
figures live in the publication document (`metrics`, `metricsHistory`, see
services/analytics.py), so the overview is one equality query per user, like
the rest of the module, and no composite index is needed.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.analytics import (
    MAX_IMPORT_ROWS, METRIC_FIELDS,
    AnalyticsOverview, ImportResult, MetricsIn, PublicationMetricsOut, SnapshotSource,
)
from app.services import analytics
from app.services.firestore_service import campaigns_repo, new_id, publications_repo

router = APIRouter(prefix="/analytics", tags=["Analytics"])

MAX_PUBLICATIONS = 1000
MAX_CSV_BYTES = 2 * 1024 * 1024
# Tolerance for client clocks slightly ahead of the server.
_CLOCK_SKEW = timedelta(minutes=5)


# ── Helpers ───────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _user_publications(user: CurrentUser) -> List[Dict[str, Any]]:
    docs = await publications_repo.list(filters=[("userId", "==", user.sub)], limit=MAX_PUBLICATIONS)
    return [d for d in docs if d.get("id")]


async def _get_publication_for_user(publication_id: str, user: CurrentUser) -> Dict[str, Any]:
    doc = await publications_repo.get(publication_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Publication not found.")
    if doc.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


def _check_measurable(pub: Dict[str, Any], measured_at: datetime) -> None:
    """Figures only make sense for a published piece, after it went out."""
    if not analytics.is_published(pub):
        raise HTTPException(
            status_code=409,
            detail="Solo se registran métricas de publicaciones publicadas. Márcala como publicada primero.",
        )
    if measured_at > _now() + _CLOCK_SKEW:
        raise HTTPException(status_code=422, detail="La fecha de medición no puede estar en el futuro.")
    published_at = analytics.as_utc(pub.get("publishedAt"))
    if published_at and measured_at < published_at - timedelta(days=1):
        raise HTTPException(status_code=422, detail="La fecha de medición es anterior a la publicación.")


async def _save_snapshot(pub: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    history, current = analytics.add_snapshot(pub.get("metricsHistory"), snap)
    return await publications_repo.update(pub["id"], {"metricsHistory": history, "metrics": current})


async def _campaign_names(user: CurrentUser) -> Dict[str, str]:
    docs = await campaigns_repo.list(filters=[("userId", "==", user.sub)], limit=500)
    return {d["id"]: d.get("name") or "(sin nombre)" for d in docs if d.get("id")}


# ── Overview ──────────────────────────────────────────────────────────────────
@router.get("/overview", response_model=AnalyticsOverview)
async def analytics_overview(
    dateFrom:   Optional[date] = Query(None, description="Publicadas desde (inclusive)"),
    dateTo:     Optional[date] = Query(None, description="Publicadas hasta (inclusive)"),
    channel:    Optional[str]  = Query(None, max_length=20),
    campaignId: Optional[str]  = Query(None),
    groupBy:    str            = Query("week", pattern="^(day|week|month)$"),
    sort:       str            = Query("interactions", pattern="^(impressions|interactions|leads|engagementRate)$"),
    limit:      int            = Query(10, ge=1, le=50),
    user:       CurrentUser    = Depends(get_current_user),
):
    if dateFrom and dateTo and dateTo < dateFrom:
        raise HTTPException(status_code=422, detail="dateTo must be on or after dateFrom.")

    pubs = analytics.filter_publications(
        await _user_publications(user), dateFrom, dateTo, channel, campaignId,
    )
    names = await _campaign_names(user)

    unmeasured = [analytics.publication_row(p) for p in pubs if not p.get("metrics")]
    unmeasured.sort(key=lambda r: analytics.as_utc(r["publishedAt"]) or datetime.min.replace(tzinfo=timezone.utc))

    return {
        "totals": analytics.totals(pubs),
        "byChannel": analytics.group(
            pubs, lambda p: p.get("channel"), lambda k: analytics.CHANNEL_LABEL.get(k, k)),
        "byCampaign": analytics.group(
            pubs, lambda p: p.get("campaignId"), lambda k: names.get(k, "Campaña eliminada")),
        "timeline": analytics.timeline(pubs, groupBy),
        "topPublications": analytics.top_publications(pubs, sort, limit),
        "unmeasured": unmeasured[:limit],
        "groupBy": groupBy,
        "generatedAt": _now(),
    }


# ── One publication ───────────────────────────────────────────────────────────
@router.get("/publications/{publication_id}", response_model=PublicationMetricsOut)
async def publication_metrics(
    publication_id: str,
    user:           CurrentUser = Depends(get_current_user),
):
    return analytics.metrics_view(await _get_publication_for_user(publication_id, user))


@router.post("/publications/{publication_id}/metrics", response_model=PublicationMetricsOut, status_code=201)
async def record_metrics(
    publication_id: str,
    body:           MetricsIn,
    user:           CurrentUser = Depends(get_current_user),
):
    pub = await _get_publication_for_user(publication_id, user)
    measured_at = (body.measuredAt or _now()).astimezone(timezone.utc)
    _check_measurable(pub, measured_at)
    snap = analytics.make_snapshot(
        body.model_dump(include=set(METRIC_FIELDS)), measured_at,
        SnapshotSource.manual.value, new_id(), body.note,
    )
    return analytics.metrics_view(await _save_snapshot(pub, snap))


@router.delete("/publications/{publication_id}/metrics/{snapshot_id}", response_model=PublicationMetricsOut)
async def delete_metrics_snapshot(
    publication_id: str,
    snapshot_id:    str,
    user:           CurrentUser = Depends(get_current_user),
):
    pub = await _get_publication_for_user(publication_id, user)
    history, current, found = analytics.remove_snapshot(pub.get("metricsHistory"), snapshot_id)
    if not found:
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    updated = await publications_repo.update(publication_id, {"metricsHistory": history, "metrics": current})
    return analytics.metrics_view(updated)


# ── CSV ───────────────────────────────────────────────────────────────────────
TEMPLATE_COLUMNS = ["publicationId", "titulo", "canal", "publicada", "url", "fecha",
                    "impresiones", "alcance", "clics", "me gusta", "comentarios", "compartidos", "leads"]


@router.get("/import/template")
async def import_template(user: CurrentUser = Depends(get_current_user)):
    """CSV with one row per published piece: fill in the figures and import it back."""
    pubs = analytics.filter_publications(await _user_publications(user))
    pubs.sort(key=lambda p: analytics.as_utc(p.get("publishedAt")) or datetime.min.replace(tzinfo=timezone.utc),
              reverse=True)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(TEMPLATE_COLUMNS)
    for p in pubs:
        published = analytics.as_utc(p.get("publishedAt"))
        writer.writerow([
            p["id"], (p.get("title") or "").strip(), analytics.CHANNEL_LABEL.get(p.get("channel"), p.get("channel")),
            published.astimezone(analytics.TZ).date().isoformat() if published else "",
            p.get("externalUrl") or "", "", "", "", "", "", "", "", "",
        ])
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),     # BOM: Excel opens accents correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="metricas_publicaciones.csv"'},
    )


def _match(parsed: Dict[str, Any], by_id: Dict[str, Dict[str, Any]], by_url: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    if parsed["publicationId"]:
        pub = by_id.get(parsed["publicationId"])
        if not pub:
            raise ValueError(f"no existe una publicación tuya con id '{parsed['publicationId']}'")
        return pub
    key = analytics.normalize_url(parsed["url"])
    if not key:
        raise ValueError("falta el id de la publicación o su URL")
    matches = by_url.get(key) or []
    if not matches:
        raise ValueError("ninguna publicación tiene esa URL (regístrala al marcarla como publicada)")
    if len(matches) > 1:
        raise ValueError("hay varias publicaciones con esa URL; usa la columna publicationId")
    return matches[0]


@router.post("/import", response_model=ImportResult)
async def import_metrics_csv(
    file:   UploadFile  = File(...),
    dryRun: bool        = Query(False, description="Solo validar, sin guardar"),
    user:   CurrentUser = Depends(get_current_user),
):
    """Import snapshots from a CSV. Rows are matched by `publicationId` or by the
    publication URL; recognised columns (es / en) are listed in `columns`.

    - 400: not a .csv, too big, not UTF-8 or unparseable.
    - 422: no metric column, or no column to identify the publication.
    - 200: per-row result; invalid rows are reported and skipped.
    """
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Solo se aceptan archivos .csv.")
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(status_code=400, detail="El archivo supera los 2 MB.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="El CSV debe estar en UTF-8.")

    # Excel in Spanish saves CSV with ';': take the separator the header uses most.
    header_line = text.split("\n", 1)[0]
    delimiter = max((",", ";", "\t"), key=header_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    try:
        columns = analytics.map_columns(reader.fieldnames or [])
    except csv.Error:
        raise HTTPException(status_code=400, detail="No se pudo leer el CSV.")

    fields = set(columns.values())
    if not fields & set(METRIC_FIELDS):
        raise HTTPException(status_code=422, detail=(
            "El CSV no tiene columnas de métricas reconocibles "
            "(impresiones, alcance, clics, me gusta, comentarios, compartidos, leads)."))
    if not fields & {"publicationId", "url"}:
        raise HTTPException(status_code=422, detail="El CSV necesita una columna publicationId o url.")

    pubs = await _user_publications(user)
    by_id = {p["id"]: p for p in pubs}
    by_url: Dict[str, List[Dict[str, Any]]] = {}
    for p in pubs:
        key = analytics.normalize_url(p.get("externalUrl"))
        if key:
            by_url.setdefault(key, []).append(p)

    rows, pending = [], {}          # pending: publicationId → working copy with the new snapshots
    now = _now()
    try:
        for line_no, raw_row in enumerate(reader, start=2):
            if line_no - 1 > MAX_IMPORT_ROWS:
                rows.append({"row": line_no, "status": "error",
                             "message": f"Se procesan como máximo {MAX_IMPORT_ROWS} filas."})
                break
            row = {k: v for k, v in raw_row.items() if isinstance(k, str)}
            if not any((v or "").strip() for v in row.values()):
                continue
            result: Dict[str, Any] = {"row": line_no}
            try:
                parsed = analytics.parse_row(row, columns)
                pub = _match(parsed, by_id, by_url)
                result.update(publicationId=pub["id"], title=(pub.get("title") or "").strip())
                if not parsed["values"]:
                    rows.append({**result, "status": "skipped", "message": "Fila sin métricas."})
                    continue
                MetricsIn(**parsed["values"])                       # same rules as the form
                measured_at = parsed["measuredAt"] or now
                _check_measurable(pub, measured_at)
            except ValidationError as exc:
                msg = "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())
                rows.append({**result, "status": "error", "message": msg})
                continue
            except (ValueError, HTTPException) as exc:
                msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
                rows.append({**result, "status": "error", "message": msg})
                continue

            work = pending.setdefault(pub["id"], {**pub})
            snap = analytics.make_snapshot(parsed["values"], measured_at, SnapshotSource.csv.value,
                                           new_id(), parsed["note"])
            work["metricsHistory"], work["metrics"] = analytics.add_snapshot(work.get("metricsHistory"), snap)
            rows.append({**result, "status": "imported"})
    except csv.Error as exc:
        rows.append({"row": reader.line_num, "status": "error", "message": f"CSV mal formado: {exc}"})

    if not dryRun:
        for pub_id, work in pending.items():
            await publications_repo.update(pub_id, {
                "metricsHistory": work["metricsHistory"], "metrics": work["metrics"],
            })

    def count(status: str) -> int:
        return sum(1 for r in rows if r["status"] == status)

    return {
        "dryRun": dryRun,
        "imported": count("imported"),
        "skipped": count("skipped"),
        "errors": count("error"),
        "rows": rows,
        "columns": columns,
    }
