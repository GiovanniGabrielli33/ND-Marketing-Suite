"""GET /api/v1/dashboard/summary — Marketing home page KPIs."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB

API = "/api/v1/dashboard/summary"


def _dt(days_ago):
    return datetime(2026, 10, 7, tzinfo=timezone.utc) - timedelta(days=days_ago)


BOOKS = [
    {"id": "b1", "userId": FAKE_USER_SUB, "title": "Guía B2B", "status": "generated", "updatedAt": _dt(1)},
    {"id": "b2", "userId": FAKE_USER_SUB, "title": "Borrador", "status": "draft", "updatedAt": _dt(5)},
]
CHAPTERS = {
    "b1": [
        {"id": "c1"}, {"id": "c2"},
        {"id": "t1", "sourceChapterId": "c1", "language": "English"},
        {"id": "t2", "sourceChapterId": "c2", "language": "English"},
        {"id": "s1", "sourceChapterId": "c1", "segmentLabel": "Fintech · CFO"},
    ],
    "b2": [{"id": "c3"}],
}
ASSETS = [
    {"id": "a1", "userId": FAKE_USER_SUB, "type": "newsletter", "title": "News", "status": "ready", "createdAt": _dt(0)},
    {"id": "a2", "userId": FAKE_USER_SUB, "type": "newsletter", "title": "News 2", "status": "error", "createdAt": _dt(3)},
    {"id": "a3", "userId": FAKE_USER_SUB, "type": "article", "title": "Art", "status": "generating", "createdAt": _dt(2)},
]


def _campaigns(today):
    d = lambda n: (today + timedelta(days=n)).isoformat()
    return [
        {"id": "k1", "userId": FAKE_USER_SUB, "name": "Lanzamiento", "status": "active", "updatedAt": _dt(4),
         "items": [{}, {}, {}],
         "milestones": [{"title": "Publicar", "dueDate": d(-2), "done": True},
                        {"title": "Newsletter", "dueDate": d(3), "done": False},
                        {"title": "Webinar", "dueDate": d(40), "done": False},
                        {"title": "Atrasado", "dueDate": d(-1), "done": False}]},
        {"id": "k2", "userId": FAKE_USER_SUB, "name": "Vieja", "status": "cancelled", "updatedAt": _dt(9),
         "milestones": [{"title": "X", "dueDate": d(1), "done": False}]},
    ]


@pytest.mark.asyncio
async def test_summary_counts_everything(client):
    from app.routers import dashboard as dash
    today = datetime.now(dash.TZ).date()
    with (
        patch.object(dash.books_repo, "list", AsyncMock(return_value=BOOKS)),
        patch.object(dash.books_repo, "get_chapters", AsyncMock(side_effect=lambda bid: CHAPTERS[bid])),
        patch.object(dash.assets_repo, "list", AsyncMock(return_value=ASSETS)),
        patch.object(dash.campaigns_repo, "list", AsyncMock(return_value=_campaigns(today))),
        patch.object(dash, "load_brand", AsyncMock(return_value={"forbidden": ["revolucionario"], "allowed": ["NoonDalton"]})),
    ):
        resp = await client.get(API)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    b = body["books"]
    assert b["total"] == 2 and b["chapters"] == 3 and b["translatedChapters"] == 2 and b["segmentVariants"] == 1
    assert b["languages"] == ["English"] and b["byStatus"] == {"generated": 1, "draft": 1}
    c = body["content"]
    assert c["total"] == 3 and c["ready"] == 1 and c["inProgress"] == 1 and c["failed"] == 1
    assert c["byType"][0] == {"type": "newsletter", "label": "Newsletter", "count": 2}
    k = body["campaigns"]
    assert k["total"] == 2 and k["active"] == 1 and k["items"] == 3
    assert k["milestonesDone"] == 1 and k["milestonesTotal"] == 5
    assert [m["milestone"] for m in k["upcomingMilestones"]] == ["Newsletter"]   # 40 days & cancelled excluded
    assert [m["milestone"] for m in k["overdueMilestones"]] == ["Atrasado"]
    assert body["brand"] == {"active": True, "forbiddenCount": 1, "allowedCount": 1}
    feed = body["recentActivity"]
    assert [e["title"] for e in feed[:3]] == ["News", "Guía B2B", "Art"]          # newest first, merged
    assert feed[0]["link"] == "/assets?open=a1" and feed[1]["link"] == "/books/b1/editor"


@pytest.mark.asyncio
async def test_summary_empty_account(client):
    from app.routers import dashboard as dash
    with (
        patch.object(dash.books_repo, "list", AsyncMock(return_value=[])),
        patch.object(dash.assets_repo, "list", AsyncMock(return_value=[])),
        patch.object(dash.campaigns_repo, "list", AsyncMock(return_value=[])),
        patch.object(dash, "load_brand", AsyncMock(return_value=None)),
    ):
        resp = await client.get(API)
    assert resp.status_code == 200
    body = resp.json()
    assert body["books"]["total"] == 0 and body["content"]["total"] == 0 and body["campaigns"]["total"] == 0
    assert body["brand"]["active"] is False and body["recentActivity"] == []


@pytest.mark.asyncio
async def test_summary_survives_a_failing_chapter_query(client):
    from app.routers import dashboard as dash
    with (
        patch.object(dash.books_repo, "list", AsyncMock(return_value=BOOKS)),
        patch.object(dash.books_repo, "get_chapters", AsyncMock(side_effect=RuntimeError("firestore"))),
        patch.object(dash.assets_repo, "list", AsyncMock(return_value=[])),
        patch.object(dash.campaigns_repo, "list", AsyncMock(return_value=[])),
        patch.object(dash, "load_brand", AsyncMock(return_value=None)),
    ):
        resp = await client.get(API)
    assert resp.status_code == 200 and resp.json()["books"]["chapters"] == 0
