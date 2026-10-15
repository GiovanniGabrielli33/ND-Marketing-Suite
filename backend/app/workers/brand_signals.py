"""
Celery signal hooks that make brand guidelines (RF-MKT-07) automatic for
every background task.

All LLM tasks take `job_id` as their first argument and every job stores the
`userId` that created it. Before a task runs we load that user's guidelines
into the brand ContextVar; gemini_service._chat_completion() then applies
them to every LLM call the task makes. After the task, the context is reset
so guidelines never leak between users/tasks on the same worker process.
"""
from __future__ import annotations

import asyncio
import logging

from celery.signals import task_postrun, task_prerun

from app.services.brand_service import activate_brand, deactivate_brand, load_brand
from app.services.firestore_service import jobs_repo

logger = logging.getLogger(__name__)

_active_tokens: dict = {}


async def _brand_for_job(job_id: str):
    job = await jobs_repo.get(job_id)
    return await load_brand((job or {}).get("userId"))


@task_prerun.connect
def _activate_brand_for_task(task_id=None, task=None, args=None, kwargs=None, **_):
    job_id = (args[0] if args else None) or (kwargs or {}).get("job_id")
    brand = None
    if isinstance(job_id, str):
        try:
            brand = asyncio.get_event_loop().run_until_complete(_brand_for_job(job_id))
        except Exception:
            # Never block generation because guidelines couldn't be loaded.
            logger.exception("Brand guidelines: could not load for job=%s", job_id)
    if brand:
        logger.info("Brand guidelines active for task=%s job=%s", getattr(task, "name", "?"), job_id)
    _active_tokens[task_id] = activate_brand(brand)


@task_postrun.connect
def _deactivate_brand_for_task(task_id=None, **_):
    tokens = _active_tokens.pop(task_id, None)
    if tokens:
        try:
            deactivate_brand(tokens)
        except ValueError:
            # Token created in a different context — nothing to reset.
            pass
