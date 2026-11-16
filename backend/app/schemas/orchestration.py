"""Schemas for the multi-agent orchestration (RF-MKT-03). See app/services/orchestrator.py."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator

RunStatus = Literal["queued", "running", "waiting_review", "done", "failed"]
StageStatus = Literal["pending", "running", "done", "failed", "skipped"]


class RunCreate(BaseModel):
    topic:              str = Field(..., min_length=3, max_length=300)
    audience:           str = Field("", max_length=300)
    focusKeyword:       str = Field("", max_length=100)
    keywords:           List[str] = Field(default_factory=list, max_length=10)
    instructions:       str = Field("", max_length=2000)
    urls:               List[HttpUrl] = Field(default_factory=list, max_length=3)
    bookId:             Optional[str] = None
    language:           str = Field("Español", max_length=40)
    tone:               str = Field("professional", max_length=40)
    pauseAfterResearch: bool = False

    @field_validator("keywords")
    @classmethod
    def _clean(cls, v: List[str]) -> List[str]:
        return [k.strip()[:80] for k in v if k.strip()]


class Fact(BaseModel):
    fact:   str = Field(..., min_length=3, max_length=400)
    source: str = Field(..., max_length=10)


class DossierEdit(BaseModel):
    """What the user may change while the run waits after the research stage."""
    focusKeyword:  Optional[str] = Field(None, max_length=100)
    angle:         Optional[str] = Field(None, min_length=10, max_length=600)
    keyPoints:     Optional[List[str]] = Field(None, min_length=2, max_length=8)
    outline:       Optional[List[str]] = Field(None, min_length=3, max_length=7)
    audiencePains: Optional[List[str]] = Field(None, max_length=6)
    facts:         Optional[List[Fact]] = Field(None, max_length=10)


class StageOut(BaseModel):
    key:        str
    label:      str
    agent:      str
    status:     StageStatus
    startedAt:  Optional[datetime] = None
    finishedAt: Optional[datetime] = None
    summary:    Optional[str] = None           # the hand-off note shown in the timeline
    output:     Optional[Dict[str, Any]] = None
    error:      Optional[str] = None


class RunOut(BaseModel):
    id:                 str
    status:             RunStatus
    brief:              Dict[str, Any]
    pauseAfterResearch: bool = False
    stages:             List[StageOut]
    assetId:            Optional[str] = None
    infographicAssetId: Optional[str] = None
    error:              Optional[str] = None
    createdAt:          Optional[datetime] = None
    updatedAt:          Optional[datetime] = None


class RunList(BaseModel):
    items: List[RunOut]
    total: int
