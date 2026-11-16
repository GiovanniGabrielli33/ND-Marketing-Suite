"""Reports router — aggregated KPIs and export."""
from __future__ import annotations

import asyncio
import csv
import io
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.dependencies.auth import CurrentUser, get_current_user
from app.services.firestore_service import (
    books_repo, proposals_repo, customers_repo,
)

router = APIRouter(prefix="/reports", tags=["Reports"])


TZ = ZoneInfo("America/Santiago")
ACTIVITY_DAYS = 14

STATUS_LABELS = {
    "draft": "Borrador", "outlined": "Con índice", "generated": "Generado",
    "edited": "Editado", "published": "Publicado", "pending": "Pendiente",
    "error": "Con error",
}
TYPE_LABELS = {
    "whitepaper": "White Paper", "ebook": "eBook", "guide": "Guía práctica",
    "case_study": "Caso de estudio", "report": "Informe",
}


def _local_day(value: Any) -> Optional[date]:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(TZ).date()


def _count_by(items: List[Dict[str, Any]], key: str, labels: Dict[str, str], default: str) -> Counter:
    return Counter(labels.get(i.get(key) or default, i.get(key) or default) for i in items)


def activity_by_day(
    books: List[Dict[str, Any]], proposals: List[Dict[str, Any]], today: date,
) -> List[Dict[str, Any]]:
    """Books and proposals created per day over the last ACTIVITY_DAYS days."""
    days = [today - timedelta(days=n) for n in range(ACTIVITY_DAYS - 1, -1, -1)]
    created_books = Counter(_local_day(b.get("createdAt")) for b in books)
    created_props = Counter(_local_day(p.get("createdAt")) for p in proposals)
    return [
        {"date": d.isoformat(), "libros": created_books[d], "propuestas": created_props[d]}
        for d in days
    ]


@router.get("/overview")
async def reports_overview(user: CurrentUser = Depends(get_current_user)):
    """Return high-level KPIs and chart data for the current user."""
    mine = [("userId", "==", user.sub)]
    total_books, total_proposals, total_customers, books, proposals = await asyncio.gather(
        books_repo.count(filters=mine),
        proposals_repo.count(filters=mine),
        customers_repo.count(filters=mine),
        books_repo.list(filters=mine, limit=500),
        proposals_repo.list(filters=mine, limit=500),
    )

    by_status = _count_by(books, "status", STATUS_LABELS, "draft")
    by_type = _count_by([b for b in books if b.get("contentType")], "contentType", TYPE_LABELS, "")

    return {
        "kpis": {
            "totalBooks":        total_books,
            "chaptersGenerated": sum(b.get("chapterCount") or 0 for b in books),
            "proposalsSent":     total_proposals,
            "totalCustomers":    total_customers,
        },
        "booksByStatus":   [{"name": k, "value": v} for k, v in by_status.most_common()],
        "contentTypeDist": [{"type": k, "count": v} for k, v in by_type.most_common()],
        "activityByDay":   activity_by_day(books, proposals, datetime.now(TZ).date()),
        "generatedAt":     datetime.now(timezone.utc).isoformat(),
    }


@router.get("/books")
async def reports_books(
    limit:  int = Query(50, ge=1, le=200),
    user:   CurrentUser = Depends(get_current_user),
):
    """Return per-book stats."""
    books = await books_repo.list(
        filters=[("userId", "==", user.sub)],
        order_by="updatedAt", order_direction="DESCENDING",
        limit=limit,
    )
    return {"items": books, "total": len(books)}


HEADERS = ["Título", "Estado", "Tipo", "Capítulos", "Actualizado"]

# A cell starting with one of these is run as a formula by Excel / Sheets.
# Titles come from users and the LLM, so they are neutralised (CSV injection).
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value or "")


def export_rows(books: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "Título":      safe_cell(b.get("title") or ""),
            "Estado":      safe_cell(b.get("status") or ""),
            "Tipo":        safe_cell(b.get("contentType") or ""),
            "Capítulos":   b.get("chapterCount") or 0,
            "Actualizado": _date(b.get("updatedAt")),
        }
        for b in books
    ]


def build_csv(rows: List[Dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    # BOM so Excel opens the accents (Título, Capítulos) correctly.
    return buf.getvalue().encode("utf-8-sig")


def build_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Libros"

    header_fill = PatternFill("solid", fgColor="6366F1")
    for col, h in enumerate(HEADERS, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions[cell.column_letter].width = 25

    for row_idx, row in enumerate(rows, 2):
        for col_idx, key in enumerate(HEADERS, 1):
            ws.cell(row=row_idx, column=col_idx, value=row[key])

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@router.get("/export")
async def export_report(
    format: str = Query("xlsx", pattern="^(xlsx|csv)$"),
    user:   CurrentUser = Depends(get_current_user),
):
    """Export a simple overview report as Excel or CSV."""
    books = await books_repo.list(
        filters=[("userId", "==", user.sub)], limit=500,
    )
    rows = export_rows(books)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")

    if format == "csv":
        return StreamingResponse(
            io.BytesIO(build_csv(rows)),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename=reporte-{stamp}.csv"},
        )
    return StreamingResponse(
        io.BytesIO(build_xlsx(rows)),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=reporte-{stamp}.xlsx"},
    )
