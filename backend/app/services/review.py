"""Content review and approval workflow (RF-MKT-05 + RF-MKT-10).

Each reviewable document (chapter, AI asset, publication) carries a `review`
object with its current stage and a short history:

    review = {
        "status": "pending" | "in_review" | "reviewed" | "changes_requested"
                  | "approved" | "rejected",
        "note": str | None,                 # comment of the last action (required to reject / return)
        "decidedAt", "decidedBy", "decidedByName",     # last action
        "submittedAt", "submittedBy", "submittedByName",
        "reviewedAt", "reviewedBy", "reviewedByName",
        "contentHash": str,                 # hash of the content the last action was taken on
        "history": [{"at", "action", "status", "note", "by"}],
    }

Workflow (RF-MKT-10), with the Keycloak realm roles `redactor`, `revisor` and
`aprobador`:

    pending ──submit──▶ in_review ──review──▶ reviewed ──approve──▶ approved
       ▲   (redactor,      │  (revisor)          │  (aprobador)
       │    owner)         │                     └──reject──▶ rejected
       │                   └─request_changes─┐   └─request_changes─┐
       └───────────── edit / resubmit ◀── changes_requested ◀──────┘

Separation of duties: nobody reviews or approves their own content, and the
approver cannot be the person who reviewed it. A user without any of the three
roles works in *individual mode* (the RF-MKT-05 behaviour): they approve or
reject their own content directly.

A decision applies to one version of the content: the effective status is
derived on read, and if the content no longer matches `contentHash` the piece is
back to "pending" (changed since the last action), whatever stage it was in.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, FrozenSet, Iterable, List, Optional

MAX_HISTORY = 50

ROLE_WRITER   = "redactor"
ROLE_REVIEWER = "revisor"
ROLE_APPROVER = "aprobador"
WORKFLOW_ROLES = frozenset({ROLE_WRITER, ROLE_REVIEWER, ROLE_APPROVER})

# Fields whose change invalidates a decision, per kind of content.
_HASHED_FIELDS = {
    "chapter":     ("title", "content"),
    "asset":       ("title", "content"),
    "publication": ("channel", "title", "content", "subject", "preheader"),
}


class ReviewStatus(str, Enum):
    pending           = "pending"
    in_review         = "in_review"
    reviewed          = "reviewed"
    changes_requested = "changes_requested"
    approved          = "approved"
    rejected          = "rejected"


class ReviewDecision(str, Enum):
    submit          = "submit"            # writer → reviewer
    review          = "review"            # reviewer: checked, goes to the approver
    request_changes = "request_changes"   # reviewer / approver: back to the writer with a comment
    approve         = "approve"
    reject          = "reject"
    reopen          = "reopen"            # withdraw a submission / revoke a decision: back to pending


# Stages that wait for someone else; they are listed in the shared review queue.
QUEUE_STATUSES = (ReviewStatus.in_review.value, ReviewStatus.reviewed.value)
NOTE_REQUIRED = (ReviewDecision.reject, ReviewDecision.request_changes)

_TARGET = {
    ReviewDecision.submit:          ReviewStatus.in_review,
    ReviewDecision.review:          ReviewStatus.reviewed,
    ReviewDecision.request_changes: ReviewStatus.changes_requested,
    ReviewDecision.approve:         ReviewStatus.approved,
    ReviewDecision.reject:          ReviewStatus.rejected,
    ReviewDecision.reopen:          ReviewStatus.pending,
}


class ReviewPermissionError(Exception):
    """The actor is not allowed to take this action (HTTP 403)."""


@dataclass(frozen=True)
class Actor:
    sub:   str
    name:  str
    roles: FrozenSet[str] = field(default_factory=frozenset)

    @classmethod
    def of(cls, sub: str, name: str, roles: Optional[Iterable[str]] = None) -> "Actor":
        return cls(sub, name, frozenset(roles or ()) & WORKFLOW_ROLES)

    @property
    def individual(self) -> bool:
        return not self.roles

    @property
    def can_review_others(self) -> bool:
        return bool(self.roles & {ROLE_REVIEWER, ROLE_APPROVER})

    def queue_statuses(self) -> List[str]:
        """Stages this actor acts on in other people's content."""
        out = []
        if ROLE_REVIEWER in self.roles:
            out.append(ReviewStatus.in_review.value)
        if ROLE_APPROVER in self.roles:
            out.append(ReviewStatus.reviewed.value)
        return out


