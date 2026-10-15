"""
Editing an existing book must never duplicate its chapters.

  - POST /chapters/generate refuses (409) when chapters exist unless replace=true
  - the task replaces the old outline (originals + derived) after the LLM succeeds
  - an LLM failure keeps the old chapters
  - deleting an original chapter cascades to its translations / variants
  - content/generate with onlyMissing writes just the chapters without content
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import fake_book, fake_chapter, fake_job

API = "/api/v1/books"


def _chapters():
    return [
        fake_chapter({"id": "c1", "orderIndex": 0}),
        fake_chapter({"id": "c2", "orderIndex": 1, "contentAvailable": False, "content": ""}),
        fake_chapter({"id": "c1-en", "sourceChapterId": "c1", "language": "English"}),
        fake_chapter({"id": "c1-seg", "sourceChapterId": "c1", "segmentLabel": "CFO"}),
    ]


@pytest.mark.asyncio
async def test_generate_outline_refuses_when_chapters_exist(client):
    delay = patch("app.routers.books.task_generate_chapters.delay")
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.books.jobs_repo.create_job", new_callable=AsyncMock) as create,
        delay as delay_mock,
    ):
        resp = await client.post(f"{API}/book-001/chapters/generate", json={"chapterCount": 4})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "CHAPTERS_EXIST"
    assert detail["chapters"] == 2            # originals only
    create.assert_not_awaited()
    delay_mock.assert_not_called()


@pytest.mark.asyncio
async def test_generate_outline_with_replace_enqueues(client):
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.books.jobs_repo.create_job", new_callable=AsyncMock, return_value=fake_job()),
        patch("app.routers.books.task_generate_chapters.delay") as delay_mock,
    ):
        resp = await client.post(f"{API}/book-001/chapters/generate",
                                 json={"chapterCount": 4, "replace": True})
    assert resp.status_code == 202
    assert delay_mock.call_args.args[3] == 4


def _run_task(existing, llm):
    from app.workers.tasks import content_tasks as ct
    store = {c["id"]: c for c in existing}

    async def create_chapter(book_id, data):
        doc = {"id": f"new-{len(store)}", **data}
        store[doc["id"]] = doc
        return doc

    async def delete_chapter(book_id, cid):
        store.pop(cid, None)

    with (
        patch.object(ct.gemini_service, "generate_chapters", llm),
        patch.object(ct.books_repo, "create_chapter", side_effect=create_chapter),
        patch.object(ct.books_repo, "delete_chapter", side_effect=delete_chapter),
        patch.object(ct.books_repo, "get_chapters", new_callable=AsyncMock,
                     side_effect=lambda _id: list(store.values())),
        patch.object(ct.books_repo, "update", new_callable=AsyncMock) as update,
        patch.object(ct.jobs_repo, "update_progress", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "complete_job", new_callable=AsyncMock),
        patch.object(ct.jobs_repo, "fail_job", new_callable=AsyncMock),
    ):
        try:
            ct.task_generate_chapters.run("job-1", "book-001", fake_book(), 3)
        except Exception:
            pass
    return store, update


def test_task_replaces_old_outline_instead_of_appending(app):
    llm = AsyncMock(return_value=[{"title": f"N{i}"} for i in range(3)])
    store, update = _run_task(_chapters(), llm)
    titles = sorted(c["title"] for c in store.values())
    assert titles == ["N0", "N1", "N2"]                      # no old originals, no orphans
    assert [c["orderIndex"] for c in sorted(store.values(), key=lambda c: c["orderIndex"])] == [0, 1, 2]
    update.assert_awaited_with("book-001", {"status": "outlined", "chapterCount": 3})


def test_task_keeps_old_chapters_when_llm_fails(app):
    llm = AsyncMock(side_effect=RuntimeError("LLM down"))
    store, _ = _run_task(_chapters(), llm)
    assert set(store) == {"c1", "c2", "c1-en", "c1-seg"}


@pytest.mark.asyncio
async def test_delete_original_chapter_cascades_to_derived(client):
    deleted = []
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.books.books_repo.delete_chapter", new_callable=AsyncMock,
              side_effect=lambda b, c: deleted.append(c)),
    ):
        resp = await client.delete(f"{API}/book-001/chapters/c1")
    assert resp.status_code == 204
    assert sorted(deleted) == ["c1", "c1-en", "c1-seg"]


@pytest.mark.asyncio
async def test_generate_content_only_missing(client):
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=_chapters()),
        patch("app.routers.books.jobs_repo.find_active_job", new_callable=AsyncMock, return_value=None),
        patch("app.routers.books.jobs_repo.create_job", new_callable=AsyncMock, return_value=fake_job()),
        patch("app.routers.books.task_generate_all_content.delay") as delay_mock,
    ):
        resp = await client.post(f"{API}/book-001/content/generate", json={"onlyMissing": True})
    assert resp.status_code == 202
    assert [c["id"] for c in delay_mock.call_args.args[3]] == ["c2"]


@pytest.mark.asyncio
async def test_generate_content_only_missing_nothing_to_do(client):
    full = [fake_chapter({"id": "c1"})]
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock, return_value=full),
        patch("app.routers.books.task_generate_all_content.delay") as delay_mock,
    ):
        resp = await client.post(f"{API}/book-001/content/generate", json={"onlyMissing": True})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "NOTHING_TO_GENERATE"
    delay_mock.assert_not_called()
