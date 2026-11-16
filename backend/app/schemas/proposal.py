"""Pydantic schemas for the Proposals module."""
from __future__ import annotations

from enum import Enum
from typing import Optional, List
from pydantic import BaseModel, Field

from app.schemas.common import FirestoreDocOut
from app.schemas.limits import DESCRIPTION, DOCUMENT, PROMPT, SHORT


class ProposalStatus(str, Enum):
    draft      = "draft"
    generated  = "generated"
    sent       = "sent"
    accepted   = "accepted"
    rejected   = "rejected"


class ProposalCreate(BaseModel):
    title:       str = Field(..., min_length=3, max_length=200)
    clientName:  str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=DESCRIPTION)
    bookId:      Optional[str] = Field(None, max_length=SHORT)   # optional reference to a book concept


class ProposalUpdate(BaseModel):
    title:       Optional[str] = Field(None, min_length=3, max_length=200)
    clientName:  Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=DESCRIPTION)
    status:      Optional[ProposalStatus] = None
    content:     Optional[str] = Field(None, max_length=DOCUMENT)   # HTML/markdown body


class GenerateProposalRequest(BaseModel):
    """Ask the LLM to draft the proposal body from title + description."""
    style:       str = Field("professional", max_length=SHORT)
    language:    str = Field("es", max_length=SHORT)
    customPrompt: Optional[str] = Field(None, max_length=PROMPT)


class ExportProposalRequest(BaseModel):
    format: str = Field("pdf", pattern="^(pdf|docx)$")


class ProposalOut(FirestoreDocOut):
    id:          str
    title:       str
    clientName:  str
    description: Optional[str] = None
    status:      str
    content:     Optional[str] = None
    userId:      str
    bookId:      Optional[str] = None
    downloadUrl: Optional[str] = None    # set only after an export


class ProposalListResponse(BaseModel):
    items: List[ProposalOut]
    total: int
