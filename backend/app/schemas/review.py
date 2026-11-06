"""Schemas for content review and the approval workflow (RF-MKT-05 / RF-MKT-10).
See app/services/review.py."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator

from app.services.review import NOTE_REQUIRED, ReviewDecision


class ReviewKind(str, Enum):
    chapter     = "chapter"
    asset       = "asset"
    publication = "publication"


class ReviewEvent(BaseModel):
    at:     datetime
    action: str
    status: Optional[str] = None
    note:   Optional[str] = None
    by:     Optional[str] = None


class ReviewOut(BaseModel):
    status:               str = "pending"
    changedSinceDecision: bool = False
    lastDecision:         Optional[str] = None
    note:                 Optional[str] = None
    decidedAt:            Optional[datetime] = None
    decidedByName:        Optional[str] = None
    submittedAt:          Optional[datetime] = None
    submittedByName:      Optional[str] = None
    reviewedAt:           Optional[datetime] = None
    reviewedByName:       Optional[str] = None
    history:              List[ReviewEvent] = []
    actions:              List[str] = []          # what the current user can do now


class ReviewRequest(BaseModel):
    decision: ReviewDecision
    note:     Optional[str] = Field(None, max_length=1000)
    bookId:   Optional[str] = None          # required for chapters

    @model_validator(mode="after")
    def _reason(self):
        if self.decision in NOTE_REQUIRED and not (self.note or "").strip():
            raise ValueError("Indica el motivo del rechazo." if self.decision == ReviewDecision.reject
                             else "Indica qué cambios hay que hacer.")
        return self


class ReviewerProfile(BaseModel):
    mode:          str                 # "individual" | "roles"
    roles:         List[str]
    queueStatuses: List[str]           # stages this user acts on in other people's content


class ReviewItem(BaseModel):
    """A piece of content as a reviewer sees it (may belong to another user)."""
    kind:      ReviewKind
    id:        str
    bookId:    Optional[str] = None
    bookTitle: Optional[str] = None
    title:     str = ""
    content:   str = ""
    channel:   Optional[str] = None
    subject:   Optional[str] = None
    preheader: Optional[str] = None
    type:      Optional[str] = None     # asset type
    mimeType:  Optional[str] = None
    ownerName: Optional[str] = None
    isOwner:   bool = False
    review:    ReviewOut


class QueueEntry(BaseModel):
    kind:            ReviewKind
    id:              str
    bookId:          Optional[str] = None
    title:           str = ""
    detail:          Optional[str] = None     # book title / channel / asset type
    status:          str
    ownerName:       Optional[str] = None
    isOwner:         bool = False
    submittedAt:     Optional[datetime] = None
    updatedAt:       Optional[datetime] = None
    lastActorName:   Optional[str] = None


class QueueResponse(BaseModel):
    items: List[QueueEntry]
    total: int
