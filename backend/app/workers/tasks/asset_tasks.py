"""
Celery tasks for marketing asset generation.

Tasks:
  task_generate_content_asset — article / newsletter / one-pager / whitepaper /
                                social posts via the RF-MKT-01 content agents
  task_generate_social_posts  — Social media posts (LinkedIn/Twitter/Instagram)
  task_generate_infographic   — Infographic JSON data structure
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Optional

from celery import Task

from app.workers.celery_app import celery_app
from app.services import content_agents, gemini_service
from app.services.firestore_service import assets_repo, jobs_repo

logger = logging.getLogger(__name__)


def _run(coro):
    """Run an async coroutine from a sync Celery task."""
    return asyncio.get_event_loop().run_until_complete(coro)


# ── Content agents: article / newsletter / one-pager / whitepaper / posts ────
# RF-MKT-01. The API builds the source context (brief or book) and passes it as
# plain text; the specialised agent for `asset_type` writes the piece. The
# result is stored in Firestore (HTML or JSON) — the PDF is rendered on demand
# by GET /assets/{id}/download, so no external file storage is needed.
@celery_app.task(bind=True, max_retries=2, default_retry_delay=15, queue="llm")
def task_generate_content_asset(
    self:       Task,
    job_id:     str,
    asset_id:   str,
    asset_type: str,
    source:     str,
    options:    Dict[str, Any],
):
    language = options.get("language") or "Español"
    tone = options.get("tone") or "professional"
    try:
        _run(jobs_repo.update_progress(job_id, 15, "processing"))
        _run(assets_repo.update(asset_id, {"status": "generating"}))

        if asset_type == "social_post":
            posts = _run(content_agents.write_social_posts(
                source, options.get("platforms") or ["linkedin"], language, tone))
            update = {"content": json.dumps(posts, ensure_ascii=False), "mimeType": "application/json"}
            result = {"assetId": asset_id, "posts": len(posts)}
        else:
            doc = _run(content_agents.write_document(asset_type, source, language, tone))
            update = {"content": doc["html"], "mimeType": "text/html", "title": doc["title"]}
            result = {"assetId": asset_id, "title": doc["title"]}

        _run(jobs_repo.update_progress(job_id, 90, "processing"))
        _run(assets_repo.update(asset_id, {**update, "status": "ready", "error": None}))
        _run(jobs_repo.complete_job(job_id, result))
        logger.info("content asset done: type=%s job=%s asset=%s", asset_type, job_id, asset_id)

    except Exception as exc:
        logger.exception("content asset failed: type=%s job=%s", asset_type, job_id)
        # Only mark the asset/job as failed once retries are exhausted.
        if self.request.retries >= self.max_retries:
            _run(assets_repo.update(asset_id, {"status": "error", "error": str(exc)[:300]}))
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ── Social Posts ──────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=10, queue="llm")
def task_generate_social_posts(
    self:    Task,
    job_id:  str,
    asset_id: str,
    book:    Dict[str, Any],
    chapter: Optional[Dict[str, Any]],
    options: Dict[str, Any],
):
    """Generate platform-specific social media posts."""
    try:
        _run(jobs_repo.update_progress(job_id, 20, "processing"))
        _run(assets_repo.update(asset_id, {"status": "generating"}))

        content_ref = (
            chapter["content"] if chapter and chapter.get("content")
            else book.get("description", book["title"])
        )

        posts = _run(gemini_service.generate_social_posts(
            book_title=book["title"],
            content_summary=content_ref,
            platforms=options.get("platforms", ["linkedin", "twitter", "instagram"]),
            tone=options.get("tone", "professional"),
        ))

        _run(assets_repo.update(asset_id, {
            "status":  "ready",
            "content": json.dumps(posts, ensure_ascii=False),
            "mimeType": "application/json",
        }))
        _run(jobs_repo.complete_job(job_id, {"assetId": asset_id, "posts": posts}))
        logger.info("social_posts done: job=%s asset=%s", job_id, asset_id)

    except Exception as exc:
        logger.exception("social_posts failed: job=%s", job_id)
        _run(assets_repo.update(asset_id, {"status": "error"}))
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ── Infographic ───────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=10, queue="llm")
def task_generate_infographic(
    self:    Task,
    job_id:  str,
    asset_id: str,
    book:    Dict[str, Any],
    options: Dict[str, Any],
):
    """
    Generate a structured JSON data payload for an infographic.
    The frontend renders this with a canvas or SVG library.
    """
    try:
        _run(jobs_repo.update_progress(job_id, 20, "processing"))
        _run(assets_repo.update(asset_id, {"status": "generating"}))

        prompt = (
            f"Create a structured JSON data payload for an infographic about:\n"
            f"Title: {book['title']}\n"
            f"Description: {book.get('description', '')}\n"
            f"Write every text value in {options.get('language') or 'Español'}.\n\n"
            "The JSON must have this structure:\n"
            '{"title": "...", "subtitle": "...", "sections": ['
            '{"heading": "...", "stat": "...", "description": "..."}], '
            '"keyPoints": ["...", ...], "callToAction": "..."}\n'
            "Return only the JSON, no markdown."
        )
        raw = _run(gemini_service._generate_text(prompt))
        infographic_data = gemini_service._safe_json(raw)

        content_str = json.dumps(infographic_data, ensure_ascii=False)

        _run(assets_repo.update(asset_id, {
            "status":  "ready",
            "content": content_str,
            "mimeType": "application/json",
        }))
        _run(jobs_repo.complete_job(job_id, {"assetId": asset_id, "data": infographic_data}))
        logger.info("infographic done: job=%s asset=%s", job_id, asset_id)

    except Exception as exc:
        logger.exception("infographic failed: job=%s", job_id)
        _run(assets_repo.update(asset_id, {"status": "error"}))
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)
