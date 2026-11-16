"""
Bridge from synchronous Celery tasks to the async services.

Every worker process keeps ONE event loop and reuses it for every task. The
async Firestore client binds itself to the loop it was first used on, so a new
loop per call (asyncio.run) would break it. `asyncio.get_event_loop()` without
a running loop is deprecated since Python 3.12 and fails on 3.14, so the loop
is created and registered explicitly here.
"""
from __future__ import annotations

import asyncio
from typing import Any, Coroutine, Optional, TypeVar

T = TypeVar("T")

_loop: Optional[asyncio.AbstractEventLoop] = None


def worker_loop() -> asyncio.AbstractEventLoop:
    """The process-wide event loop, created on first use (or after a close)."""
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
    return _loop


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine to completion from synchronous (Celery) code."""
    return worker_loop().run_until_complete(coro)
