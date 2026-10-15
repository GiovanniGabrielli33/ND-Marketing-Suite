"""Tests for the /api/v1/campaigns router (RF-MKT-12).

Uses a tiny in-memory stand-in for the Firestore repo so the read-modify-write
flows (items, milestones, merged-date validation) are exercised end to end,
instead of asserting on canned return values.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from itertools import count
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB

API = "/api/v1/campaigns"
_clock = count(1)


class FakeCampaignsRepo:
    """Minimal async repo: create/get/list(equality filters)/update/delete."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self._ids = count(1)

    def _stamp(self):
        return datetime(2026, 10, 1, tzinfo=timezone.utc).replace(minute=next(_clock) % 60)

    async def create(self, data, doc_id=None):
        doc_id = doc_id or f"camp-{next(self._ids)}"
        now = self._stamp()
        doc = {**copy.deepcopy(data), "id": doc_id, "createdAt": now, "updatedAt": now}
        self.docs[doc_id] = doc
        return copy.deepcopy(doc)

    async def get(self, doc_id):
        doc = self.docs.get(doc_id)
        return copy.deepcopy(doc) if doc else None

    async def list(self, filters=None, order_by=None, order_direction="DESCENDING", limit=20, offset=0):
        out = []
        for d in self.docs.values():
            if all(d.get(f) == v for f, op, v in (filters or []) if op == "=="):
                out.append(copy.deepcopy(d))
        return out[:limit] if limit else out

    async def update(self, doc_id, data):
        self.docs[doc_id].update(copy.deepcopy(data))
        self.docs[doc_id]["updatedAt"] = self._stamp()
        return copy.deepcopy(self.docs[doc_id])

    async def delete(self, doc_id):
        self.docs.pop(doc_id, None)


@pytest.fixture
def repo():
    fake = FakeCampaignsRepo()
    with patch("app.routers.campaigns.campaigns_repo", fake):
        yield fake


def payload(**overrides) -> dict:
    base = {
        "name": "Lanzamiento Q4 B2B",
        "description": "Campaña de generación de demanda.",
        "status": "planned",
        "startDate": "2026-10-15",
        "endDate": "2026-12-15",
        "channels": ["linkedin", "email"],
        "objectives": [
            {"title": "Leads calificados", "metric": "leads", "targetValue": 120},
            {"title": "Demos agendadas", "targetValue": 25},
        ],
        "milestones": [
            {"title": "Publicar capítulo 1", "dueDate": "2026-10-20"},
            {"title": "Primer email nurturing", "dueDate": "2026-11-05"},
        ],
    }
    base.update(overrides)
    return base


async def _create(client, **overrides) -> dict:
    resp = await client.post(API, json=payload(**overrides))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _book(user=FAKE_USER_SUB):
    return {"id": "book-1", "userId": user, "title": "Guía B2B"}


# ── Create ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_create_stamps_ids_owner_and_defaults(client, repo):
    body = await _create(client)
    assert body["userId"] == FAKE_USER_SUB
    assert body["startDate"] == "2026-10-15"
    assert body["items"] == [] and body["itemCount"] == 0
    assert body["milestoneProgress"] == 0.0
    assert all(o["id"] for o in body["objectives"])
    assert all(m["id"] for m in body["milestones"])
    # Dates must be persisted as ISO strings (Firestore cannot store `date`).
    stored = repo.docs[body["id"]]
    assert stored["startDate"] == "2026-10-15"
    assert stored["milestones"][0]["dueDate"] == "2026-10-20"


@pytest.mark.asyncio
async def test_create_defaults_to_draft_and_minimal_body(client, repo):
    resp = await client.post(API, json={"name": "Solo nombre"})
    assert resp.status_code == 201
    assert resp.json()["status"] == "draft"


@pytest.mark.asyncio
async def test_create_rejects_end_before_start(client, repo):
    resp = await client.post(API, json=payload(startDate="2026-12-01", endDate="2026-11-01"))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_rejects_milestone_outside_window(client, repo):
    resp = await client.post(API, json=payload(
        milestones=[{"title": "Muy tarde", "dueDate": "2027-01-10"}],
    ))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_rejects_invalid_status_and_short_name(client, repo):
    assert (await client.post(API, json=payload(status="finished"))).status_code == 422
    assert (await client.post(API, json=payload(name="x"))).status_code == 422


@pytest.mark.asyncio
async def test_create_without_dates_allows_any_milestone(client, repo):
    resp = await client.post(API, json={
        "name": "Sin fechas",
        "milestones": [{"title": "Hito libre", "dueDate": "2030-01-01"}],
    })
    assert resp.status_code == 201


