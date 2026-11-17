"""
Firestore service — async client wrapper with typed helpers.

Collections used by this project:
  - users/{userId}
  - books/{bookId}
  - books/{bookId}/chapters/{chapterId}
  - proposals/{proposalId}
  - customers/{customerId}
  - templates/{templateId}
  - campaigns/{campaignId}
  - assets/{assetId}
  - brand_assets/{brandAssetId}
  - jobs/{jobId}
  - settings/{orgId}
"""
from __future__ import annotations

import re
import uuid
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from google.api_core import exceptions as gexc
from google.cloud import firestore  # type: ignore[attr-defined]
from google.cloud.firestore_v1.async_client import AsyncClient
from google.cloud.firestore_v1 import AsyncDocumentReference

from app.config import settings

# ── Singleton client ──────────────────────────────────────────────────────────
_client: Optional[AsyncClient] = None


def get_db() -> AsyncClient:
    """Return the singleton Firestore async client."""
    global _client
    if _client is None:
        _client = firestore.AsyncClient(
            project=settings.google_cloud_project,
            database=settings.firestore_database,
        )
    return _client


# ── Timestamp helpers ─────────────────────────────────────────────────────────
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid.uuid4())


# ── Generic CRUD helpers ──────────────────────────────────────────────────────
class FirestoreRepo:
    """
    Base repository providing generic create/read/update/delete helpers.
    Subclass and set `collection` to the Firestore collection name.
    """

    collection: str = ""

    def __init__(self):
        self.db = get_db()

    def _col(self):
        return self.db.collection(self.collection)

    def _doc(self, doc_id: str) -> AsyncDocumentReference:
        return self._col().document(doc_id)

    # ── Create ────────────────────────────────────────────────────────────────
    async def create(self, data: Dict[str, Any], doc_id: Optional[str] = None) -> Dict[str, Any]:
        """Create a document. Auto-generates ID if not provided."""
        doc_id = doc_id or new_id()
        now = now_utc()
        payload = {
            **data,
            "id": doc_id,
            "createdAt": now,
            "updatedAt": now,
        }
        await self._doc(doc_id).set(payload)
        return payload

    # ── Read one ──────────────────────────────────────────────────────────────
    async def get(self, doc_id: Optional[str]) -> Optional[Dict[str, Any]]:
        """Return a document by ID, or None if not found (or no ID was given)."""
        if not doc_id:
            return None
        snap = await self._doc(doc_id).get()
        return snap.to_dict() if snap.exists else None

    async def get_or_404(self, doc_id: str) -> Dict[str, Any]:
        """Return a document by ID or raise KeyError (caller converts to 404)."""
        doc = await self.get(doc_id)
        if doc is None:
            raise KeyError(f"{self.collection}/{doc_id} not found")
        return doc

    # ── Read many ─────────────────────────────────────────────────────────────
    async def list(
        self,
        filters: Optional[List[tuple]] = None,
        order_by: Optional[str] = None,
        order_direction: str = "DESCENDING",
        limit: int = 20,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        List documents with optional filters.
        filters: list of (field, op, value) tuples
        """
        query = self._col()
        if filters:
            for field, op, value in filters:
                query = query.where(filter=firestore.FieldFilter(field, op, value))
        if order_by:
            direction = (
                firestore.Query.DESCENDING
                if order_direction == "DESCENDING"
                else firestore.Query.ASCENDING
            )
            query = query.order_by(order_by, direction=direction)
        if limit:
            query = query.limit(limit)
        if offset:
            query = query.offset(offset)

        docs = await query.get()
        return [d.to_dict() for d in docs if d.exists]

    # ── Update ────────────────────────────────────────────────────────────────
    async def update(self, doc_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Partially update a document (merge). Returns updated doc."""
        payload = {**data, "updatedAt": now_utc()}
        await self._doc(doc_id).update(payload)
        return await self.get_or_404(doc_id)

    # ── Delete ────────────────────────────────────────────────────────────────
    async def delete(self, doc_id: str) -> None:
        """Hard delete a document."""
        await self._doc(doc_id).delete()

    # ── Count (approximate via list) ──────────────────────────────────────────
    async def count(self, filters: Optional[List[tuple]] = None) -> int:
        """Count documents matching filters (loads all IDs — use carefully)."""
        query = self._col()
        if filters:
            for field, op, value in filters:
                query = query.where(filter=firestore.FieldFilter(field, op, value))
        query = query.select([])  # only fetch document references
        docs = await query.get()
        return len(docs)


# ── Collection-specific repositories ─────────────────────────────────────────
_TAG_RE = re.compile(r"<[^>]+>")


class BooksRepo(FirestoreRepo):
    collection = "books"

    async def list_by_user(
        self,
        user_id: str,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        filters = [("userId", "==", user_id)]
        if status:
            filters.append(("status", "==", status))
        docs = await self.list(
            filters=filters, order_by="updatedAt",
            order_direction="DESCENDING", limit=limit, offset=offset,
        )
        # Client-side search (Firestore doesn't support full-text)
        if search:
            s = search.lower()
            docs = [d for d in docs if s in d.get("title", "").lower()]
        return docs

    async def get_chapters(self, book_id: Optional[str]) -> List[Dict[str, Any]]:
        """Return chapters sub-collection ordered by orderIndex ([] without a book ID)."""
        if not book_id:
            return []
        col = self.db.collection("books").document(book_id).collection("chapters")
        query = col.order_by("orderIndex", direction=firestore.Query.ASCENDING)
        docs = await query.get()
        return [d.to_dict() for d in docs if d.exists]

    @staticmethod
    def _has_content(chapter: Dict[str, Any]) -> bool:
        """Visible text, not just markup (an empty editor saves "<p></p>")."""
        return bool(_TAG_RE.sub("", chapter.get("content") or "").strip())

    async def mark_generated_if_complete(self, book_id: str) -> bool:
        """Move a draft / outlined book to "generated" once EVERY original chapter
        (translations and segment variants excluded) has content.

        Writing chapters one at a time (regenerate, manual save) never updated the
        book, so it stayed "outlined" with all its chapters written. A published
        book is left as is. Returns True when the status changed.
        """
        originals = [c for c in await self.get_chapters(book_id) if not c.get("sourceChapterId")]
        if not originals or not all(self._has_content(c) for c in originals):
            return False
        book = await self.get(book_id)
        if not book or book.get("status") not in ("draft", "outlined"):
            return False
        await self.update(book_id, {"status": "generated"})
        return True

    async def create_chapter(self, book_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Add a chapter to the book's sub-collection."""
        chapter_id = new_id()
        now = now_utc()
        payload = {**data, "id": chapter_id, "bookId": book_id, "createdAt": now, "updatedAt": now}
        await (
            self.db.collection("books")
            .document(book_id)
            .collection("chapters")
            .document(chapter_id)
            .set(payload)
        )
        return payload

    async def update_chapter(self, book_id: str, chapter_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        ref = (
            self.db.collection("books")
            .document(book_id)
            .collection("chapters")
            .document(chapter_id)
        )
        payload = {**data, "updatedAt": now_utc()}
        await ref.update(payload)
        snap = await ref.get()
        return snap.to_dict()

    async def delete_chapter(self, book_id: str, chapter_id: str) -> None:
        await (
            self.db.collection("books")
            .document(book_id)
            .collection("chapters")
            .document(chapter_id)
            .delete()
        )


class AIQuotaExceeded(Exception):
    """A user has too many AI jobs running; the API answers 429 with this message."""


class JobsRepo(FirestoreRepo):
    collection = "jobs"

    ACTIVE_STATUSES = ["pending", "processing"]
    LOCKS = "jobLocks"          # one doc per user, only used to serialise reservations

    def _fresh(self, jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        cutoff = now_utc() - self.ACTIVE_JOB_STALE_AFTER
        return [j for j in jobs if (j.get("updatedAt") or j.get("createdAt") or cutoff) > cutoff]

    @staticmethod
    def _raise_if_full(running: int) -> None:
        if running >= settings.ai_max_active_jobs:
            raise AIQuotaExceeded(
                f"Ya tienes {running} tareas de IA en curso (máximo {settings.ai_max_active_jobs}). "
                "Espera a que alguna termine e intenta de nuevo.")

    def _active_query(self, user_id: str):
        """Equality / in filters only → no composite index needed."""
        return (self._col()
                .where(filter=firestore.FieldFilter("userId", "==", user_id))
                .where(filter=firestore.FieldFilter("status", "in", self.ACTIVE_STATUSES))
                .limit(50))

    async def _reserve(self, txn, user_id: str, payload: Dict[str, Any]) -> None:
        """Count + insert inside ONE transaction. Every reservation of the user
        also reads and writes the same lock document, so concurrent requests
        conflict and Firestore runs them one after another: the count can't be
        stale. (Before, 10 parallel requests all passed a limit of 3.)"""
        lock_ref = self.db.collection(self.LOCKS).document(user_id)
        await lock_ref.get(transaction=txn)
        jobs = [snap.to_dict() async for snap in self._active_query(user_id).stream(transaction=txn)]
        self._raise_if_full(len(self._fresh(jobs)))
        txn.set(self._doc(payload["id"]), payload)
        txn.set(lock_ref, {"userId": user_id, "updatedAt": payload["createdAt"]})

    async def create_job(self, job_type: str, user_id: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Every job runs AI work: reserve a slot of the user's concurrency limit."""
        now = now_utc()
        payload = {
            "id": new_id(),
            "type": job_type,
            "status": "pending",
            "progress": 0,
            "result": None,
            "error": None,
            "userId": user_id,
            "metadata": metadata or {},
            "createdAt": now,
            "updatedAt": now,
        }
        reserve = firestore.async_transactional(
            lambda txn: self._reserve(txn, user_id, payload))
        try:
            await reserve(self.db.transaction(max_attempts=10))
        except AIQuotaExceeded:
            raise
        except (gexc.Aborted, ValueError) as exc:
            # Too much contention: the transaction could not commit in time.
            logging.getLogger(__name__).warning("job reservation contended: %s", exc)
            raise AIQuotaExceeded("Hay demasiadas solicitudes de IA a la vez. Intenta de nuevo en unos segundos.") from exc
        return payload

    async def update_progress(self, job_id: str, progress: int, status: str = "processing") -> None:
        await self.update(job_id, {"progress": progress, "status": status})

    async def complete_job(self, job_id: str, result: Any) -> None:
        await self.update(job_id, {"status": "completed", "progress": 100, "result": result})

    async def fail_job(self, job_id: str, error: str) -> None:
        await self.update(job_id, {"status": "failed", "error": error})

    # A pending/processing job that hasn't been touched in this long is treated as
    # dead (e.g. the worker was restarted mid-task) so it can't block the book forever.
    ACTIVE_JOB_STALE_AFTER = timedelta(minutes=20)

    async def find_active_job(self, user_id: str, job_type: str, book_id: str) -> Optional[Dict[str, Any]]:
        """
        Return an in-flight (pending/processing, not stale) job of `job_type` for
        this book, or None. Used to make "generate"/"translate" endpoints
        idempotent: re-clicking or reloading the page must not enqueue duplicates
        (they piled up in the Celery queue and starved new books).
        Equality-only filters → served by Firestore index merging, no composite index.
        Best-effort: on any query error, returns None (never blocks enqueuing).
        """
        try:
            jobs = await self.list(
                filters=[
                    ("userId", "==", user_id),
                    ("type", "==", job_type),
                    ("metadata.bookId", "==", book_id),
                ],
                limit=50,
            )
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("find_active_job query failed; allowing enqueue")
            return None

        cutoff = now_utc() - self.ACTIVE_JOB_STALE_AFTER
        active = [
            j for j in jobs
            if j.get("status") in ("pending", "processing")
            and (j.get("updatedAt") or j.get("createdAt") or cutoff) > cutoff
        ]
        if not active:
            return None
        return max(active, key=lambda j: j.get("createdAt") or cutoff)


class ProposalsRepo(FirestoreRepo):
    collection = "proposals"


class CustomersRepo(FirestoreRepo):
    collection = "customers"


class TemplatesRepo(FirestoreRepo):
    collection = "templates"


class AssetsRepo(FirestoreRepo):
    collection = "assets"


class CampaignsRepo(FirestoreRepo):
    collection = "campaigns"


class PublicationsRepo(FirestoreRepo):
    collection = "publications"


class BrandAssetsRepo(FirestoreRepo):
    collection = "brand_assets"


class ReviewQueueRepo(FirestoreRepo):
    """Index of content waiting for a reviewer / approver (RF-MKT-10).

    The source of truth is the `review` object of each piece; this collection only
    lets reviewers find other users' submissions without scanning every collection.
    """
    collection = "review_queue"


class AgentRunsRepo(FirestoreRepo):
    """Runs of the multi-agent pipeline (RF-MKT-03): brief, stages and hand-offs."""
    collection = "agent_runs"


class SettingsRepo(FirestoreRepo):
    collection = "settings"

    async def get_by_user(self, user_id: str) -> Dict[str, Any]:
        doc = await self.get(user_id)
        return doc or {"userId": user_id, "crm": {}, "llm": {}, "socialConnections": []}


# ── Module-level singletons ───────────────────────────────────────────────────
books_repo      = BooksRepo()
jobs_repo       = JobsRepo()
proposals_repo  = ProposalsRepo()
customers_repo  = CustomersRepo()
templates_repo  = TemplatesRepo()
assets_repo     = AssetsRepo()
campaigns_repo  = CampaignsRepo()
publications_repo = PublicationsRepo()
brand_assets_repo = BrandAssetsRepo()
settings_repo   = SettingsRepo()
review_queue_repo = ReviewQueueRepo()
agent_runs_repo = AgentRunsRepo()
