"""Reports router: real KPIs and charts, and the CSV / Excel export."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest

API = "/api/v1/reports"
TODAY = date(2026, 11, 16)


def _at(day: int, hour: int = 15) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


BOOKS = [
    {"id": "b1", "title": "Guía B2B", "status": "generated", "contentType": "guide",
     "chapterCount": 5, "createdAt": _at(16), "updatedAt": _at(16)},
    {"id": "b2", "title": "=HYPERLINK(\"http://x\")", "status": "draft", "contentType": "ebook",
     "chapterCount": None, "createdAt": _at(10), "updatedAt": _at(12)},
    {"id": "b3", "title": "Sin tipo", "status": "draft", "createdAt": _at(1)},
]
PROPOSALS = [{"id": "p1", "createdAt": _at(16)}, {"id": "p2", "createdAt": _at(10, 2)}]


@pytest.fixture
def rep(app):
    """Imported after the `app` fixture has patched the Firestore client."""
    from app.routers import reports
    return reports


def _repos(rep, books=BOOKS, proposals=PROPOSALS):
    return (
        patch.object(rep.books_repo, "count", AsyncMock(return_value=len(books))),
        patch.object(rep.books_repo, "list", AsyncMock(return_value=books)),
        patch.object(rep.proposals_repo, "count", AsyncMock(return_value=len(proposals))),
        patch.object(rep.proposals_repo, "list", AsyncMock(return_value=proposals)),
        patch.object(rep.customers_repo, "count", AsyncMock(return_value=7)),
    )


@pytest.mark.asyncio
async def test_overview_returns_real_kpis_and_charts(client, rep):
    p = _repos(rep)
    with p[0], p[1], p[2], p[3], p[4]:
        res = await client.get(f"{API}/overview")
    assert res.status_code == 200
    body = res.json()
    assert body["kpis"] == {"totalBooks": 3, "chaptersGenerated": 5, "proposalsSent": 2, "totalCustomers": 7}
    assert body["booksByStatus"] == [{"name": "Borrador", "value": 2}, {"name": "Generado", "value": 1}]
    assert {d["type"] for d in body["contentTypeDist"]} == {"Guía práctica", "eBook"}   # untyped book skipped
    assert len(body["activityByDay"]) == rep.ACTIVITY_DAYS


@pytest.mark.asyncio
async def test_overview_with_no_data_has_empty_charts(client, rep):
    p = _repos(rep, books=[], proposals=[])
    with p[0], p[1], p[2], p[3], p[4]:
        body = (await client.get(f"{API}/overview")).json()
    assert body["booksByStatus"] == [] and body["contentTypeDist"] == []
    assert all(d["libros"] == 0 and d["propuestas"] == 0 for d in body["activityByDay"])


def test_activity_counts_by_chile_day_and_ignores_old_or_missing_dates(rep):
    days = rep.activity_by_day(BOOKS, PROPOSALS, TODAY)
    by_date = {d["date"]: d for d in days}
    assert days[0]["date"] == "2026-11-03" and days[-1]["date"] == "2026-11-16"
    assert by_date["2026-11-16"] == {"date": "2026-11-16", "libros": 1, "propuestas": 1}
    assert by_date["2026-11-10"]["libros"] == 1
    # 02:00 UTC on the 10th is still the 9th in Santiago.
    assert by_date["2026-11-09"]["propuestas"] == 1 and by_date["2026-11-10"]["propuestas"] == 0
    assert sum(d["libros"] for d in days) == 2          # the book from Nov 1 is out of range


def test_activity_accepts_naive_and_non_date_values(rep):
    books = [{"createdAt": datetime(2026, 11, 16, 15)}, {"createdAt": "2026-11-16"}, {}]
    assert rep.activity_by_day(books, [], TODAY)[-1]["libros"] == 1


@pytest.mark.parametrize("value, expected", [
    ("=1+1", "'=1+1"), ("+56 9", "'+56 9"), ("-x", "'-x"), ("@SUM(A1)", "'@SUM(A1)"),
    ("Normal", "Normal"), (3, 3), ("", ""),
], ids=["eq", "plus", "minus", "at", "text", "number", "empty"])
def test_safe_cell_neutralises_formulas(rep, value, expected):
    assert rep.safe_cell(value) == expected


@pytest.mark.asyncio
async def test_export_csv_has_bom_header_and_safe_cells(client, rep):
    p = _repos(rep)
    with p[1]:
        res = await client.get(f"{API}/export", params={"format": "csv"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "reporte-" in res.headers["content-disposition"]
    assert res.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(res.content.decode("utf-8-sig"))))
    assert len(rows) == 3
    assert rows[0]["Actualizado"] == "2026-11-16 15:00"
    assert rows[1]["Título"].startswith("'=") and rows[1]["Capítulos"] == "0"


@pytest.mark.asyncio
async def test_export_csv_without_books_still_has_header(client, rep):
    with patch.object(rep.books_repo, "list", AsyncMock(return_value=[])):
        res = await client.get(f"{API}/export", params={"format": "csv"})
    assert res.content.decode("utf-8-sig").strip() == ",".join(rep.HEADERS)


@pytest.mark.asyncio
async def test_export_xlsx_is_a_valid_workbook(client, rep):
    p = _repos(rep)
    with p[1]:
        res = await client.get(f"{API}/export")
    assert res.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(res.content)).active
    assert [c.value for c in ws[1]] == rep.HEADERS
    assert ws.max_row == 4
    assert ws.cell(row=3, column=1).value.startswith("'=")   # stored as text, not a formula


@pytest.mark.asyncio
async def test_export_rejects_unknown_format(client, rep):
    res = await client.get(f"{API}/export", params={"format": "pdf"})
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_books_report_lists_latest(client, rep):
    with patch.object(rep.books_repo, "list", AsyncMock(return_value=BOOKS[:2])) as lst:
        res = await client.get(f"{API}/books", params={"limit": 2})
    assert res.json()["total"] == 2
    assert lst.await_args.kwargs["limit"] == 2
