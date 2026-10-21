"""A book becomes "generated" once every original chapter has content, even when
the chapters were written one at a time (regenerate / manual save). Before, only
"generate all content" updated the status, so a complete book stayed "outlined"."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import fake_book, fake_chapter

API = "/api/v1/books"


def _chapters(*contents, variant_content=""):
    chs = [fake_chapter({"id": f"c{i}", "orderIndex": i, "content": c}) for i, c in enumerate(contents)]
    chs.append(fake_chapter({"id": "c0-en", "sourceChapterId": "c0", "content": variant_content}))
    return chs


def _repo_patches(chapters, book):
    from app.services.firestore_service import books_repo
    update = AsyncMock()
    return update, (
        patch.object(books_repo, "get_chapters", AsyncMock(return_value=chapters)),
        patch.object(books_repo, "get", AsyncMock(return_value=book)),
        patch.object(books_repo, "update", update),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["outlined", "draft"])
async def test_complete_book_becomes_generated(app, status):
    from app.services.firestore_service import books_repo
    update, ps = _repo_patches(_chapters("<p>Uno</p>", "<p>Dos</p>"), fake_book({"status": status}))
    with ps[0], ps[1], ps[2]:
        assert await books_repo.mark_generated_if_complete("book-001") is True
    update.assert_awaited_once_with("book-001", {"status": "generated"})


@pytest.mark.asyncio
@pytest.mark.parametrize("contents", [
    ("<p>Uno</p>", ""),            # a chapter without content
    ("<p>Uno</p>", "<p></p>"),     # empty editor markup is not content
    (),                             # no chapters at all
])
async def test_incomplete_book_is_left_alone(app, contents):
    from app.services.firestore_service import books_repo
    update, ps = _repo_patches(_chapters(*contents) if contents else [], fake_book({"status": "outlined"}))
    with ps[0], ps[1], ps[2]:
        assert await books_repo.mark_generated_if_complete("book-001") is False
    update.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_variant_does_not_block_and_published_is_kept(app):
    from app.services.firestore_service import books_repo
    # translations / variants are ignored; originals are complete
    update, ps = _repo_patches(_chapters("<p>Uno</p>", variant_content=""), fake_book({"status": "outlined"}))
    with ps[0], ps[1], ps[2]:
        assert await books_repo.mark_generated_if_complete("book-001") is True
    # a published book never goes back to "generated"
    update, ps = _repo_patches(_chapters("<p>Uno</p>"), fake_book({"status": "published"}))
    with ps[0], ps[1], ps[2]:
        assert await books_repo.mark_generated_if_complete("book-001") is False
    update.assert_not_awaited()


# ── Callers ───────────────────────────────────────────────────────────────────
def test_single_chapter_task_refreshes_book_status(app):
    from app.workers.tasks import content_tasks as ct
    mark = AsyncMock(return_value=True)
    with (
        patch.object(ct, "_write_chapter", return_value={"content": "<p>Nuevo</p>", "status": "generated"}),
        patch.object(ct, "_book_outline", return_value=[]),
        patch.object(ct.books_repo, "update_chapter", AsyncMock(return_value={"id": "c1"})),
        patch.object(ct.books_repo, "mark_generated_if_complete", mark),
        patch.object(ct.jobs_repo, "update_progress", AsyncMock()),
        patch.object(ct.jobs_repo, "complete_job", AsyncMock()) as complete,
    ):
        ct.task_generate_single_chapter.run("job-1", "book-001", fake_book(), fake_chapter({"id": "c1"}))
    mark.assert_awaited_once_with("book-001")
    complete.assert_awaited_once()


def test_single_chapter_job_completes_even_if_status_refresh_fails(app):
    from app.workers.tasks import content_tasks as ct
    with (
        patch.object(ct, "_write_chapter", return_value={"content": "<p>Nuevo</p>"}),
        patch.object(ct, "_book_outline", return_value=[]),
        patch.object(ct.books_repo, "update_chapter", AsyncMock(return_value={"id": "c1"})),
        patch.object(ct.books_repo, "mark_generated_if_complete", AsyncMock(side_effect=RuntimeError("boom"))),
        patch.object(ct.jobs_repo, "update_progress", AsyncMock()),
        patch.object(ct.jobs_repo, "complete_job", AsyncMock()) as complete,
        patch.object(ct.jobs_repo, "fail_job", AsyncMock()) as fail,
    ):
        ct.task_generate_single_chapter.run("job-1", "book-001", fake_book(), fake_chapter({"id": "c1"}))
    complete.assert_awaited_once()
    fail.assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_save_refreshes_book_status(client):
    mark = AsyncMock(return_value=True)
    with (
        patch("app.routers.books.books_repo.get", new_callable=AsyncMock, return_value=fake_book()),
        patch("app.routers.books.books_repo.get_chapters", new_callable=AsyncMock,
              return_value=[fake_chapter({"id": "c1"})]),
        patch("app.routers.books.books_repo.update_chapter", new_callable=AsyncMock,
              return_value=fake_chapter({"id": "c1", "status": "edited"})),
        patch("app.routers.books.books_repo.mark_generated_if_complete", mark),
    ):
        resp = await client.put(f"{API}/book-001/chapters/c1/content", json={"content": "<p>Texto</p>"})
    assert resp.status_code == 200
    mark.assert_awaited_once_with("book-001")
