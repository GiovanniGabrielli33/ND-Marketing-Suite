"""Per-user limit of AI jobs running at the same time (429).

Firestore is replaced by a small in-memory fake whose transactions behave like
the real ones for this case: transactions that touch the same document run one
after another (Firestore serialises conflicting transactions).
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.api_core import exceptions as gexc

from tests.conftest import FAKE_USER_SUB


@pytest.fixture
def fs(app):
    from app.services import firestore_service
    return firestore_service


class FakeJobsDB:
    """jobs + jobLocks collections with serialised transactions."""

    def __init__(self, jobs=None):
        self.jobs = {j["id"]: j for j in (jobs or [])}
        self.locks: dict = {}
        self._mutex = asyncio.Lock()

    # db.collection(...).document(...)
    def collection(self, name):
        db = self
        col = MagicMock()

        def document(doc_id):
            ref = MagicMock()
            ref.id, ref.col = doc_id, name

            async def get(transaction=None):
                await asyncio.sleep(0)            # let other requests interleave
                return MagicMock(exists=doc_id in db.locks)
            ref.get = get
            return ref
        col.document = document
        col.where.return_value = col
        col.limit.return_value = col

        def stream(transaction=None):
            async def gen():
                await asyncio.sleep(0)
                for job in list(db.jobs.values()):
                    if job["status"] in ("pending", "processing"):
                        yield MagicMock(to_dict=lambda job=job: job)
            return gen()
        col.stream = stream
        return col

    def transaction(self, max_attempts=5):
        db = self
        txn = MagicMock()
        txn.writes = []
        txn.set = lambda ref, data: txn.writes.append((ref.col, ref.id, data))
        txn.db = db
        return txn


def fake_transactional(fn):
    async def run(txn):
        async with txn.db._mutex:                 # conflicting transactions are serialised
            await fn(txn)
            for col, doc_id, data in txn.writes:  # commit
                (txn.db.jobs if col == "jobs" else txn.db.locks)[doc_id] = data
    return run


@pytest.fixture
def repo_with(fs):
    def make(jobs=None):
        repo = fs.JobsRepo()
        repo.db = FakeJobsDB(jobs)
        return repo
    with patch.object(fs.firestore, "async_transactional", fake_transactional):
        yield make


def _job(fs, i, status="processing", minutes_ago=1):
    t = fs.now_utc() - timedelta(minutes=minutes_ago)
    return {"id": f"old{i}", "userId": "u1", "status": status, "createdAt": t, "updatedAt": t}


async def test_parallel_requests_cannot_exceed_the_limit(fs, repo_with):
    """The audit sent 10 requests at once and all 10 were accepted (cap 3)."""
    repo = repo_with()
    with patch.object(fs.settings, "ai_max_active_jobs", 3):
        results = await asyncio.gather(*(repo.create_job("refine", "u1") for _ in range(10)),
                                       return_exceptions=True)
    accepted = [r for r in results if isinstance(r, dict)]
    rejected = [r for r in results if isinstance(r, fs.AIQuotaExceeded)]
    assert len(accepted) == 3 and len(rejected) == 7
    assert len(repo.db.jobs) == 3 and "u1" in repo.db.locks


async def test_stale_jobs_do_not_count(fs, repo_with):
    repo = repo_with([_job(fs, 1), _job(fs, 2, minutes_ago=90)])     # 1 live + 1 stale
    with patch.object(fs.settings, "ai_max_active_jobs", 2):
        job = await repo.create_job("orchestration", "u1", {"bookId": "b"})
        assert job["status"] == "pending" and job["metadata"] == {"bookId": "b"}
        with pytest.raises(fs.AIQuotaExceeded, match="2 tareas de IA en curso"):
            await repo.create_job("orchestration", "u1")


async def test_contention_answers_429_instead_of_500(fs, repo_with):
    repo = repo_with()

    def failing(_fn):
        async def run(_txn):
            raise ValueError("Failed to commit transaction in 10 attempts.")
        return run

    with patch.object(fs.firestore, "async_transactional", failing):
        with pytest.raises(fs.AIQuotaExceeded, match="demasiadas solicitudes"):
            await repo.create_job("refine", "u1")
    with patch.object(fs.firestore, "async_transactional",
                      lambda _fn: AsyncMock(side_effect=gexc.Aborted("contention"))):
        with pytest.raises(fs.AIQuotaExceeded):
            await repo.create_job("refine", "u1")


async def test_firestore_errors_are_not_ignored(fs, repo_with):
    """It no longer fails open: if the reservation can't run, no job is created."""
    repo = repo_with()
    with patch.object(fs.firestore, "async_transactional",
                      lambda _fn: AsyncMock(side_effect=gexc.ServiceUnavailable("down"))):
        with pytest.raises(gexc.ServiceUnavailable):
            await repo.create_job("refine", "u1")
    assert repo.db.jobs == {}


async def test_api_answers_429_with_the_reason(client, fs):
    with patch("app.routers.orchestration.agent_runs_repo") as runs, \
         patch.object(fs.jobs_repo, "create_job", AsyncMock(side_effect=fs.AIQuotaExceeded(
             "Ya tienes 3 tareas de IA en curso (máximo 3)."))):
        runs.create, runs.delete = AsyncMock(return_value={"id": "r1"}), AsyncMock()
        r = await client.post("/api/v1/orchestration/runs", json={"topic": "Tema de prueba"})
    assert r.status_code == 429 and "tareas de IA en curso" in r.json()["detail"]
    runs.delete.assert_awaited_once_with("r1")                 # no run left "queued" without a job


async def test_blocked_asset_generation_leaves_no_pending_placeholder(client, fs):
    from tests.test_library import FakeRepo
    assets = FakeRepo("asset")
    with patch("app.routers.assets.assets_repo", assets), \
         patch.object(fs.jobs_repo, "create_job", AsyncMock(side_effect=fs.AIQuotaExceeded("lleno"))):
        r = await client.post("/api/v1/assets/generate", json={
            "type": "article", "brief": {"topic": "Lead scoring para pymes", "keywords": []}})
    assert r.status_code == 429 and assets.docs == {}
    assert FAKE_USER_SUB