# ── List ──────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_list_filters_status_search_and_owner(client, repo):
    a = await _create(client, name="Alfa", status="active")
    await _create(client, name="Beta", status="draft")
    repo.docs["foreign"] = {"id": "foreign", "userId": "someone-else", "name": "Alfa ajena", "status": "active"}

    resp = await client.get(API)
    assert resp.json()["total"] == 2  # foreign campaign never listed

    resp = await client.get(API, params={"status": "active"})
    assert [c["id"] for c in resp.json()["items"]] == [a["id"]]

    resp = await client.get(API, params={"search": "bet"})
    assert [c["name"] for c in resp.json()["items"]] == ["Beta"]


@pytest.mark.asyncio
async def test_list_orders_by_last_update_and_paginates(client, repo):
    first = await _create(client, name="Primera")
    second = await _create(client, name="Segunda")
    # Touch the first one → it becomes the most recently updated.
    await client.put(f"{API}/{first['id']}", json={"description": "tocada"})

    resp = await client.get(API)
    assert [c["name"] for c in resp.json()["items"]] == ["Primera", "Segunda"]

    resp = await client.get(API, params={"limit": 1, "offset": 1})
    body = resp.json()
    assert body["total"] == 2 and [c["id"] for c in body["items"]] == [second["id"]]


# ── Get ───────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_get_not_found_and_forbidden(client, repo):
    assert (await client.get(f"{API}/nope")).status_code == 404
    repo.docs["foreign"] = {"id": "foreign", "userId": "someone-else", "name": "Ajena"}
    assert (await client.get(f"{API}/foreign")).status_code == 403


