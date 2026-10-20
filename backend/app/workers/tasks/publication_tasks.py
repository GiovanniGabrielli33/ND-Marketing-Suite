"""
Celery tasks for multichannel publishing (RF-MKT-08).

Tasks:
  task_adapt_publication — write the channel-specific version of a publication
                           (post, blog article or email) from its source content
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from celery import Task

from app.schemas.publication import MAX_HISTORY
from app.services import channel_adapter
from app.services.firestore_service import jobs_repo, now_utc, publications_repo
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _run(coro):
    """Run an async coroutine from a sync Celery task."""
    return asyncio.get_event_loop().run_until_complete(coro)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=15, queue="llm")
def task_adapt_publication(
    self:           Task,
    job_id:         str,
    publication_id: str,
    source:         str,
    options:        Dict[str, Any],
):
    """The API resolves and checks the source; this task only writes and stores."""
    try:
        _run(jobs_repo.update_progress(job_id, 15, "processing"))
        publication = _run(publications_repo.get(publication_id))
        if not publication:
            raise LookupError("La publicación ya no existe.")
        channel = publication["channel"]

        fields = _run(channel_adapter.adapt(
            channel, source,
            language=options.get("language") or "Español",
            tone=options.get("tone") or "professional",
            instructions=options.get("instructions"),
        ))
        _run(jobs_repo.update_progress(job_id, 90, "processing"))

        # Re-read: the user may have published or deleted it while the model wrote.
        current = _run(publications_repo.get(publication_id))
        if not current:
            raise LookupError("La publicación se eliminó mientras se generaba el contenido.")
        if current.get("status") == "published":
            raise RuntimeError("La publicación ya fue publicada; no se sobrescribe su contenido.")

        update = {k: v for k, v in fields.items() if v is not None}
        event = {"at": now_utc(), "action": "adapted",
                 "note": f"{channel} · {options.get('language') or 'Español'}"}
        update["history"] = ((current.get("history") or []) + [event])[-MAX_HISTORY:]
        if current.get("status") == "failed":
            update["status"] = "scheduled" if current.get("scheduledAt") else "draft"
            update["error"] = None
        _run(publications_repo.update(publication_id, update))

        _run(jobs_repo.complete_job(job_id, {
            "publicationId": publication_id,
            "channel": channel,
            "characterCount": len(update.get("content", "")),
        }))
        logger.info("publication adapted: job=%s publication=%s channel=%s", job_id, publication_id, channel)

    except (LookupError, RuntimeError) as exc:
        # Nothing a retry can fix.
        logger.warning("publication adapt aborted: job=%s: %s", job_id, exc)
        _run(jobs_repo.fail_job(job_id, str(exc)))
    except Exception as exc:
        logger.exception("publication adapt failed: job=%s", job_id)
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)
