"""Per-user limit of AI jobs running at the same time (429)."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import FAKE_USER_SUB


@pytest.fixture
def fs(app):
    from app.services import firestore_service
    return firestore_service


def _job(fs, status="processing", minutes_ago=1):
    t = fs.now_utc() - timedelta(minutes=minutes_ago)
    return {"status": status, "createdAt": t, "updatedAt": t}


async def test_concurrent_jobs_are_capped_and_stale_ones_do_not_count(fs):
    repo = fs.JobsRepo()
    with patch.object(fs.settings, "ai_max_active_jobs", 2):
        repo.list = AsyncMock(return_value=[_job(fs), _job(fs, minutes_ago=90)])     # 1 live + 1 stale
        await repo.ensure_capacity("u1")
        repo.list = AsyncMock(return_value=[_job(fs), _job(fs, "pending")])
        with pytest.raises(fs.AIQuotaExceeded, match="2 tareas de IA en curso"):
            await repo.ensure_capacity("u1")
    filters = repo.list.await_args.kwargs["filters"]
    assert ("userId", "==", "u1") in filters and ("status", "in", ["pending", "processing"]) in filters


async def test_capacity_check_never_blocks_when_firestore_fails(fs):
    repo = fs.JobsRepo()
    repo.list = AsyncMock(side_effect=RuntimeError("firestore down"))
    await repo.ensure_capacity("u1")


async def test_create_job_checks_the_limit_first(fs):
    repo = fs.JobsRepo()
    repo.ensure_capacity = AsyncMock(side_effect=[None, fs.AIQuotaExceeded("lleno")])
    repo.create = AsyncMock(side_effect=lambda data: {"id": "j1", **data})
    job = await repo.create_job("orchestration", "u1")
    assert job["metadata"] == {} and job["status"] == "pending"
    with pytest.raises(fs.AIQuotaExceeded):
        await repo.create_job("refine_chapter", "u1", {"bookId": "b"})
    assert repo.create.await_count == 1


async def test_api_answers_429_with_the_reason(client, fs):
    with patch("app.routers.orchestration.agent_runs_repo") as runs, \
         patch.object(fs.jobs_repo, "active_jobs", AsyncMock(return_value=[{}, {}, {}])):
        runs.create, runs.delete = AsyncMock(return_value={"id": "r1"}), AsyncMock()
        r = await client.post("/api/v1/orchestration/runs", json={"topic": "Tema de prueba"})
    assert r.status_code == 429 and "tareas de IA en curso" in r.json()["detail"]
    runs.delete.assert_awaited_once_with("r1")                 # no run left "queued" without a job


async def test_blocked_asset_generation_leaves_no_pending_placeholder(client, fs):
    from tests.test_library import FakeRepo
    assets = FakeRepo("asset")
    with patch("app.routers.assets.assets_repo", assets), \
         patch.object(fs.jobs_repo, "active_jobs", AsyncMock(return_value=[{}, {}, {}])):
        r = await client.post("/api/v1/assets/generate", json={
            "type": "article", "brief": {"topic": "Lead scoring para pymes", "keywords": []}})
    assert r.status_code == 429 and assets.docs == {}
    assert FAKE_USER_SUB
