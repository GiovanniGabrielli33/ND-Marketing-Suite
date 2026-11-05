"""Tests for the /api/v1/analytics router (RF-MKT-11).

In-memory stand-in for the Firestore repos (same approach as test_publications.py),
so record → summarize → import flows run end to end.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import patch

import pytest

from tests.conftest import FAKE_USER_SUB

API = "/api/v1/analytics"
NOW = datetime.now(timezone.utc)


class FakeRepo:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self._ids = count(1)
        self.updates = 0

    def add(self, doc):
        self.docs[doc["id"]] = copy.deepcopy(doc)

    async def get(self, doc_id):
        doc = self.docs.get(doc_id)
        return copy.deepcopy(doc) if doc else None

    async def list(self, filters=None, order_by=None, order_direction="DESCENDING", limit=20, offset=0):
        out = [copy.deepcopy(d) for d in self.docs.values()
               if all(d.get(f) == v for f, op, v in (filters or []) if op == "==")]
        return out[:limit] if limit else out

    async def update(self, doc_id, data):
        self.updates += 1
        self.docs[doc_id].update(copy.deepcopy(data))
        return copy.deepcopy(self.docs[doc_id])


def _pub(pid="pub-1", status="published", days_ago=3, user=FAKE_USER_SUB, **extra):
    return {"id": pid, "userId": user, "channel": "linkedin", "status": status, "title": f"Post {pid}",
            "publishedAt": NOW - timedelta(days=days_ago), "externalUrl": f"https://www.linkedin.com/posts/{pid}/",
            "campaignId": None, "metrics": [], **extra}


@pytest.fixture
def repos():
    pubs, camps = FakeRepo(), FakeRepo()
    pubs.add(_pub("pub-1"))
    pubs.add(_pub("pub-2", days_ago=5, channel="x"))
    pubs.add(_pub("draft-1", status="draft", publishedAt=None))
    pubs.add(_pub("other", user="someone-else"))
    camps.add({"id": "camp-1", "userId": FAKE_USER_SUB})
    camps.add({"id": "camp-x", "userId": "someone-else"})
    with (
        patch("app.routers.analytics.publications_repo", pubs),
        patch("app.routers.analytics.campaigns_repo", camps),
    ):
        yield pubs


def _iso(dt):
    return dt.isoformat()


# ── Record by hand ────────────────────────────────────────────────────────────
async def test_add_metrics_and_read_back(client, repos):
    r = await client.post(f"{API}/publications/pub-1/metrics",
                          json={"impressions": 1200, "reactions": 40, "clicks": 24, "leads": 3, "note": "LinkedIn"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["latest"]["interactions"] == 64 and body["latest"]["ctr"] == 0.02
    assert body["latest"]["leadRate"] == 0.125
    assert body["snapshots"][0]["source"] == "manual" and body["snapshots"][0]["note"] == "LinkedIn"
    assert repos.docs["pub-1"]["metricsUpdatedAt"]

    got = await client.get(f"{API}/publications/pub-1/metrics")
    assert got.status_code == 200 and got.json()["latest"]["impressions"] == 1200


async def test_second_measurement_same_day_merges(client, repos):
    await client.post(f"{API}/publications/pub-1/metrics", json={"impressions": 100})
    r = await client.post(f"{API}/publications/pub-1/metrics", json={"leads": 2})
    snaps = r.json()["snapshots"]
    assert len(snaps) == 1 and snaps[0]["impressions"] == 100 and snaps[0]["leads"] == 2


async def test_measurement_on_an_earlier_day(client, repos):
    r = await client.post(f"{API}/publications/pub-1/metrics",
                          json={"impressions": 50, "measuredAt": _iso(NOW - timedelta(days=1))})
    await client.post(f"{API}/publications/pub-1/metrics", json={"impressions": 90})
    r = await client.get(f"{API}/publications/pub-1/metrics")
    assert [s["impressions"] for s in r.json()["snapshots"]] == [50, 90]
    assert r.json()["latest"]["impressions"] == 90


@pytest.mark.parametrize("body,status", [
    ({}, 422),
    ({"impressions": -1}, 422),
    ({"impressions": 1, "measuredAt": "2026-11-10T10:00:00"}, 422),       # no timezone
])
async def test_add_metrics_validation(client, repos, body, status):
    r = await client.post(f"{API}/publications/pub-1/metrics", json=body)
    assert r.status_code == status


async def test_add_metrics_dates_out_of_range(client, repos):
    future = await client.post(f"{API}/publications/pub-1/metrics",
                               json={"impressions": 1, "measuredAt": _iso(NOW + timedelta(days=2))})
    before = await client.post(f"{API}/publications/pub-1/metrics",
                               json={"impressions": 1, "measuredAt": _iso(NOW - timedelta(days=10))})
    assert future.status_code == 422 and "futura" in future.json()["detail"]
    assert before.status_code == 422 and "anterior" in before.json()["detail"]


async def test_add_metrics_requires_published_and_owner(client, repos):
    assert (await client.post(f"{API}/publications/draft-1/metrics", json={"impressions": 1})).status_code == 409
    assert (await client.post(f"{API}/publications/other/metrics", json={"impressions": 1})).status_code == 403
    assert (await client.post(f"{API}/publications/missing/metrics", json={"impressions": 1})).status_code == 404
    assert (await client.get(f"{API}/publications/other/metrics")).status_code == 403


async def test_delete_measurement(client, repos):
    r = await client.post(f"{API}/publications/pub-1/metrics", json={"impressions": 100})
    mid = r.json()["snapshots"][0]["id"]
    d = await client.delete(f"{API}/publications/pub-1/metrics/{mid}")
    assert d.status_code == 200 and d.json()["snapshots"] == [] and d.json()["latest"] is None
    assert (await client.delete(f"{API}/publications/pub-1/metrics/{mid}")).status_code == 404


# ── Summary ───────────────────────────────────────────────────────────────────
async def test_summary_default_period(client, repos):
    await client.post(f"{API}/publications/pub-1/metrics", json={"impressions": 1000, "reactions": 30, "clicks": 10})
    await client.post(f"{API}/publications/pub-2/metrics", json={"impressions": 400, "comments": 4})
    r = await client.get(f"{API}/summary")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["timezone"] == "America/Santiago" and s["granularity"] == "week"
    assert s["published"] == 2 and s["withMetrics"] == 2
    assert s["kpis"]["impressions"] == 1400 and s["kpis"]["interactions"] == 44
    assert {c["channel"] for c in s["byChannel"]} == {"linkedin", "x"}
    assert s["top"][0]["publicationId"] == "pub-1"


async def test_summary_filters(client, repos):
    await client.post(f"{API}/publications/pub-2/metrics", json={"impressions": 400})
    r = await client.get(f"{API}/summary", params={"channel": "x"})
    assert r.json()["published"] == 1 and r.json()["kpis"]["impressions"] == 400
    today = NOW.date()
    r = await client.get(f"{API}/summary", params={"dateFrom": str(today - timedelta(days=13)), "dateTo": str(today)})
    assert r.json()["granularity"] == "day" and len(r.json()["trend"]) == 14
    r = await client.get(f"{API}/summary", params={"campaignId": "camp-1"})
    assert r.status_code == 200 and r.json()["published"] == 0


@pytest.mark.parametrize("params,status", [
    ({"dateFrom": "2026-11-10", "dateTo": "2026-11-01"}, 422),
    ({"dateFrom": "2025-01-01", "dateTo": "2026-11-01"}, 422),
    ({"tz": "Mars/Olympus"}, 422),
    ({"campaignId": "camp-x"}, 403),
    ({"campaignId": "nope"}, 404),
    ({"channel": "tiktok"}, 422),
])
async def test_summary_bad_params(client, repos, params, status):
    assert (await client.get(f"{API}/summary", params=params)).status_code == status


# ── Import ────────────────────────────────────────────────────────────────────
CSV = ("publicationId;url;impresiones;reacciones;clics;leads\n"
       "pub-1;;1.500;45;30;2\n"
       ";https://linkedin.com/posts/pub-2;800;10;;\n"
       "draft-1;;5;;;\n"
       "other;;5;;;\n")


async def test_import_dry_run_does_not_save(client, repos):
    r = await client.post(f"{API}/import", files={"file": ("m.csv", CSV.encode(), "text/csv")},
                          data={"dryRun": "true"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["dryRun"] and rep["format"] == "generic" and rep["totalRows"] == 4
    assert rep["imported"] == 2 and rep["skipped"] == 2
    assert rep["rows"][0]["status"] == "skipped"            # problems listed first
    assert repos.updates == 0


async def test_import_applies_and_reimport_updates(client, repos):
    files = {"file": ("m.csv", CSV.encode(), "text/csv")}
    rep = (await client.post(f"{API}/import", files=files)).json()
    assert rep["imported"] == 2 and repos.docs["pub-1"]["metrics"][0]["impressions"] == 1500
    assert repos.docs["pub-2"]["metrics"][0]["source"] == "csv"
    assert "metrics" not in repos.docs["other"] or repos.docs["other"]["metrics"] == []
    again = (await client.post(f"{API}/import", files={"file": ("m.csv", CSV.encode(), "text/csv")})).json()
    assert again["updated"] == 2 and len(repos.docs["pub-1"]["metrics"]) == 1


async def test_import_for_one_publication(client, repos):
    data = f"fecha_medicion,impressions\n{(NOW - timedelta(days=1)).date()},100\n{NOW.date()},150\n"
    rep = (await client.post(f"{API}/import", files={"file": ("p.csv", data.encode(), "text/csv")},
                             data={"publicationId": "pub-1", "tz": "UTC"})).json()
    assert rep["imported"] == 2 and len(repos.docs["pub-1"]["metrics"]) == 2
    r = await client.post(f"{API}/import", files={"file": ("p.csv", data.encode(), "text/csv")},
                          data={"publicationId": "draft-1"})
    assert r.status_code == 409


async def test_import_bad_file(client, repos):
    r = await client.post(f"{API}/import", files={"file": ("x.csv", b"nombre,apellido\na,b\n", "text/csv")})
    assert r.status_code == 422 and "encabezado" in r.json()["detail"]
    r = await client.post(f"{API}/import", files={"file": ("x.csv", b"", "text/csv")})
    assert r.status_code == 422


async def test_template_download(client, repos):
    r = await client.get(f"{API}/import/template")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "plantilla_metricas.csv" in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert text.startswith("publicationId;url;canal") and "pub-1" in text
    assert "draft-1" not in text and "other" not in text
