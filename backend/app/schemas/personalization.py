"""Request schemas for content personalization by buyer segment (RF-MKT-02)."""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.segments import is_empty_segment, segment_key

MAX_SEGMENTS_PER_REQUEST = 5


class Segment(BaseModel):
    industry:    Optional[str] = Field(None, max_length=80, examples=["Fintech"])
    companySize: Optional[Literal["small", "medium", "enterprise"]] = Field(None, examples=["enterprise"])
    role:        Optional[str] = Field(None, max_length=80, examples=["CFO"])

    @field_validator("industry", "role", "companySize", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if isinstance(v, str):
            v = " ".join(v.split())
            return v or None
        return v

    @model_validator(mode="after")
    def _at_least_one_dimension(self):
        if is_empty_segment(self.model_dump()):
            raise ValueError("Cada segmento necesita al menos industria, tamaño de empresa o cargo.")
        return self


class PersonalizeRequest(BaseModel):
    segments: List[Segment] = Field(..., min_length=1, max_length=MAX_SEGMENTS_PER_REQUEST)
    chapterIds: Optional[List[str]] = Field(
        None,
        description="Chapters to adapt. Omit to adapt the whole book (original chapters only).",
    )

    @model_validator(mode="after")
    def _dedupe_segments(self):
        seen, unique = set(), []
        for seg in self.segments:
            key = segment_key(seg.model_dump())
            if key not in seen:
                seen.add(key)
                unique.append(seg)
        self.segments = unique
        return self
