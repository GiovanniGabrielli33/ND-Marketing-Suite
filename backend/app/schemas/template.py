"""Pydantic schemas for the Templates module."""
from __future__ import annotations

from enum import Enum
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field

from app.schemas.common import FirestoreDocOut
from app.schemas.limits import DESCRIPTION, TEMPLATE, TagList


class TemplateType(str, Enum):
    book_concept = "book_concept"
    chapter      = "chapter"
    proposal     = "proposal"
    social_post  = "social_post"
    one_pager    = "one_pager"


class TemplateCreate(BaseModel):
    name:        str = Field(..., min_length=2, max_length=200)
    type:        TemplateType
    description: Optional[str] = Field(None, max_length=DESCRIPTION)
    content:     str = Field(..., max_length=TEMPLATE)   # may contain {placeholders}
    variables:   TagList = []   # e.g. ["client_name", "product"]
    isPublic:    bool = False


class TemplateUpdate(BaseModel):
    name:        Optional[str] = Field(None, min_length=2, max_length=200)
    description: Optional[str] = Field(None, max_length=DESCRIPTION)
    content:     Optional[str] = Field(None, max_length=TEMPLATE)
    variables:   Optional[TagList] = None
    isPublic:    Optional[bool] = None


class TemplateOut(FirestoreDocOut):
    id:          str
    name:        str
    type:        str
    description: Optional[str] = None
    content:     str = ""
    variables:   List[str] = []
    isPublic:    bool = False
    userId:      str
    usageCount:  int = 0


class TemplateListResponse(BaseModel):
    items: List[TemplateOut]
    total: int


class ApplyTemplateRequest(BaseModel):
    variables: Dict[str, Any] = {}