def content_hash(kind: str, doc: Dict[str, Any]) -> str:
    """Fingerprint of what the reviewers approved.

    The fields are JSON-encoded (quoted and escaped) instead of joined with
    separator bytes: with raw separators an author could hide "\x01subject\x00…"
    inside the content and later move that text into the email subject without
    changing the hash, publishing a subject nobody approved.
    """
    fields = [[name, str(doc.get(name) or "").strip()] for name in _HASHED_FIELDS[kind]]
    encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def effective(kind: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """The review as the UI needs it: current status + last action for context."""
    stored = doc.get("review") or {}
    status = stored.get("status") or ReviewStatus.pending.value
    acted = status != ReviewStatus.pending.value
    changed = acted and stored.get("contentHash") != content_hash(kind, doc)
    return {
        "status":               ReviewStatus.pending.value if changed else status,
        "changedSinceDecision": changed,
        "lastDecision":         status if acted else None,
        "note":                 stored.get("note"),
        "decidedAt":            stored.get("decidedAt"),
        "decidedByName":        stored.get("decidedByName"),
        "submittedAt":          stored.get("submittedAt"),
        "submittedByName":      stored.get("submittedByName"),
        "reviewedAt":           stored.get("reviewedAt"),
        "reviewedByName":       stored.get("reviewedByName"),
        "history":              list(stored.get("history") or []),
    }


def status_of(kind: str, doc: Dict[str, Any]) -> str:
    return effective(kind, doc)["status"]


def is_approved(kind: str, doc: Dict[str, Any]) -> bool:
    return status_of(kind, doc) == ReviewStatus.approved.value


def _check(decision: ReviewDecision, status: str, actor: Actor, owner_id: Optional[str],
           stored: Dict[str, Any]) -> None:
    """Raise ValueError (invalid transition) or ReviewPermissionError (role / ownership)."""
    S = ReviewStatus
    is_owner = owner_id == actor.sub

    if actor.individual:
        if not is_owner:
            raise ReviewPermissionError("Solo puedes revisar tu propio contenido.")
        if decision == ReviewDecision.reopen and status == S.pending.value:
            raise ValueError("El contenido ya está pendiente de revisión.")
        if decision == ReviewDecision.approve and status == S.approved.value:
            raise ValueError("El contenido ya está aprobado.")
        if decision == ReviewDecision.reject and status == S.rejected.value:
            raise ValueError("El contenido ya está rechazado.")
        allowed = {
            ReviewDecision.submit:          (S.pending, S.changes_requested),
            ReviewDecision.review:          (S.in_review,),
            ReviewDecision.request_changes: (S.in_review, S.reviewed),
        }.get(decision)
        if allowed and status not in {s.value for s in allowed}:
            raise ValueError(_bad_stage(decision, status))
        return                                      # approve / reject / reopen: any stage

    roles = actor.roles
    if decision == ReviewDecision.submit:
        if not is_owner:
            raise ReviewPermissionError("Solo el autor puede enviar su contenido a revisión.")
        if ROLE_WRITER not in roles:
            raise ReviewPermissionError("Necesitas el rol redactor para enviar contenido a revisión.")
        if status not in (S.pending.value, S.changes_requested.value):
            raise ValueError(_bad_stage(decision, status))
        return

    if decision == ReviewDecision.reopen:
        if is_owner and status in QUEUE_STATUSES:
            return                                  # the author withdraws the submission
        if ROLE_APPROVER in roles and status in (S.approved.value, S.rejected.value):
            return                                  # an approver revokes a decision
        if status == S.pending.value:
            raise ValueError("El contenido ya está pendiente de revisión.")
        raise ReviewPermissionError("No puedes reabrir este contenido en su etapa actual.")

    if is_owner:
        raise ReviewPermissionError("No puedes revisar ni aprobar tu propio contenido.")

    if decision == ReviewDecision.review:
        if ROLE_REVIEWER not in roles:
            raise ReviewPermissionError("Necesitas el rol revisor.")
        if status != S.in_review.value:
            raise ValueError(_bad_stage(decision, status))
        return

    if decision == ReviewDecision.request_changes:
        if status == S.in_review.value and ROLE_REVIEWER in roles:
            return
        if status == S.reviewed.value and ROLE_APPROVER in roles:
            return
        if status not in QUEUE_STATUSES:
            raise ValueError(_bad_stage(decision, status))
        raise ReviewPermissionError("Tu rol no actúa sobre el contenido en esta etapa.")

    # approve / reject
    if ROLE_APPROVER not in roles:
        raise ReviewPermissionError("Necesitas el rol aprobador.")
    if status != S.reviewed.value:
        raise ValueError("El contenido debe estar revisado antes de aprobarlo o rechazarlo.")
    if stored.get("reviewedBy") == actor.sub:
        raise ReviewPermissionError("Quien revisó el contenido no puede aprobarlo: debe hacerlo otra persona.")


_STAGE_LABEL = {
    "pending": "pendiente", "in_review": "en revisión", "reviewed": "revisado",
    "changes_requested": "con cambios solicitados", "approved": "aprobado", "rejected": "rechazado",
}


def _bad_stage(decision: ReviewDecision, status: str) -> str:
    return f"No se puede «{decision.value}» un contenido {_STAGE_LABEL.get(status, status)}."


def decide(kind: str, doc: Dict[str, Any], decision: ReviewDecision, note: Optional[str],
           user_sub: str, user_name: str, now: Optional[datetime] = None, *,
           roles: Optional[Iterable[str]] = None, owner_id: Optional[str] = None) -> Dict[str, Any]:
    """New `review` object to store.

    Raises ValueError on an invalid transition and ReviewPermissionError when the
    actor's roles do not allow the action. `owner_id` defaults to doc["userId"].
    """
    actor = Actor.of(user_sub, user_name, roles)
    owner_id = owner_id if owner_id is not None else doc.get("userId", user_sub)
    note = " ".join((note or "").split()) or None
    if decision in NOTE_REQUIRED and not note:
        raise ValueError("Indica el motivo del rechazo." if decision == ReviewDecision.reject
                         else "Indica qué cambios hay que hacer.")
    if decision != ReviewDecision.reopen and not str(doc.get("content") or "").strip():
        raise ValueError("No hay contenido que revisar.")

    now = now or datetime.now(timezone.utc)
    current = effective(kind, doc)
    stored = dict(doc.get("review") or {})
    if current["changedSinceDecision"]:            # an edit voided the earlier stage
        stored = {k: v for k, v in stored.items() if k in ("history",)}
    _check(decision, current["status"], actor, owner_id, stored)

    status = _TARGET[decision].value
    event = {"at": now, "action": decision.value, "status": status, "note": note, "by": user_name}
    out = {
        **stored,
        "status":        status,
        "note":          note,
        "decidedAt":     now,
        "decidedBy":     user_sub,
        "decidedByName": user_name,
        "contentHash":   content_hash(kind, doc),
        "history":       (current["history"] + [event])[-MAX_HISTORY:],
    }
    if decision == ReviewDecision.submit:
        out.update(submittedAt=now, submittedBy=user_sub, submittedByName=user_name,
                   reviewedAt=None, reviewedBy=None, reviewedByName=None)
    elif decision == ReviewDecision.review:
        out.update(reviewedAt=now, reviewedBy=user_sub, reviewedByName=user_name)
    return out


def allowed_actions(kind: str, doc: Dict[str, Any], actor: Actor, owner_id: Optional[str]) -> List[str]:
    """Decisions the actor can take now (the UI shows only these buttons)."""
    status = status_of(kind, doc)
    stored = {} if effective(kind, doc)["changedSinceDecision"] else (doc.get("review") or {})
    has_content = bool(str(doc.get("content") or "").strip())
    out = []
    for decision in ReviewDecision:
        if decision != ReviewDecision.reopen and not has_content:
            continue
        try:
            _check(decision, status, actor, owner_id, stored)
        except (ValueError, ReviewPermissionError):
            continue
        out.append(decision.value)
    return out


def with_review(kind: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of the document with the derived review (and without the raw hash)."""
    return {**doc, "review": effective(kind, doc)}
