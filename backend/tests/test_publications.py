"""Tests for the /api/v1/publications router (RF-MKT-08).

Same approach as test_campaigns.py: an in-memory stand-in for the Firestore
repo, so create → schedule → edit → publish flows run end to end.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB

API = "/api/v1/publications"
FUTURE = "2030-03-10T09:30:00-03:00"
PAST = "2020-01-01T10:00:00-03:00"


class FakeRepo:
    def __init__(self, prefix="pub"):
        self.docs: dict[str, dict] = {}
        self._ids = count(1)
        self._prefix = prefix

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


def _book(user=FAKE_USER_SUB):
    return {"id": "book-1", "userId": user, "title": "Guía B2B de IA "}   # trailing space, as in real data


@pytest.fixture
def repo():
    fake = FakeRepo()
    with (
        patch("app.routers.publications.publications_repo", fake),
        patch("app.routers.publications.books_repo.get", new_callable=AsyncMock, return_value=_book()),
    ):
        yield fake


def payload(**overrides) -> dict:
    base = {
        "source": {"type": "book", "refId": "book-1"},
        "channel": "linkedin",
        "content": "La IA ya está cambiando la forma en que las empresas B2B priorizan cuentas.",
    }
    base.update(overrides)
    return base


def _approve(repo, pub_id):
    """RF-MKT-05: publishing needs the current content approved."""
    from app.services.review import ReviewDecision, decide
    repo.docs[pub_id]["review"] = decide("publication", repo.docs[pub_id], ReviewDecision.approve,
                                         None, FAKE_USER_SUB, "Test User")


async def _create(client, **overrides) -> dict:
    resp = await client.post(API, json=payload(**overrides))
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── Create ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_create_draft_with_source_snapshot(client, repo):
    body = await _create(client)
    assert body["userId"] == FAKE_USER_SUB
    assert body["status"] == "draft"
    assert body["approvalStatus"] == "not_required"
    assert body["source"] == {"type": "book", "refId": "book-1", "bookId": "book-1", "title": "Guía B2B de IA"}
    assert body["title"] == "Guía B2B de IA"                    # defaults to the source title
    assert body["characterLimit"] == 3000
    assert body["characterCount"] == len(payload()["content"])
    assert [e["action"] for e in body["history"]] == ["created"]


@pytest.mark.asyncio
async def test_create_with_future_date_is_scheduled_and_stored_in_utc(client, repo):
    body = await _create(client, scheduledAt=FUTURE)
    assert body["status"] == "scheduled"
    stored = repo.docs[body["id"]]["scheduledAt"]
    assert isinstance(stored, datetime) and stored.utcoffset() == timedelta(0)
    assert stored == datetime(2030, 3, 10, 12, 30, tzinfo=timezone.utc)
    assert [e["action"] for e in body["history"]] == ["created", "scheduled"]


@pytest.mark.asyncio
async def test_create_rejects_past_or_naive_schedule(client, repo):
    assert (await client.post(API, json=payload(scheduledAt=PAST))).status_code == 422
    assert (await client.post(API, json=payload(scheduledAt="2030-03-10T09:30:00"))).status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("channel, limit", [("x", 280), ("instagram", 2200), ("linkedin", 3000)])
async def test_create_enforces_channel_character_limit(client, repo, channel, limit):
    assert (await client.post(API, json=payload(channel=channel, content="a" * limit))).status_code == 201
    assert (await client.post(API, json=payload(channel=channel, content="a" * (limit + 1)))).status_code == 422


@pytest.mark.asyncio
async def test_create_rejects_unknown_channel(client, repo):
    assert (await client.post(API, json=payload(channel="tiktok"))).status_code == 422


@pytest.mark.asyncio
async def test_create_from_chapter_requires_book_and_existing_chapter(client, repo):
    no_book = payload(source={"type": "chapter", "refId": "ch-1"})
    assert (await client.post(API, json=no_book)).status_code == 422

    chapters = [{"id": "ch-1", "title": "Capítulo 1: Por qué ahora"}]
    with patch("app.routers.publications.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters):
        ok = await client.post(API, json=payload(source={"type": "chapter", "refId": "ch-1", "bookId": "book-1"}))
        missing = await client.post(API, json=payload(source={"type": "chapter", "refId": "ch-9", "bookId": "book-1"}))
    assert ok.status_code == 201 and ok.json()["source"]["title"] == "Capítulo 1: Por qué ahora"
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_create_from_asset(client, repo):
    asset = {"id": "as-1", "userId": FAKE_USER_SUB, "title": "Post LinkedIn", "bookId": "book-1"}
    with patch("app.routers.publications.assets_repo.get", new_callable=AsyncMock, return_value=asset):
        body = await _create(client, source={"type": "asset", "refId": "as-1"})
    assert body["source"]["bookId"] == "book-1" and body["source"]["title"] == "Post LinkedIn"


@pytest.mark.asyncio
async def test_create_rejects_foreign_or_missing_source(client, repo):
    with patch("app.routers.publications.books_repo.get", new_callable=AsyncMock, return_value=_book("other")):
        assert (await client.post(API, json=payload())).status_code == 403
    with patch("app.routers.publications.books_repo.get", new_callable=AsyncMock, return_value=None):
        assert (await client.post(API, json=payload())).status_code == 404


@pytest.mark.asyncio
async def test_create_linked_to_campaign_item(client, repo):
    campaign = {"id": "camp-1", "userId": FAKE_USER_SUB, "items": [{"id": "it-1"}]}
    with patch("app.routers.publications.campaigns_repo.get", new_callable=AsyncMock, return_value=campaign):
        ok = await client.post(API, json=payload(campaignId="camp-1", campaignItemId="it-1"))
        bad_item = await client.post(API, json=payload(campaignId="camp-1", campaignItemId="it-9"))
    assert ok.status_code == 201 and ok.json()["campaignItemId"] == "it-1"
    assert bad_item.status_code == 404
    assert (await client.post(API, json=payload(campaignItemId="it-1"))).status_code == 422


# ── Read / list ───────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_get_foreign_publication_is_forbidden(client, repo):
    body = await _create(client)
    repo.docs[body["id"]]["userId"] = "someone-else"
    assert (await client.get(f"{API}/{body['id']}")).status_code == 403
    assert (await client.get(f"{API}/missing")).status_code == 404


@pytest.mark.asyncio
async def test_list_filters_and_only_own(client, repo):
    await _create(client, channel="linkedin")
    await _create(client, channel="x", content="Corto")
    await _create(client, channel="email", content="<p>Hola</p>", scheduledAt=FUTURE)
    foreign = await _create(client)
    repo.docs[foreign["id"]]["userId"] = "someone-else"

    all_own = (await client.get(API)).json()
    assert all_own["total"] == 3
    assert all_own["items"][0]["channel"] == "email"            # scheduled date sorts first
    assert (await client.get(API, params={"channel": "x"})).json()["total"] == 1
    assert (await client.get(API, params={"status": "scheduled"})).json()["total"] == 1
    assert (await client.get(API, params={"bookId": "book-1"})).json()["total"] == 3
    assert (await client.get(API, params={"status": "bogus"})).status_code == 422


# ── Update ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_schedule_and_unschedule(client, repo):
    body = await _create(client)
    scheduled = (await client.put(f"{API}/{body['id']}", json={"scheduledAt": FUTURE})).json()
    assert scheduled["status"] == "scheduled"
    assert scheduled["scheduledAt"].startswith("2030-03-10T12:30:00")
    back = (await client.put(f"{API}/{body['id']}", json={"scheduledAt": None})).json()
    assert back["status"] == "draft" and back["scheduledAt"] is None
    assert [e["action"] for e in back["history"]] == ["created", "scheduled", "unscheduled"]


@pytest.mark.asyncio
async def test_update_content_is_validated_against_new_channel(client, repo):
    body = await _create(client, content="a" * 500)               # fine on LinkedIn
    resp = await client.put(f"{API}/{body['id']}", json={"channel": "x"})
    assert resp.status_code == 422                                # 500 > 280
    ok = await client.put(f"{API}/{body['id']}", json={"channel": "x", "content": "Versión corta"})
    assert ok.status_code == 200 and ok.json()["characterLimit"] == 280
    last = ok.json()["history"][-1]
    assert (last["action"], last["note"]) == ("updated", "channel, content")


@pytest.mark.asyncio
async def test_update_rejects_past_schedule(client, repo):
    body = await _create(client)
    assert (await client.put(f"{API}/{body['id']}", json={"scheduledAt": PAST})).status_code == 422


@pytest.mark.asyncio
async def test_editing_failed_publication_requeues_it(client, repo):
    body = await _create(client, scheduledAt=FUTURE)
    repo.docs[body["id"]].update(status="failed", error="LinkedIn token expired")
    resp = (await client.put(f"{API}/{body['id']}", json={"content": "Nuevo texto"})).json()
    assert resp["status"] == "scheduled" and resp["error"] is None


@pytest.mark.asyncio
async def test_empty_update_changes_nothing(client, repo):
    body = await _create(client)
    resp = (await client.put(f"{API}/{body['id']}", json={})).json()
    assert resp["history"] == body["history"]


# ── Publish (manual record) ───────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_mark_published_records_url_and_locks_editing(client, repo):
    body = await _create(client, scheduledAt=FUTURE)
    url = "https://www.linkedin.com/feed/update/urn:li:activity:123/"
    assert (await client.post(f"{API}/{body['id']}/publish", json={})).status_code == 409   # not approved yet
    _approve(repo, body["id"])
    resp = await client.post(f"{API}/{body['id']}/publish", json={"externalUrl": url})
    assert resp.status_code == 200
    out = resp.json()
    assert out["status"] == "published" and out["externalUrl"] == url and out["publishedAt"]
    assert out["history"][-1]["action"] == "published"

    assert (await client.post(f"{API}/{body['id']}/publish", json={})).status_code == 409
    assert (await client.put(f"{API}/{body['id']}", json={"content": "x"})).status_code == 409


@pytest.mark.asyncio
async def test_publish_requires_content_and_email_subject(client, repo):
    empty = await _create(client, content="")
    assert (await client.post(f"{API}/{empty['id']}/publish", json={})).status_code == 422

    email = await _create(client, channel="email", content="<p>Hola</p>")
    assert (await client.post(f"{API}/{email['id']}/publish", json={})).status_code == 422
    await client.put(f"{API}/{email['id']}", json={"subject": "Novedades de octubre"})
    _approve(repo, email["id"])
    assert (await client.post(f"{API}/{email['id']}/publish", json={})).status_code == 200


@pytest.mark.asyncio
async def test_publish_rejects_future_date_and_bad_url(client, repo):
    body = await _create(client)
    _approve(repo, body["id"])
    assert (await client.post(f"{API}/{body['id']}/publish", json={"publishedAt": FUTURE})).status_code == 422
    assert (await client.post(f"{API}/{body['id']}/publish", json={"externalUrl": "not a url"})).status_code == 422


# ── Delete ────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_delete(client, repo):
    body = await _create(client)
    assert (await client.delete(f"{API}/{body['id']}")).status_code == 204
    assert body["id"] not in repo.docs
    assert (await client.delete(f"{API}/{body['id']}")).status_code == 404


# ── Adapt with AI (enqueue) ───────────────────────────────────────────────────
RICH_CHAPTERS = [{"id": "ch-1", "orderIndex": 0, "title": "Por qué ahora",
                  "content": "<p>" + "La IA permite priorizar cuentas B2B con datos reales. " * 12 + "</p>"}]


@pytest.fixture
def adapt_env(repo):
    jobs = FakeRepo(prefix="job")

    async def create_job(job_type, user_id, metadata=None):
        return await jobs.create({"type": job_type, "userId": user_id, "status": "pending",
                                  "metadata": metadata or {}})

    jobs.create_job = create_job
    jobs.ACTIVE_JOB_STALE_AFTER = timedelta(minutes=20)
    delay = MagicMock()
    with (
        patch("app.routers.publications.jobs_repo", jobs),
        patch("app.routers.publications.books_repo.get_chapters", new_callable=AsyncMock, return_value=RICH_CHAPTERS),
        patch("app.routers.publications.task_adapt_publication.delay", delay),
    ):
        yield jobs, delay


@pytest.mark.asyncio
async def test_adapt_enqueues_job_with_source_and_options(client, repo, adapt_env):
    jobs, delay = adapt_env
    body = await _create(client, channel="x", content="")
    resp = await client.post(f"{API}/{body['id']}/adapt",
                             json={"language": "en", "tone": "conversational", "instructions": "  Menciona el webinar  "})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    assert jobs.docs[job_id]["type"] == "publication_adapt"
    assert jobs.docs[job_id]["metadata"] == {"publicationId": body["id"], "channel": "x"}
    assert repo.docs[body["id"]]["adaptJobId"] == job_id
    args = delay.call_args.args
    assert args[0] == job_id and args[1] == body["id"]
    assert "Por qué ahora" in args[2]                                   # book context with chapters
    assert args[3] == {"language": "English", "tone": "conversational", "instructions": "Menciona el webinar"}


@pytest.mark.asyncio
async def test_adapt_reuses_running_job(client, repo, adapt_env):
    jobs, delay = adapt_env
    body = await _create(client)
    first = (await client.post(f"{API}/{body['id']}/adapt", json={})).json()["job_id"]
    second = (await client.post(f"{API}/{body['id']}/adapt", json={})).json()["job_id"]
    assert first == second and delay.call_count == 1

    jobs.docs[first]["status"] = "completed"                            # finished → a new one is allowed
    third = (await client.post(f"{API}/{body['id']}/adapt", json={})).json()["job_id"]
    assert third != first and delay.call_count == 2


@pytest.mark.asyncio
async def test_adapt_ignores_stale_job(client, repo, adapt_env):
    jobs, delay = adapt_env
    body = await _create(client)
    first = (await client.post(f"{API}/{body['id']}/adapt", json={})).json()["job_id"]
    jobs.docs[first]["updatedAt"] = datetime.now(timezone.utc) - timedelta(hours=1)
    second = (await client.post(f"{API}/{body['id']}/adapt", json={})).json()["job_id"]
    assert second != first


@pytest.mark.asyncio
async def test_adapt_rejects_published_and_thin_source(client, repo, adapt_env):
    body = await _create(client)
    _approve(repo, body["id"])
    await client.post(f"{API}/{body['id']}/publish", json={})
    assert (await client.post(f"{API}/{body['id']}/adapt", json={})).status_code == 409

    other = await _create(client)
    with patch("app.routers.publications.books_repo.get_chapters", new_callable=AsyncMock, return_value=[]):
        resp = await client.post(f"{API}/{other['id']}/adapt", json={})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_adapt_when_source_was_deleted(client, repo, adapt_env):
    body = await _create(client)
    with patch("app.routers.publications.books_repo.get", new_callable=AsyncMock, return_value=None):
        assert (await client.post(f"{API}/{body['id']}/adapt", json={})).status_code == 404


@pytest.mark.asyncio
async def test_adapt_from_chapter_uses_chapter_text(client, repo, adapt_env):
    _, delay = adapt_env
    body = await _create(client, source={"type": "chapter", "refId": "ch-1", "bookId": "book-1"})
    assert (await client.post(f"{API}/{body['id']}/adapt", json={})).status_code == 202
    assert "SOURCE CHAPTER: Por qué ahora" in delay.call_args.args[2]
