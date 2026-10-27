"""Schemas for content review (RF-MKT-05). See app/services/review.py."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator

from app.services.review import ReviewDecision


class ReviewKind(str, Enum):
    chapter     = "chapter"
    asset       = "asset"
    publication = "publication"


class ReviewEvent(BaseModel):
    at:     datetime
    action: str
    note:   Optional[str] = None
    by:     Optional[str] = None


class ReviewOut(BaseModel):
    status:               str = "pending"
    changedSinceDecision: bool = False
    lastDecision:         Optional[str] = None
    note:                 Optional[str] = None
    decidedAt:            Optional[datetime] = None
    decidedByName:        Optional[str] = None
    history:              List[ReviewEvent] = []


class ReviewRequest(BaseModel):
    decision: ReviewDecision
    note:     Optional[str] = Field(None, max_length=1000)
    bookId:   Optional[str] = None          # required for chapters

    @model_validator(mode="after")
    def _reason(self):
        if self.decision == ReviewDecision.reject and not (self.note or "").strip():
            raise ValueError("Indica el motivo del rechazo.")
        return self
