"""Tests for the approval workflow with roles (RF-MKT-10): redactor → revisor →
aprobador, separation of duties, the shared review queue and publishing."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.dependencies.auth import CurrentUser, get_current_user
from app.services import review
from app.services.review import ReviewDecision as D, ReviewPermissionError
from tests.conftest import _fake_current_user
from tests.test_library import FakeRepo

API = "/api/v1/reviews"
WRITER, REVIEWER, APPROVER = "u-writer", "u-reviewer", "u-approver"
USERS = {
    WRITER:   ("Rita Redactora", ["redactor"]),
    REVIEWER: ("Rubén Revisor", ["revisor"]),
    APPROVER: ("Ana Aprobadora", ["aprobador", "offline_access"]),
    "u-both": ("Bea Ambos", ["revisor", "aprobador"]),
    "u-solo": ("Sol Individual", ["nd-user"]),
}


# ── Service: transition rules ─────────────────────────────────────────────────
def _do(doc, decision, sub, note=None):
    name, roles = USERS[sub]
    doc["review"] = review.decide("asset", doc, decision, note, sub, name, roles=roles)
    return doc["review"]["status"]


def _doc():
    return {"userId": WRITER, "title": "T", "content": "<p>x</p>"}


class TestRules:
    def test_full_happy_path_records_who_did_what(self):
        doc = _doc()
        assert _do(doc, D.submit, WRITER) == "in_review"
        assert _do(doc, D.review, REVIEWER, "Bien") == "reviewed"
        assert _do(doc, D.approve, APPROVER) == "approved"
        eff = review.effective("asset", doc)
        assert eff["submittedByName"] == "Rita Redactora" and eff["reviewedByName"] == "Rubén Revisor"
        assert eff["decidedByName"] == "Ana Aprobadora"
        assert [h["action"] for h in eff["history"]] == ["submit", "review", "approve"]
        assert [h["status"] for h in eff["history"]] == ["in_review", "reviewed", "approved"]
        assert review.is_approved("asset", doc)

    @pytest.mark.parametrize("sub, decision", [
        (REVIEWER, D.submit),            # only the author submits
        (APPROVER, D.review),            # needs revisor
        (REVIEWER, D.approve),           # needs aprobador
        (WRITER, D.review),              # writer has no reviewer role
    ], ids=["submit-ajeno", "aprobador-revisa", "revisor-aprueba", "redactor-revisa"])
    def test_roles_are_enforced(self, sub, decision):
        doc = _doc()
        if decision != D.submit:
            _do(doc, D.submit, WRITER)
        with pytest.raises(ReviewPermissionError):
            _do(doc, decision, sub, "x")

    def test_nobody_reviews_or_approves_own_content(self):
        doc = {"userId": "u-both", "title": "T", "content": "x"}
        name, roles = USERS["u-both"]
        with pytest.raises(ReviewPermissionError, match="redactor"):
            review.decide("asset", doc, D.submit, None, "u-both", name, roles=roles)
        doc = {"userId": "u-both", "title": "T", "content": "x",
               "review": {"status": "in_review", "contentHash": review.content_hash("asset", {"title": "T", "content": "x"})}}
        with pytest.raises(ReviewPermissionError, match="propio"):
            review.decide("asset", doc, D.review, None, "u-both", name, roles=roles)

    def test_the_reviewer_cannot_also_approve(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        _do(doc, D.review, "u-both")
        with pytest.raises(ReviewPermissionError, match="otra persona"):
            _do(doc, D.approve, "u-both")
        assert _do(doc, D.approve, APPROVER) == "approved"

    def test_approval_needs_the_review_step(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        with pytest.raises(ValueError, match="revisado"):
            _do(doc, D.approve, APPROVER)

    def test_request_changes_then_resubmit(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        with pytest.raises(ValueError, match="cambios"):
            _do(doc, D.request_changes, REVIEWER, "  ")
        assert _do(doc, D.request_changes, REVIEWER, "Falta el CTA") == "changes_requested"
        assert _do(doc, D.submit, WRITER) == "in_review"
        _do(doc, D.review, REVIEWER)
        with pytest.raises(ReviewPermissionError):           # reviewed: now it is the approver's turn
            _do(doc, D.request_changes, REVIEWER, "otra")
        assert _do(doc, D.request_changes, APPROVER, "Ajusta el tono") == "changes_requested"

    def test_reject_needs_reason_and_reviewed_stage(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        _do(doc, D.review, REVIEWER)
        with pytest.raises(ValueError, match="motivo"):
            _do(doc, D.reject, APPROVER)
        assert _do(doc, D.reject, APPROVER, "No va con la marca") == "rejected"
        with pytest.raises(ValueError):                       # rejected: edit first
            _do(doc, D.submit, WRITER)

    def test_withdraw_and_revoke(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        assert _do(doc, D.reopen, WRITER) == "pending"       # author withdraws
        _do(doc, D.submit, WRITER)
        _do(doc, D.review, REVIEWER)
        _do(doc, D.approve, APPROVER)
        with pytest.raises(ReviewPermissionError):
            _do(doc, D.reopen, WRITER)                        # the author cannot revoke an approval
        assert _do(doc, D.reopen, APPROVER) == "pending"      # an approver can

    def test_editing_at_any_stage_sends_it_back_to_draft(self):
        doc = _doc()
        _do(doc, D.submit, WRITER)
        _do(doc, D.review, REVIEWER)
        doc["content"] = "<p>otro</p>"
        eff = review.effective("asset", doc)
        assert eff["status"] == "pending" and eff["changedSinceDecision"] and eff["lastDecision"] == "reviewed"
        with pytest.raises(ValueError):
            _do(doc, D.approve, APPROVER)
        assert _do(doc, D.submit, WRITER) == "in_review"
        assert review.effective("asset", doc)["reviewedByName"] is None

    def test_individual_mode_keeps_direct_approval(self):
        doc = {"userId": "u-solo", "title": "T", "content": "x"}
        assert _do(doc, D.approve, "u-solo") == "approved"
        other = _doc()
        with pytest.raises(ReviewPermissionError):
            _do(other, D.approve, "u-solo")

    def test_individual_mode_no_repeat_after_decision(self):
        """Once approved/rejected, the same button must not come back (only the way out)."""
        solo_actor = review.Actor.of("u-solo", *USERS["u-solo"])
        doc = {"userId": "u-solo", "title": "T", "content": "x"}
        assert _do(doc, D.approve, "u-solo") == "approved"
        acts = review.allowed_actions("asset", doc, solo_actor, "u-solo")
        assert "approve" not in acts and "reopen" in acts
        with pytest.raises(ValueError):
            _do(doc, D.approve, "u-solo")
        assert _do(doc, D.reject, "u-solo", "no calza con la marca") == "rejected"
        acts = review.allowed_actions("asset", doc, solo_actor, "u-solo")
        assert "reject" not in acts and "approve" in acts

    def test_allowed_actions_per_role(self):
        doc = _doc()
        actor = lambda sub: review.Actor.of(sub, *USERS[sub])  # noqa: E731
        assert review.allowed_actions("asset", doc, actor(WRITER), WRITER) == ["submit"]
        _do(doc, D.submit, WRITER)
        assert review.allowed_actions("asset", doc, actor(WRITER), WRITER) == ["reopen"]
        assert review.allowed_actions("asset", doc, actor(REVIEWER), WRITER) == ["review", "request_changes"]
        assert review.allowed_actions("asset", doc, actor(APPROVER), WRITER) == []
        _do(doc, D.review, REVIEWER)
        assert review.allowed_actions("asset", doc, actor(APPROVER), WRITER) == \
            ["request_changes", "approve", "reject"]
        solo = {"userId": "u-solo", "title": "T", "content": "x"}
        assert set(review.allowed_actions("asset", solo, actor("u-solo"), "u-solo")) == {"submit", "approve", "reject"}


# ── Router: three users, shared queue ─────────────────────────────────────────
@pytest.fixture
def as_user(app):
    def switch(sub):
        name, roles = USERS[sub]
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(sub=sub, name=name, roles=roles)
    yield switch
    app.dependency_overrides[get_current_user] = _fake_current_user


@pytest.fixture
def repos():
    r = {"assets": FakeRepo("asset"), "pubs": FakeRepo("pub"), "queue": FakeRepo("queue")}
    r["assets"].seed(id="a1", userId=WRITER, type="article", title="Artículo", content="<p>Texto</p>",
                     status="ready", mimeType="text/html")
    r["assets"].seed(id="a2", userId=WRITER, type="article", title="Borrador", content="<p>B</p>", status="ready")
    r["pubs"].seed(id="p1", userId=WRITER, channel="linkedin", title="Post", content="Lanzamos", status="draft",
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
              return_value={"id": "b1", "userId": WRITER, "title": "Guía B2B"}),
        patch("app.routers.reviews.books_repo.get_chapters", new_callable=AsyncMock,
              side_effect=lambda b: [dict(c) for c in chapters]),
        patch("app.routers.reviews.books_repo.update_chapter", new_callable=AsyncMock, side_effect=update_chapter),
        patch("app.routers.publications.publications_repo", r["pubs"]),
    ):
        r["chapters"] = chapters
        yield r


async def _post(client, path, decision, note=None, **extra):
    return await client.post(f"{API}/{path}", json={"decision": decision, "note": note, **extra})


async def test_profile(client, repos, as_user):
    as_user(APPROVER)
    body = (await client.get(f"{API}/me")).json()
    assert body == {"mode": "roles", "roles": ["aprobador"], "queueStatuses": ["reviewed"]}
    as_user("u-solo")
    assert (await client.get(f"{API}/me")).json()["mode"] == "individual"


async def test_drafts_stay_private_until_submitted(client, repos, as_user):
    as_user(REVIEWER)
    assert (await client.get(f"{API}/asset/a1")).status_code == 403
    assert (await _post(client, "asset/a1", "review")).status_code == 403
    assert (await client.get(f"{API}/queue")).json()["items"] == []


async def test_end_to_end_with_queue_and_publish(client, repos, as_user):
    as_user(WRITER)
    r = await _post(client, "publication/p1", "submit")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_review" and r.json()["actions"] == ["reopen"]
    mine = (await client.get(f"{API}/queue", params={"scope": "mine"})).json()["items"]
    assert [(i["id"], i["status"], i["isOwner"]) for i in mine] == [("p1", "in_review", True)]

    as_user(APPROVER)                                  # not their turn yet
    assert (await client.get(f"{API}/queue")).json()["items"] == []

    as_user(REVIEWER)
    todo = (await client.get(f"{API}/queue")).json()["items"]
    assert [(i["kind"], i["id"], i["detail"], i["ownerName"]) for i in todo] == \
        [("publication", "p1", "linkedin", "Rita Redactora")]
    item = (await client.get(f"{API}/publication/p1")).json()
    assert item["content"] == "Lanzamos" and item["isOwner"] is False
    assert item["review"]["actions"] == ["review", "request_changes"]
    assert (await _post(client, "publication/p1", "review", "Todo ok")).json()["status"] == "reviewed"
    assert (await client.get(f"{API}/queue")).json()["items"] == []

    as_user(APPROVER)
    assert [i["id"] for i in (await client.get(f"{API}/queue")).json()["items"]] == ["p1"]
    r = await _post(client, "publication/p1", "approve")
    assert r.json()["status"] == "approved" and r.json()["reviewedByName"] == "Rubén Revisor"
    assert (await client.get(f"{API}/queue")).json()["items"] == []
    assert repos["queue"].docs == {}

    as_user(WRITER)
    assert (await client.post("/api/v1/publications/p1/publish", json={})).status_code == 200


async def test_publish_blocked_until_the_approver_signs(client, repos, as_user):
    as_user(WRITER)
    await _post(client, "publication/p1", "submit")
    as_user(REVIEWER)
    await _post(client, "publication/p1", "review")
    as_user(WRITER)
    assert (await client.post("/api/v1/publications/p1/publish", json={})).status_code == 409
    assert (await _post(client, "publication/p1", "approve")).status_code == 403   # cannot self-approve


async def test_changes_requested_reaches_the_writer(client, repos, as_user):
    as_user(WRITER)
    await _post(client, "chapter/c1", "submit", bookId="b1")
    as_user(REVIEWER)
    todo = (await client.get(f"{API}/queue")).json()["items"]
    assert todo[0]["detail"] == "Guía B2B" and todo[0]["bookId"] == "b1"
    assert (await _post(client, "chapter/c1", "request_changes", bookId="b1")).status_code == 422
    r = await _post(client, "chapter/c1", "request_changes", "Agrega un ejemplo", bookId="b1")
    assert r.json()["status"] == "changes_requested"
    assert (await client.get(f"{API}/queue")).json()["items"] == []
    as_user(WRITER)
    item = (await client.get(f"{API}/chapter/c1", params={"bookId": "b1"})).json()
    assert item["review"]["note"] == "Agrega un ejemplo" and item["review"]["actions"] == ["submit"]


async def test_queue_drops_entries_edited_after_submission(client, repos, as_user):
    as_user(WRITER)
    await _post(client, "asset/a1", "submit")
    await _post(client, "asset/a2", "submit")
    repos["assets"].docs["a1"]["content"] = "<p>Editado</p>"      # edit voids the submission
    del repos["assets"].docs["a2"]                                 # deleted piece
    as_user(REVIEWER)
    assert (await client.get(f"{API}/queue")).json()["items"] == []
    assert repos["queue"].docs == {}
    assert (await client.get(f"{API}/asset/a1")).status_code == 403   # back to a private draft


async def test_wrong_stage_and_published_rules(client, repos, as_user):
    as_user(WRITER)
    await _post(client, "asset/a1", "submit")
    assert (await _post(client, "asset/a1", "submit")).status_code == 422
    as_user(APPROVER)
    assert (await _post(client, "asset/a1", "approve")).status_code == 422          # not reviewed yet
    assert (await _post(client, "asset/a1", "review")).status_code == 403           # not a reviewer
    repos["pubs"].docs["p1"]["status"] = "published"
    as_user(WRITER)
    assert (await _post(client, "publication/p1", "submit")).status_code == 409
