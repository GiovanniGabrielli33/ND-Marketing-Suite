"""Content review (RF-MKT-05): approve or reject generated content before it is published.

Each reviewable document (chapter, AI asset, publication) carries a `review`
object with the last decision and a short history:

    review = {
        "status": "approved" | "rejected" | "pending",
        "note": str | None,               # reason of a rejection / comment of an approval
        "decidedAt": datetime, "decidedBy": sub, "decidedByName": str,
        "contentHash": str,               # hash of the content the decision was made on
        "history": [{"at", "action", "note", "by"}],
    }

A decision applies to one version of the content. Instead of touching every
code path that writes content (editor, AI refine, regeneration, translation,
channel adaptation…), the effective status is derived on read: if the content
no longer matches `contentHash`, the piece is back to "pending" (changed since
the decision) and the last decision is still shown for context.

RF-MKT-10 (Hito 5) will add roles (writer / reviewer / approver) on top of this.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

MAX_HISTORY = 50

# Fields whose change invalidates a decision, per kind of content.
_HASHED_FIELDS = {
    "chapter":     ("title", "content"),
    "asset":       ("title", "content"),
    "publication": ("channel", "title", "content", "subject", "preheader"),
}


class ReviewStatus(str, Enum):
    pending  = "pending"
    approved = "approved"
    rejected = "rejected"


class ReviewDecision(str, Enum):
    approve = "approve"
    reject  = "reject"
    reopen  = "reopen"      # withdraw the decision: back to pending


def content_hash(kind: str, doc: Dict[str, Any]) -> str:
    h = hashlib.sha256()
    for field in _HASHED_FIELDS[kind]:
        h.update(field.encode())
        h.update(b"\x00")
        h.update(str(doc.get(field) or "").strip().encode("utf-8"))
        h.update(b"\x01")
    return h.hexdigest()


def effective(kind: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """The review as the UI needs it: current status + last decision for context."""
    stored = doc.get("review") or {}
    status = stored.get("status") or ReviewStatus.pending.value
    decided = status in (ReviewStatus.approved.value, ReviewStatus.rejected.value)
    changed = decided and stored.get("contentHash") != content_hash(kind, doc)
    return {
        "status":        ReviewStatus.pending.value if changed else status,
        "changedSinceDecision": changed,
        "lastDecision":  status if decided else None,
        "note":          stored.get("note"),
        "decidedAt":     stored.get("decidedAt"),
        "decidedByName": stored.get("decidedByName"),
        "history":       list(stored.get("history") or []),
    }


def is_approved(kind: str, doc: Dict[str, Any]) -> bool:
    return effective(kind, doc)["status"] == ReviewStatus.approved.value


def decide(kind: str, doc: Dict[str, Any], decision: ReviewDecision, note: Optional[str],
           user_sub: str, user_name: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """New `review` object to store. Raises ValueError on an invalid transition."""
    note = " ".join((note or "").split()) or None
    if decision == ReviewDecision.reject and not note:
        raise ValueError("Indica el motivo del rechazo.")
    if decision != ReviewDecision.reopen and not str(doc.get("content") or "").strip():
        raise ValueError("No hay contenido que revisar.")

    now = now or datetime.now(timezone.utc)
    current = effective(kind, doc)
    if decision == ReviewDecision.reopen and current["status"] == ReviewStatus.pending.value:
        raise ValueError("El contenido ya está pendiente de revisión.")

    status = {
        ReviewDecision.approve: ReviewStatus.approved,
        ReviewDecision.reject:  ReviewStatus.rejected,
        ReviewDecision.reopen:  ReviewStatus.pending,
    }[decision].value
    event = {"at": now, "action": decision.value, "note": note, "by": user_name}
    history: List[Dict[str, Any]] = (current["history"] + [event])[-MAX_HISTORY:]
    return {
        "status":        status,
        "note":          note,
        "decidedAt":     now,
        "decidedBy":     user_sub,
        "decidedByName": user_name,
        "contentHash":   content_hash(kind, doc),
        "history":       history,
    }


def with_review(kind: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of the document with the derived review (and without the raw hash)."""
    return {**doc, "review": effective(kind, doc)}