# ── Update ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_update_is_partial_and_lists_replace(client, repo):
    camp = await _create(client)
    resp = await client.put(f"{API}/{camp['id']}", json={
        "name": "  Nuevo nombre ",
        "milestones": [{"title": "Único hito", "dueDate": "2026-11-30"}],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Nuevo nombre"                     # trimmed
    assert body["status"] == "planned"                        # untouched
    assert len(body["objectives"]) == 2                       # untouched
    assert [m["title"] for m in body["milestones"]] == ["Único hito"]  # replaced
    assert body["milestones"][0]["id"]


@pytest.mark.asyncio
async def test_update_validates_dates_against_stored_values(client, repo):
    camp = await _create(client)  # 2026-10-15 → 2026-12-15
    # Only endDate sent, but it precedes the *stored* startDate.
    resp = await client.put(f"{API}/{camp['id']}", json={"endDate": "2026-10-01"})
    assert resp.status_code == 422
    # Shrinking the window leaves the stored 2026-11-05 milestone outside it.
    resp = await client.put(f"{API}/{camp['id']}", json={"endDate": "2026-10-31"})
    assert resp.status_code == 422
    assert repo.docs[camp["id"]]["endDate"] == "2026-12-15"   # nothing was written


@pytest.mark.asyncio
async def test_update_explicit_null_clears_dates_but_not_name(client, repo):
    camp = await _create(client)
    resp = await client.put(f"{API}/{camp['id']}", json={"endDate": None, "name": None})
    assert resp.status_code == 200
    body = resp.json()
    assert body["endDate"] is None
    assert body["name"] == "Lanzamiento Q4 B2B"


@pytest.mark.asyncio
async def test_update_empty_body_is_noop(client, repo):
    camp = await _create(client)
    resp = await client.put(f"{API}/{camp['id']}", json={})
    assert resp.status_code == 200 and resp.json()["name"] == camp["name"]


@pytest.mark.asyncio
async def test_update_forbidden_and_not_found(client, repo):
    repo.docs["foreign"] = {"id": "foreign", "userId": "someone-else", "name": "Ajena"}
    assert (await client.put(f"{API}/foreign", json={"name": "Hack"})).status_code == 403
    assert (await client.put(f"{API}/nope", json={"name": "Hack"})).status_code == 404


# ── Delete ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_delete_and_forbidden(client, repo):
    camp = await _create(client)
    assert (await client.delete(f"{API}/{camp['id']}")).status_code == 204
    assert camp["id"] not in repo.docs

    repo.docs["foreign"] = {"id": "foreign", "userId": "someone-else", "name": "Ajena"}
    assert (await client.delete(f"{API}/foreign")).status_code == 403
    assert "foreign" in repo.docs


# ── Items ─────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_add_book_item_snapshots_title_and_rejects_duplicate(client, repo):
    camp = await _create(client)
    with patch("app.routers.campaigns.books_repo.get", new_callable=AsyncMock, return_value=_book()):
        resp = await client.post(f"{API}/{camp['id']}/items", json={
            "type": "book", "refId": "book-1", "channel": "linkedin", "scheduledDate": "2026-10-25",
        })
        assert resp.status_code == 201
        body = resp.json()
        assert body["itemCount"] == 1
        item = body["items"][0]
        assert item["title"] == "Guía B2B" and item["bookId"] == "book-1"
        assert item["channel"] == "linkedin" and item["scheduledDate"] == "2026-10-25"

        dup = await client.post(f"{API}/{camp['id']}/items", json={"type": "book", "refId": "book-1"})
        assert dup.status_code == 409


@pytest.mark.asyncio
async def test_add_chapter_item_requires_book_and_existing_chapter(client, repo):
    camp = await _create(client)
    url = f"{API}/{camp['id']}/items"

    assert (await client.post(url, json={"type": "chapter", "refId": "ch-1"})).status_code == 422

    chapters = [{"id": "ch-1", "title": "Entendiendo el desafío [Fintech]"}]
    with (
        patch("app.routers.campaigns.books_repo.get", new_callable=AsyncMock, return_value=_book()),
        patch("app.routers.campaigns.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters),
    ):
        ok = await client.post(url, json={"type": "chapter", "refId": "ch-1", "bookId": "book-1"})
        assert ok.status_code == 201
        assert ok.json()["items"][0]["title"] == "Entendiendo el desafío [Fintech]"

        missing = await client.post(url, json={"type": "chapter", "refId": "ch-9", "bookId": "book-1"})
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_add_item_checks_ownership_of_referenced_content(client, repo):
    camp = await _create(client)
    url = f"{API}/{camp['id']}/items"

    with patch("app.routers.campaigns.books_repo.get", new_callable=AsyncMock, return_value=_book("someone-else")):
        assert (await client.post(url, json={"type": "book", "refId": "book-1"})).status_code == 403

    foreign_asset = {"id": "a-1", "userId": "someone-else", "title": "One-Pager", "bookId": "book-1"}
    with patch("app.routers.campaigns.assets_repo.get", new_callable=AsyncMock, return_value=foreign_asset):
        assert (await client.post(url, json={"type": "asset", "refId": "a-1"})).status_code == 403

    with patch("app.routers.campaigns.assets_repo.get", new_callable=AsyncMock, return_value=None):
        assert (await client.post(url, json={"type": "asset", "refId": "a-1"})).status_code == 404
    assert repo.docs[camp["id"]]["items"] == []


@pytest.mark.asyncio
async def test_add_asset_item(client, repo):
    camp = await _create(client)
    asset = {"id": "a-1", "userId": FAKE_USER_SUB, "title": "One-Pager — Guía B2B", "bookId": "book-1"}
    with patch("app.routers.campaigns.assets_repo.get", new_callable=AsyncMock, return_value=asset):
        resp = await client.post(f"{API}/{camp['id']}/items", json={"type": "asset", "refId": "a-1"})
    assert resp.status_code == 201
    item = resp.json()["items"][0]
    assert item["type"] == "asset" and item["bookId"] == "book-1"


@pytest.mark.asyncio
async def test_add_item_scheduled_outside_campaign_window(client, repo):
    camp = await _create(client)
    with patch("app.routers.campaigns.books_repo.get", new_callable=AsyncMock, return_value=_book()):
        resp = await client.post(f"{API}/{camp['id']}/items", json={
            "type": "book", "refId": "book-1", "scheduledDate": "2027-03-01",
        })
    assert resp.status_code == 422
    assert repo.docs[camp["id"]]["items"] == []


@pytest.mark.asyncio
async def test_add_item_respects_cap(client, repo):
    from app.schemas.campaign import MAX_ITEMS
    camp = await _create(client)
    repo.docs[camp["id"]]["items"] = [
        {"id": f"i{n}", "type": "asset", "refId": f"a{n}", "title": "x"} for n in range(MAX_ITEMS)
    ]
    resp = await client.post(f"{API}/{camp['id']}/items", json={"type": "book", "refId": "book-1"})
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_remove_item(client, repo):
    camp = await _create(client)
    with patch("app.routers.campaigns.books_repo.get", new_callable=AsyncMock, return_value=_book()):
        added = (await client.post(f"{API}/{camp['id']}/items", json={"type": "book", "refId": "book-1"})).json()
    item_id = added["items"][0]["id"]

    resp = await client.delete(f"{API}/{camp['id']}/items/{item_id}")
    assert resp.status_code == 200 and resp.json()["itemCount"] == 0
    assert (await client.delete(f"{API}/{camp['id']}/items/{item_id}")).status_code == 404


# ── Milestones ────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_toggle_milestone_updates_progress(client, repo):
    camp = await _create(client)
    first = camp["milestones"][0]["id"]

    resp = await client.patch(f"{API}/{camp['id']}/milestones/{first}", json={"done": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["milestoneProgress"] == 0.5
    assert [m["done"] for m in body["milestones"]] == [True, False]

    resp = await client.patch(f"{API}/{camp['id']}/milestones/{first}", json={"done": False})
    assert resp.json()["milestoneProgress"] == 0.0


@pytest.mark.asyncio
async def test_toggle_unknown_milestone_and_foreign_campaign(client, repo):
    camp = await _create(client)
    assert (await client.patch(f"{API}/{camp['id']}/milestones/nope", json={"done": True})).status_code == 404
    repo.docs["foreign"] = {"id": "foreign", "userId": "someone-else", "name": "Ajena", "milestones": []}
    assert (await client.patch(f"{API}/foreign/milestones/x", json={"done": True})).status_code == 403
