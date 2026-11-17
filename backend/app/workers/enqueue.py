"""
Send a Celery task from an API request without leaving things half-created.

The endpoints create the job (and often a placeholder: an asset "pending", an
orchestration run "queued") before calling .delay(). If the broker can't take
the task (Redis down, a broken kombu/redis pair…) the old code raised a 500 and
the job and placeholder stayed "pending" forever: the UI showed "Generando…"
and the job counted against the AI limit. Now the job is failed, the caller's
cleanup marks the placeholder, and the user gets a clear 503.
"""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import HTTPException

from app.services.firestore_service import jobs_repo

logger = logging.getLogger(__name__)

ENQUEUE_FAILED = "No se pudo encolar la tarea (servicio de tareas no disponible)."


async def enqueue(
    task: Any,
    job: Dict[str, Any],
    *args: Any,
    cleanup: Optional[Callable[[], Awaitable[Any]]] = None,
) -> None:
    try:
        task.delay(*args)
    except Exception:
        logger.exception("could not enqueue %s for job %s", getattr(task, "name", task), job.get("id"))
        try:
            await jobs_repo.fail_job(job["id"], ENQUEUE_FAILED)
        except Exception:  # noqa: BLE001
            logger.exception("could not mark job %s as failed", job.get("id"))
        if cleanup is not None:
            try:
                await cleanup()
            except Exception:  # noqa: BLE001
                logger.exception("enqueue cleanup failed for job %s", job.get("id"))
        raise HTTPException(
            status_code=503,
            detail="El servicio de tareas en segundo plano no está disponible. Intenta de nuevo en unos minutos.",
        )
