"""Tests for the /api/v1/analytics router (RF-MKT-11) and the campaign objectives
it feeds (RF-MKT-12).

Same approach as test_publications.py: in-memory stand-ins for the Firestore
repos, so record → overview → import flows run end to end.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

import pytest

from tests.conftest import FAKE_USER_SUB

API = "/api/v1/analytics"
# Past dates: measurements in the future are rejected.
PUBLISHED = datetime(2026, 9, 7, 15, 0, tzinfo=timezone.utc)     # Monday
MEASURED = "2026-09-10T10:00:00-03:00"


class FakeRepo:
    def __init__(self, prefix):
        self.docs: dict[str, dict] = {}
        self._ids = count(1)
        self._prefix = prefix

    def put(self, doc):
        self.docs[doc["id"]] = copy.deepcopy(doc)
        return doc

    async def create(self, data, doc_id=None):
        doc_id = doc_id or f"{self._prefix}-{next(self._ids)}"
        now = datetime.now(timezone.utc)
        self.docs[doc_id] = {**copy.deepcopy(data), "id": doc_id, "createdAt": now, "updatedAt": now}
        return copy.deepcopy(self.docs[doc_id])

    async def get(self, doc_id):
        doc = self.docs.get(doc_id)
        return copy.deepcopy(doc) if doc else None

    async def list(self, filters=None, order_by=None, order_direction="DESCENDING", limit=20, offset=0):
        out = [copy.deepcopy(d) for d in self.docs.values()
               if all(d.get(f) == v for f, op, v in (filters or []) if op == "==")]
        return out[:limit] if limit else out

    async def update(self, doc_id, data):
        self.docs[doc_id].update(copy.deepcopy(data))
        self.docs[doc_id]["updatedAt"] = datetime.now(timezone.utc)
        return copy.deepcopy(self.docs[doc_id])

    async def delete(self, doc_id):
        self.docs.pop(doc_id, None)


def _pub(pid, *, channel="linkedin", status="published", user=FAKE_USER_SUB, campaign=None,
         url=None, published=PUBLISHED, title=None):
    return {
        "id": pid, "userId": user, "channel": channel, "status": status,
        "title": title or f"Post {pid}", "content": "texto",
        "source": {"type": "book", "refId": "book-1", "bookId": "book-1", "title": "Libro"},
        "publishedAt": published if status == "published" else None,
        "externalUrl": url, "campaignId": campaign, "history": [],
    }


@pytest.fixture
def repos():
    pubs, camps = FakeRepo("pub"), FakeRepo("camp")
    with (
        patch("app.routers.analytics.publications_repo", pubs),
        patch("app.routers.analytics.campaigns_repo", camps),
        patch("app.routers.campaigns.publications_repo", pubs),
        patch("app.routers.campaigns.campaigns_repo", camps),
    ):
        yield pubs, camps


async def _record(client, pid, **values):
    body = {"measuredAt": MEASURED, **values}
    resp = await client.post(f"{API}/publications/{pid}/metrics", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── Record a snapshot ─────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_record_metrics_stores_snapshot_and_rates(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    body = await _record(client, "p1", impressions=2000, reach=1500, clicks=40, likes=50, comments=6, shares=4, leads=3)

    assert body["current"]["impressions"] == 2000 and body["current"]["source"] == "manual"
    assert body["interactions"] == 100
    assert body["engagementRate"] == 0.05 and body["clickThroughRate"] == 0.02 and body["leadRate"] == 0.075
    stored = pubs.docs["p1"]
    assert stored["metrics"]["id"] == stored["metricsHistory"][0]["id"]
    assert stored["metrics"]["measuredAt"] == datetime(2026, 9, 10, 13, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_new_snapshot_becomes_current_and_history_is_newest_first(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    await _record(client, "p1", impressions=100)
    body = await _record(client, "p1", impressions=900, measuredAt="2026-09-14T10:00:00-03:00")
    assert body["current"]["impressions"] == 900
    assert [s["impressions"] for s in body["history"]] == [900, 100]

    got = (await client.get(f"{API}/publications/p1")).json()
    assert got["current"]["impressions"] == 900 and len(got["history"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("body, fragment", [
    ({}, "al menos una"),
    ({"impressions": 10, "reach": 50}, "alcance"),
    ({"clicks": -1}, None),
    ({"clicks": 1, "measuredAt": "2026-09-10T10:00:00"}, "timezone"),
])
async def test_record_metrics_validation(client, repos, body, fragment):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    resp = await client.post(f"{API}/publications/p1/metrics", json=body)
    assert resp.status_code == 422
    if fragment:
        assert fragment in resp.text


@pytest.mark.asyncio
async def test_only_published_pieces_can_be_measured(client, repos):
    pubs, _ = repos
    pubs.put(_pub("draft", status="draft"))
    resp = await client.post(f"{API}/publications/draft/metrics", json={"clicks": 3})
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_measurement_date_cannot_be_future_or_before_publishing(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    assert (await client.post(f"{API}/publications/p1/metrics", json={"clicks": 1, "measuredAt": future})).status_code == 422
    before = "2026-08-01T10:00:00-03:00"
    assert (await client.post(f"{API}/publications/p1/metrics", json={"clicks": 1, "measuredAt": before})).status_code == 422


@pytest.mark.asyncio
async def test_other_users_publication_is_forbidden_and_missing_is_404(client, repos):
    pubs, _ = repos
    pubs.put(_pub("theirs", user="someone-else"))
    assert (await client.post(f"{API}/publications/theirs/metrics", json={"clicks": 1})).status_code == 403
    assert (await client.get(f"{API}/publications/theirs")).status_code == 403
    assert (await client.get(f"{API}/publications/nope")).status_code == 404


@pytest.mark.asyncio
async def test_delete_snapshot(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    await _record(client, "p1", clicks=1)
    body = await _record(client, "p1", clicks=9, measuredAt="2026-09-12T10:00:00-03:00")
    newest = body["history"][0]["id"]

    after = (await client.delete(f"{API}/publications/p1/metrics/{newest}")).json()
    assert after["current"]["clicks"] == 1 and len(after["history"]) == 1
    assert pubs.docs["p1"]["metrics"]["clicks"] == 1
    assert (await client.delete(f"{API}/publications/p1/metrics/{newest}")).status_code == 404


# ── Overview ──────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_overview_totals_groups_timeline_and_ranking(client, repos):
    pubs, camps = repos
    camps.put({"id": "c1", "userId": FAKE_USER_SUB, "name": "Lanzamiento Q4"})
    pubs.put(_pub("li", campaign="c1"))
    pubs.put(_pub("blog", channel="blog", published=PUBLISHED + timedelta(days=8)))
    pubs.put(_pub("x", channel="x"))                                  # published, not measured yet
    pubs.put(_pub("draft", status="draft"))                           # ignored
    pubs.put(_pub("other", user="someone-else"))                      # ignored
    await _record(client, "li", impressions=1000, clicks=30, likes=20, leads=5)
    await _record(client, "blog", impressions=4000, clicks=10, leads=1, measuredAt="2026-09-18T10:00:00-03:00")

    resp = await client.get(f"{API}/overview")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    t = data["totals"]
    assert (t["publications"], t["measured"], t["impressions"], t["clicks"], t["leads"], t["interactions"]) == \
        (3, 2, 5000, 40, 6, 60)
    assert t["engagementRate"] == 0.012

    assert [g["key"] for g in data["byChannel"]] == ["blog", "linkedin", "x"]
    assert len(data["byCampaign"]) == 1
    assert data["byCampaign"][0]["label"] == "Lanzamiento Q4" and data["byCampaign"][0]["leads"] == 5
    assert [p["period"] for p in data["timeline"]] == ["2026-09-07", "2026-09-14"]
    assert [p["id"] for p in data["topPublications"]] == ["li", "blog"]          # by interactions
    assert [p["id"] for p in data["unmeasured"]] == ["x"]


@pytest.mark.asyncio
async def test_overview_filters(client, repos):
    pubs, _ = repos
    pubs.put(_pub("li"))
    pubs.put(_pub("blog", channel="blog", published=PUBLISHED + timedelta(days=8)))
    await _record(client, "li", impressions=10)
    await _record(client, "blog", impressions=20, measuredAt="2026-09-18T10:00:00-03:00")

    only_blog = (await client.get(f"{API}/overview", params={"channel": "blog"})).json()
    assert only_blog["totals"]["impressions"] == 20
    first_week = (await client.get(f"{API}/overview", params={"dateTo": "2026-09-13"})).json()
    assert first_week["totals"]["impressions"] == 10
    by_leads = (await client.get(f"{API}/overview", params={"sort": "impressions", "groupBy": "month"})).json()
    assert [p["id"] for p in by_leads["topPublications"]] == ["blog", "li"] and by_leads["groupBy"] == "month"
    bad = await client.get(f"{API}/overview", params={"dateFrom": "2026-09-20", "dateTo": "2026-09-01"})
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_overview_empty(client, repos):
    data = (await client.get(f"{API}/overview")).json()
    assert data["totals"]["publications"] == 0 and data["totals"]["engagementRate"] is None
    assert data["timeline"] == [] and data["topPublications"] == []


# ── CSV ───────────────────────────────────────────────────────────────────────
def _csv(text, name="metricas.csv"):
    return {"file": (name, text.encode("utf-8"), "text/csv")}


@pytest.mark.asyncio
async def test_template_lists_published_pieces(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1", url="https://www.linkedin.com/feed/update/1", title="Guía B2B"))
    pubs.put(_pub("draft", status="draft"))
    resp = await client.get(f"{API}/import/template")
    assert resp.status_code == 200
    text = resp.content.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0].startswith("publicationId,titulo,canal,publicada,url,fecha,impresiones")
    assert len(lines) == 2 and lines[1].startswith("p1,Guía B2B,LinkedIn,2026-09-07,https://www.linkedin.com/feed/update/1")


@pytest.mark.asyncio
async def test_import_by_id_and_by_url_with_errors_reported(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    pubs.put(_pub("p2", url="https://www.linkedin.com/feed/update/urn:li:activity:7/"))
    pubs.put(_pub("draft", status="draft"))
    text = (
        "publicationId;URL;Impresiones;Clics;Reacciones;Leads;Fecha\n"
        "p1;;1.500;30;12;2;10/09/2026\n"
        ";http://linkedin.com/feed/update/urn:li:activity:7?utm_source=x;800;5;;;2026-09-11\n"
        "nope;;10;1;;;\n"
        "draft;;10;1;;;\n"
        "p1;;12,5;;;;\n"
        "p1;;;;;;\n"
        ";;;;;;\n"
    )
    resp = await client.post(f"{API}/import", files=_csv(text))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert (data["imported"], data["errors"], data["skipped"], data["dryRun"]) == (2, 3, 1, False)
    assert data["columns"]["Impresiones"] == "impressions" and data["columns"]["URL"] == "url"
    by_row = {r["row"]: r for r in data["rows"]}
    assert by_row[2]["status"] == "imported" and by_row[3]["publicationId"] == "p2"
    assert "id 'nope'" in by_row[4]["message"]
    assert by_row[5]["status"] == "error" and by_row[6]["status"] == "error" and by_row[7]["status"] == "skipped"

    assert pubs.docs["p1"]["metrics"]["impressions"] == 1500 and pubs.docs["p1"]["metrics"]["source"] == "csv"
    assert pubs.docs["p2"]["metrics"]["clicks"] == 5
    assert "metrics" not in pubs.docs["draft"]


@pytest.mark.asyncio
async def test_import_dry_run_saves_nothing(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    resp = await client.post(f"{API}/import", params={"dryRun": "true"},
                             files=_csv("publicationId,impressions,clicks\np1,100,4\n"))
    data = resp.json()
    assert data["dryRun"] is True and data["imported"] == 1
    assert "metrics" not in pubs.docs["p1"]


@pytest.mark.asyncio
async def test_import_several_rows_for_one_publication_keeps_latest_as_current(client, repos):
    pubs, _ = repos
    pubs.put(_pub("p1"))
    text = "publicationId,fecha,impresiones\np1,2026-09-14,900\np1,2026-09-09,100\n"
    assert (await client.post(f"{API}/import", files=_csv(text))).json()["imported"] == 2
    assert pubs.docs["p1"]["metrics"]["impressions"] == 900
    assert len(pubs.docs["p1"]["metricsHistory"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("name, text, status", [
    ("datos.xlsx", "publicationId,clicks\np1,1\n", 400),
    ("datos.csv", "publicationId,nombre\np1,x\n", 422),           # no metric column
    ("datos.csv", "titulo,clics\nx,1\n", 422),                    # nothing to identify the piece
])
async def test_import_rejects_bad_files(client, repos, name, text, status):
    resp = await client.post(f"{API}/import", files=_csv(text, name))
    assert resp.status_code == status


@pytest.mark.asyncio
async def test_import_rejects_non_utf8(client, repos):
    files = {"file": ("m.csv", "publicationId,clics\np1,ñ\n".encode("latin-1"), "text/csv")}
    assert (await client.post(f"{API}/import", files=files)).status_code == 400


# ── Campaign objectives (RF-MKT-12) ───────────────────────────────────────────
@pytest.mark.asyncio
async def test_campaign_objectives_follow_the_analytics(client, repos):
    pubs, camps = repos
    camps.put({
        "id": "c1", "userId": FAKE_USER_SUB, "name": "Lanzamiento Q4", "status": "active",
        "objectives": [
            {"id": "o1", "title": "Generar demanda", "metric": "Leads calificados", "targetValue": 50, "currentValue": 0},
            {"id": "o2", "title": "Engagement", "metric": "Tasa de interacción", "targetValue": 5, "currentValue": 3.2},
        ],
        "milestones": [], "items": [], "channels": [],
    })
    pubs.put(_pub("li", campaign="c1"))
    pubs.put(_pub("blog", channel="blog", campaign="c1"))

    before = (await client.get("/api/v1/campaigns/c1")).json()
    assert before["objectives"][0]["autoTracked"] is False             # nothing measured yet
    assert before["objectives"][0]["trackedMetric"] == "leads"

    await _record(client, "li", leads=7)
    await _record(client, "blog", leads=5)
    after = (await client.get("/api/v1/campaigns/c1")).json()
    leads, rate = after["objectives"]
    assert leads["currentValue"] == 12 and leads["autoTracked"] is True
    assert rate["currentValue"] == 3.2 and rate["autoTracked"] is False

    listed = (await client.get("/api/v1/campaigns")).json()["items"][0]
    assert listed["objectives"][0]["currentValue"] == 12
