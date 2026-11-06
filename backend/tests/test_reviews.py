"""Tests for content review (RF-MKT-05): approve / reject before publishing,
approval tied to one version of the content, and editing AI assets."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.services import review
from app.services.review import ReviewDecision
from tests.conftest import FAKE_USER_SUB
from tests.test_library import FakeRepo

API = "/api/v1/reviews"


def _decide(kind, doc, decision, note=None):
    return review.decide(kind, doc, decision, note, FAKE_USER_SUB, "Test User")


# ── Service ───────────────────────────────────────────────────────────────────
class TestService:
    def test_new_content_is_pending(self):
        eff = review.effective("asset", {"title": "T", "content": "<p>x</p>"})
        assert eff["status"] == "pending" and eff["lastDecision"] is None and eff["history"] == []

    def test_approval_applies_to_that_version_only(self):
        doc = {"title": "T", "content": "<p>v1</p>"}
        doc["review"] = _decide("asset", doc, ReviewDecision.approve, "ok")
        assert review.is_approved("asset", doc)

        edited = {**doc, "content": "<p>v2</p>"}
        eff = review.effective("asset", edited)
        assert eff["status"] == "pending"
        assert eff["changedSinceDecision"] is True
        assert eff["lastDecision"] == "approved"           # still shown for context
        assert not review.is_approved("asset", edited)

    def test_whitespace_only_changes_keep_the_decision(self):
        doc = {"title": "T", "content": "<p>v1</p>"}
        doc["review"] = _decide("asset", doc, ReviewDecision.approve)
        assert review.is_approved("asset", {**doc, "content": "  <p>v1</p>\n"})

    def test_publication_hash_covers_channel_and_subject(self):
        doc = {"channel": "email", "title": "T", "content": "Hola", "subject": "A"}
        doc["review"] = _decide("publication", doc, ReviewDecision.approve)
        assert not review.is_approved("publication", {**doc, "subject": "B"})
        assert not review.is_approved("publication", {**doc, "channel": "blog"})

    def test_reject_needs_reason_and_reopen_needs_decision(self):
        doc = {"title": "T", "content": "x"}
        with pytest.raises(ValueError, match="motivo"):
            _decide("asset", doc, ReviewDecision.reject, "   ")
        with pytest.raises(ValueError, match="pendiente"):
            _decide("asset", doc, ReviewDecision.reopen)
        with pytest.raises(ValueError, match="contenido"):
            _decide("asset", {"title": "T", "content": " "}, ReviewDecision.approve)

    def test_history_accumulates_and_is_capped(self):
        doc = {"title": "T", "content": "x"}
        for i in range(review.MAX_HISTORY + 5):
            doc["review"] = _decide("asset", doc, ReviewDecision.reject if i % 2 else ReviewDecision.approve, f"n{i}")
        hist = review.effective("asset", doc)["history"]
        assert len(hist) == review.MAX_HISTORY
        assert hist[-1]["note"] == f"n{review.MAX_HISTORY + 4}"


# ── Router ────────────────────────────────────────────────────────────────────
@pytest.fixture
def repos():
    r = {"assets": FakeRepo("asset"), "pubs": FakeRepo("pub"), "queue": FakeRepo("queue")}
    r["assets"].seed(id="a1", type="article", title="Artículo", content="<p>Texto</p>",
                     status="ready", mimeType="text/html")
    r["assets"].seed(id="posts", type="social_post", title="Posts", status="ready", mimeType="application/json",
                     content=json.dumps([{"platform": "linkedin", "content": "Hola LinkedIn", "characterCount": 13},
                                         {"platform": "twitter", "content": "Hola X", "characterCount": 6}]))
    r["assets"].seed(id="info", type="infographic", title="Info", status="ready", content="{}")
    r["assets"].seed(id="other", userId="someone-else", type="article", title="Ajeno",
                     content="<p>x</p>", status="ready")
    r["pubs"].seed(id="p1", channel="linkedin", title="Post", content="Lanzamos", status="draft",
                   source={"type": "book", "refId": "b1", "bookId": "b1"}, history=[])
    chapters = [{"id": "c1", "title": "Intro", "content": "<p>Cap</p>", "status": "generated"}]

    async def update_chapter(book_id, chapter_id, data):
        chapters[0].update(data)
        return dict(chapters[0])

    with (
        patch("app.routers.reviews.assets_repo", r["assets"]),
        patch("app.routers.reviews.publications_repo", r["pubs"]),
        patch("app.routers.reviews.review_queue_repo", r["queue"]),
        patch("app.routers.reviews.books_repo.get", new_callable=AsyncMock,
              return_value={"id": "b1", "userId": FAKE_USER_SUB, "title": "Libro"}),
        patch("app.routers.reviews.books_repo.get_chapters", new_callable=AsyncMock, side_effect=lambda b: [dict(c) for c in chapters]),
        patch("app.routers.reviews.books_repo.update_chapter", new_callable=AsyncMock, side_effect=update_chapter),
        patch("app.routers.assets.assets_repo", r["assets"]),
        patch("app.routers.publications.publications_repo", r["pubs"]),
    ):
        r["chapters"] = chapters
        yield r


class TestReviewEndpoint:
    async def test_approve_reject_reopen_asset(self, client, repos):
        resp = await client.post(f"{API}/asset/a1", json={"decision": "approve", "note": "Listo"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "approved"
        assert resp.json()["decidedByName"] == "Test User"

        resp = await client.post(f"{API}/asset/a1", json={"decision": "reject", "note": "Falta el CTA"})
        assert resp.json()["status"] == "rejected" and resp.json()["note"] == "Falta el CTA"

        resp = await client.post(f"{API}/asset/a1", json={"decision": "reopen"})
        body = resp.json()
        assert body["status"] == "pending"
        assert [e["action"] for e in body["history"]] == ["approve", "reject", "reopen"]

        got = (await client.get("/api/v1/assets/a1")).json()
        assert got["review"]["status"] == "pending"

    async def test_reject_requires_reason(self, client, repos):
        assert (await client.post(f"{API}/asset/a1", json={"decision": "reject"})).status_code == 422

    async def test_chapter_needs_book_and_is_listed_with_review(self, client, repos):
        assert (await client.post(f"{API}/chapter/c1", json={"decision": "approve"})).status_code == 422
        resp = await client.post(f"{API}/chapter/c1", json={"decision": "approve", "bookId": "b1"})
        assert resp.status_code == 200 and resp.json()["status"] == "approved"
        assert repos["chapters"][0]["review"]["status"] == "approved"
        assert (await client.post(f"{API}/chapter/zz", json={"decision": "approve", "bookId": "b1"})).status_code == 404

    async def test_foreign_or_missing_items(self, client, repos):
        assert (await client.post(f"{API}/asset/other", json={"decision": "approve"})).status_code == 403
        assert (await client.post(f"{API}/asset/nope", json={"decision": "approve"})).status_code == 404
        assert (await client.post(f"{API}/book/a1", json={"decision": "approve"})).status_code == 422

    async def test_publish_flow_needs_current_version_approved(self, client, repos):
        pub_api = "/api/v1/publications/p1"
        assert (await client.post(f"{pub_api}/publish", json={})).status_code == 409

        await client.post(f"{API}/publication/p1", json={"decision": "approve"})
        got = (await client.get(pub_api)).json()
        assert got["review"]["status"] == "approved"

        # editing after the approval sends it back to review
        await client.put(pub_api, json={"content": "Lanzamos hoy"})
        got = (await client.get(pub_api)).json()
        assert got["review"]["status"] == "pending" and got["review"]["changedSinceDecision"]
        assert (await client.post(f"{pub_api}/publish", json={})).status_code == 409

        await client.post(f"{API}/publication/p1", json={"decision": "approve"})
        assert (await client.post(f"{pub_api}/publish", json={})).status_code == 200
        # a published piece cannot be rejected afterwards
        resp = await client.post(f"{API}/publication/p1", json={"decision": "reject", "note": "tarde"})
        assert resp.status_code == 409


# ── Editing AI assets ─────────────────────────────────────────────────────────
class TestAssetEdit:
    async def test_edit_html_invalidates_approval(self, client, repos):
        await client.post(f"{API}/asset/a1", json={"decision": "approve"})
        resp = await client.put("/api/v1/assets/a1/content",
                                json={"title": "  Nuevo   título ", "content": "<p>Texto revisado</p>"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["title"] == "Nuevo título"
        assert body["content"] == "<p>Texto revisado</p>"
        assert body["review"]["status"] == "pending" and body["review"]["lastDecision"] == "approved"

    async def test_edit_social_posts_by_platform(self, client, repos):
        resp = await client.put("/api/v1/assets/posts/content",
                                json={"posts": [{"platform": "LinkedIn", "content": " Texto nuevo "}]})
        assert resp.status_code == 200, resp.text
        posts = json.loads(resp.json()["content"])
        assert posts[0] == {"platform": "linkedin", "content": "Texto nuevo", "characterCount": 11}
        assert posts[1]["content"] == "Hola X"

    @pytest.mark.parametrize("asset_id, payload, code", [
        ("posts", {"posts": [{"platform": "tiktok", "content": "x"}]}, 422),
        ("posts", {"posts": [{"platform": "twitter", "content": "   "}]}, 422),
        ("posts", {"content": "<p>x</p>"}, 422),
        ("a1", {"posts": [{"platform": "linkedin", "content": "x"}]}, 422),
        ("a1", {"content": "   "}, 422),
        ("a1", {}, 422),
        ("a1", {"content": "<p>a</p>", "posts": [{"platform": "x", "content": "b"}]}, 422),
        ("info", {"content": "<p>x</p>"}, 422),
        ("other", {"content": "<p>x</p>"}, 403),
        ("nope", {"content": "<p>x</p>"}, 404),
    ])
    async def test_invalid_edits(self, client, repos, asset_id, payload, code):
        resp = await client.put(f"/api/v1/assets/{asset_id}/content", json=payload)
        assert resp.status_code == code, resp.text

    async def test_cannot_edit_while_generating(self, client, repos):
        repos["assets"].docs["a1"]["status"] = "generating"
        assert (await client.put("/api/v1/assets/a1/content", json={"content": "<p>x</p>"})).status_code == 409


async def test_chapter_list_includes_review(client):
    chapters = [{"id": "c1", "title": "Intro", "content": "<p>x</p>",
                 "updatedAt": datetime(2026, 1, 1, tzinfo=timezone.utc)}]
    with (
        patch("app.routers.books._get_book_for_user", new_callable=AsyncMock),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=chapters),
    ):
        resp = await client.get("/api/v1/books/b1/chapters")
    assert resp.status_code == 200
    assert resp.json()[0]["review"]["status"] == "pending"
