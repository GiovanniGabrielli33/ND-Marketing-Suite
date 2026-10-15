"""Shared base for API response schemas built straight from Firestore documents."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class FirestoreDocOut(BaseModel):
    """
    Base for every *Out schema whose input is a raw Firestore document.

    - Timestamps: Firestore returns them as `datetime` (DatetimeWithNanoseconds).
      They are typed as `datetime` here (ISO strings are parsed too) and FastAPI
      serializes them back to ISO-8601 strings in the JSON response. Typing them
      as `str` made these endpoints fail with 500 on real data — Pydantic v2 does
      not coerce datetime → str.
    - Optional fields in subclasses MUST declare a default: in Pydantic v2
      `Optional[str]` without a default is a *required* field, so any document
      created before the field existed (or still pending) broke the response.
    """
    model_config = ConfigDict(from_attributes=True)

    createdAt: Optional[datetime] = None
    updatedAt: Optional[datetime] = None
