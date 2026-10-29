"""Pydantic schemas for the Campaigns module (RF-MKT-12).

A campaign groups content pieces (books, chapters/variants, assets) around
objectives and a schedule (start/end dates + milestones).

Dates are stored in Firestore as ISO strings (YYYY-MM-DD): Firestore has no
`date` type, so the router dumps with `mode="json"` and the *Out schemas parse
them back.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import FirestoreDocOut

MAX_OBJECTIVES = 10
MAX_MILESTONES = 50
MAX_ITEMS = 200


class CampaignStatus(str, Enum):
    draft     = "draft"
    planned   = "planned"
    active    = "active"
    paused    = "paused"
    completed = "completed"
    cancelled = "cancelled"


class CampaignItemType(str, Enum):
    book    = "book"
    chapter = "chapter"   # original chapter, translation or segment variant
    asset   = "asset"


# ── Objectives ────────────────────────────────────────────────────────────────
class CampaignObjective(BaseModel):
    id:           Optional[str] = None            # generated server-side when missing
    title:        str = Field(..., min_length=2, max_length=200)
    metric:       Optional[str] = Field(None, max_length=80)   # e.g. "Leads calificados"
    targetValue:  Optional[float] = Field(None, ge=0)
    currentValue: Optional[float] = Field(None, ge=0)

    @field_validator("title", "metric")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v


class CampaignObjectiveOut(CampaignObjective):
    """RF-MKT-11: `autoTracked` = currentValue comes from the content analytics."""
    autoTracked:   bool = False
    trackedMetric: Optional[str] = None     # analytics counter the metric maps to, if any


# ── Milestones (cronograma) ───────────────────────────────────────────────────
class CampaignMilestone(BaseModel):
    id:      Optional[str] = None
    title:   str = Field(..., min_length=2, max_length=200)
    dueDate: date
    done:    bool = False

    @field_validator("title")
    @classmethod
    def _strip(cls, v):
        return v.strip()


class MilestoneToggle(BaseModel):
    done: bool


# ── Associated content ────────────────────────────────────────────────────────
class CampaignItemCreate(BaseModel):
    type:          CampaignItemType
    refId:         str = Field(..., min_length=1)
    bookId:        Optional[str] = None            # required when type == "chapter"
    channel:       Optional[str] = Field(None, max_length=40)   # e.g. "linkedin", "email"
    scheduledDate: Optional[date] = None

    @model_validator(mode="after")
    def _chapter_needs_book(self):
        if self.type == CampaignItemType.chapter and not self.bookId:
            raise ValueError("bookId is required when type is 'chapter'.")
        return self


class CampaignItem(BaseModel):
    id:            str
    type:          CampaignItemType
    refId:         str
    bookId:        Optional[str] = None
    title:         str = ""                        # snapshot, survives the source being deleted
    channel:       Optional[str] = None
    scheduledDate: Optional[date] = None


# ── Campaign ──────────────────────────────────────────────────────────────────
def _check_window(start: Optional[date], end: Optional[date], milestones) -> None:
    """Shared coherence rules; raises ValueError (→ 422)."""
    if start and end and end < start:
        raise ValueError("endDate must be on or after startDate.")
    for m in milestones or []:
        if (start and m.dueDate < start) or (end and m.dueDate > end):
            raise ValueError(
                f"Milestone '{m.title}' ({m.dueDate.isoformat()}) is outside the campaign dates."
            )


class CampaignCreate(BaseModel):
    name:        str = Field(..., min_length=2, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    status:      CampaignStatus = CampaignStatus.draft
    startDate:   Optional[date] = None
    endDate:     Optional[date] = None
    channels:    List[str] = Field(default_factory=list, max_length=10)
    objectives:  List[CampaignObjective] = Field(default_factory=list, max_length=MAX_OBJECTIVES)
    milestones:  List[CampaignMilestone] = Field(default_factory=list, max_length=MAX_MILESTONES)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v):
        return v.strip()

    @model_validator(mode="after")
    def _coherent(self):
        _check_window(self.startDate, self.endDate, self.milestones)
        return self


class CampaignUpdate(BaseModel):
    """Partial update. Lists, when sent, REPLACE the stored list."""
    name:        Optional[str] = Field(None, min_length=2, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    status:      Optional[CampaignStatus] = None
    startDate:   Optional[date] = None
    endDate:     Optional[date] = None
    channels:    Optional[List[str]] = Field(None, max_length=10)
    objectives:  Optional[List[CampaignObjective]] = Field(None, max_length=MAX_OBJECTIVES)
    milestones:  Optional[List[CampaignMilestone]] = Field(None, max_length=MAX_MILESTONES)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v):
        return v.strip() if isinstance(v, str) else v


class CampaignOut(FirestoreDocOut):
    id:          str
    userId:      str
    name:        str
    description: Optional[str] = None
    status:      str = CampaignStatus.draft.value
    startDate:   Optional[date] = None
    endDate:     Optional[date] = None
    channels:    List[str] = []
    objectives:  List[CampaignObjectiveOut] = []
    milestones:  List[CampaignMilestone] = []
    items:       List[CampaignItem] = []
    # Derived on read (see routers/campaigns.py::_with_progress)
    milestoneProgress: float = 0.0     # done / total, 0..1
    itemCount:   int = 0


class CampaignListResponse(BaseModel):
    items: List[CampaignOut]
    total: int
