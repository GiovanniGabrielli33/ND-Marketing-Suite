"""Celery asset tasks (RF-MKT-01) and the worker event-loop runner."""
from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture
def at(app):
    from app.workers.tasks import asset_tasks
    return asset_tasks


@pytest.fixture
def repos(at):
    with ExitStack() as stack:
        mocks = {
            name: stack.enter_context(patch.object(repo, attr, new_callable=AsyncMock))
            for name, repo, attr in [
                ("progress", at.jobs_repo, "update_progress"),
                ("complete", at.jobs_repo, "complete_job"),
                ("fail", at.jobs_repo, "fail_job"),
                ("asset", at.assets_repo, "update"),
            ]
        }
        yield mocks


def _last_retry(task):
    """Pretend Celery already used every retry, so the failure is final."""
    task.push_request(retries=task.max_retries)
    return task


BOOK = {"title": "Guía B2B", "description": "Cómo vender a empresas"}


# ── Content agents ────────────────────────────────────────────────────────────

def test_document_asset_is_stored_as_html(at, repos):
    doc = {"title": "Artículo", "html": "<h1>Artículo</h1>"}
    with patch.object(at.content_agents, "write_document", AsyncMock(return_value=doc)) as wd:
        at.task_generate_content_asset.run("j1", "a1", "article", "fuente", {"tone": "casual"})
    wd.assert_awaited_once_with("article", "fuente", "Español", "casual")
    repos["asset"].assert_awaited_with(
        "a1", {"content": "<h1>Artículo</h1>", "mimeType": "text/html", "title": "Artículo",
               "status": "ready", "error": None})
    repos["complete"].assert_awaited_once_with("j1", {"assetId": "a1", "title": "Artículo"})
    repos["fail"].assert_not_awaited()


def test_social_post_asset_is_stored_as_json(at, repos):
    posts = [{"platform": "linkedin", "text": "Hola"}]
    with patch.object(at.content_agents, "write_social_posts", AsyncMock(return_value=posts)) as sp:
        at.task_generate_content_asset.run("j1", "a1", "social_post", "fuente",
                                           {"language": "English", "platforms": ["x"]})
    sp.assert_awaited_once_with("fuente", ["x"], "English", "professional")
    stored = repos["asset"].await_args.args[1]
    assert json.loads(stored["content"]) == posts and stored["mimeType"] == "application/json"
    repos["complete"].assert_awaited_once_with("j1", {"assetId": "a1", "posts": 1})


def test_content_asset_retries_before_failing(at, repos):
    with patch.object(at.content_agents, "write_document", AsyncMock(side_effect=RuntimeError("LLM caído"))):
        with pytest.raises(RuntimeError):
            at.task_generate_content_asset.run("j1", "a1", "article", "fuente", {})
    repos["fail"].assert_not_awaited()          # a retry is still pending


def test_content_asset_fails_after_last_retry(at, repos):
    task = _last_retry(at.task_generate_content_asset)
    try:
        with patch.object(at.content_agents, "write_document", AsyncMock(side_effect=RuntimeError("LLM caído"))):
            with pytest.raises(RuntimeError):
                task.run("j1", "a1", "article", "fuente", {})
    finally:
        task.pop_request()
    repos["asset"].assert_awaited_with("a1", {"status": "error", "error": "LLM caído"})
    repos["fail"].assert_awaited_once_with("j1", "LLM caído")


# ── Legacy social posts / infographic ─────────────────────────────────────────

@pytest.mark.parametrize("chapter, expected", [
    ({"content": "<p>Capítulo</p>"}, "<p>Capítulo</p>"),
    ({"content": ""}, "Cómo vender a empresas"),
    (None, "Cómo vender a empresas"),
], ids=["chapter", "empty-chapter", "book"])
def test_social_posts_use_chapter_or_book_description(at, repos, chapter, expected):
    with patch.object(at.gemini_service, "generate_social_posts", AsyncMock(return_value=[{"t": 1}])) as gen:
        at.task_generate_social_posts.run("j1", "a1", BOOK, chapter, {})
    assert gen.await_args.kwargs["content_summary"] == expected
    assert gen.await_args.kwargs["platforms"] == ["linkedin", "twitter", "instagram"]
    repos["complete"].assert_awaited_once()


def test_social_posts_fail_after_last_retry(at, repos):
    task = _last_retry(at.task_generate_social_posts)
    try:
        with patch.object(at.gemini_service, "generate_social_posts", AsyncMock(side_effect=ValueError("x"))):
            with pytest.raises(ValueError):
                task.run("j1", "a1", BOOK, None, {})
    finally:
        task.pop_request()
    repos["asset"].assert_awaited_with("a1", {"status": "error"})
    repos["fail"].assert_awaited_once_with("j1", "x")


def test_infographic_stores_parsed_json(at, repos):
    data = {"title": "Guía", "sections": []}
    with (
        patch.object(at.gemini_service, "_generate_text", AsyncMock(return_value="raw")) as gen,
        patch.object(at.gemini_service, "_safe_json", return_value=data),
    ):
        at.task_generate_infographic.run("j1", "a1", BOOK, {"language": "English"})
    assert "Write every text value in English" in gen.await_args.args[0]
    assert json.loads(repos["asset"].await_args.args[1]["content"]) == data
    repos["complete"].assert_awaited_once_with("j1", {"assetId": "a1", "data": data})


def test_infographic_retries_without_failing_the_job(at, repos):
    with patch.object(at.gemini_service, "_generate_text", AsyncMock(side_effect=TimeoutError())):
        with pytest.raises(TimeoutError):
            at.task_generate_infographic.run("j1", "a1", BOOK, {})
    repos["asset"].assert_awaited_with("a1", {"status": "error"})
    repos["fail"].assert_not_awaited()


# ── Worker loop ───────────────────────────────────────────────────────────────

def test_runner_reuses_one_loop_and_recreates_it_if_closed():
    from app.workers import runner

    async def current():
        return asyncio.get_running_loop()

    first = runner.run_sync(current())
    assert runner.run_sync(current()) is first     # the Firestore client stays bound to it
    first.close()
    second = runner.run_sync(current())
    assert second is not first and not second.is_closed()
