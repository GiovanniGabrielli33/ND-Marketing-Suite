"""Pydantic schemas for multichannel publishing (RF-MKT-08).

A *publication* is one piece of content prepared for one channel: a LinkedIn
post, a blog article, an email… It points to the source content (book, chapter
or asset), can belong to a campaign item (RF-MKT-12), can be scheduled for a
date and time, and records how it was published (manually or, later, through
a channel integration).

Lifecycle:  draft ──schedule──▶ scheduled ──publish──▶ published
              ▲                     │  └────────────▶ failed
              └────unschedule───────┘

Publishing requires the content to be approved (`review`, RF-MKT-05).
`approvalStatus` is a legacy placeholder kept for old documents; the roles of
the approval workflow (RF-MKT-10, Hito 5) will build on `review`.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.schemas.analytics import MetricsSnapshot
from app.schemas.common import FirestoreDocOut
from app.schemas.review import ReviewOut

MAX_HISTORY = 100


class PublicationChannel(str, Enum):
    linkedin  = "linkedin"
    x         = "x"
    facebook  = "facebook"
    instagram = "instagram"
    blog      = "blog"
    email     = "email"


# Max characters of `content` per channel (None = no hard limit).
CHANNEL_LIMITS = {
    PublicationChannel.linkedin:  3000,
    PublicationChannel.x:         280,
    PublicationChannel.facebook:  63206,
    PublicationChannel.instagram: 2200,
    PublicationChannel.blog:      None,
    PublicationChannel.email:     None,
}

MAX_CONTENT = 200_000          # hard cap for blog / email bodies (HTML)


class PublicationStatus(str, Enum):
    draft     = "draft"
    scheduled = "scheduled"
    published = "published"
    failed    = "failed"


class SourceType(str, Enum):
    book    = "book"
    chapter = "chapter"   # original chapter, translation or segment variant
    asset   = "asset"


class PublicationSource(BaseModel):
    type:   SourceType
    refId:  str = Field(..., min_length=1)
    bookId: Optional[str] = None      # required when type == "chapter"

    @model_validator(mode="after")
    def _chapter_needs_book(self):
        if self.type == SourceType.chapter and not self.bookId:
            raise ValueError("bookId is required when source.type is 'chapter'.")
        return self


class StoredSource(PublicationSource):
    title: str = ""                   # snapshot, survives the source being deleted


class PublicationEvent(BaseModel):
    at:     datetime
    action: str                       # created, updated, adapted, scheduled, unscheduled, published
    note:   Optional[str] = None


def _check_content(channel: Optional[PublicationChannel], content: Optional[str]) -> None:
    if channel is None or content is None:
        return
    limit = CHANNEL_LIMITS[channel]
    if limit is not None and len(content) > limit:
        raise ValueError(
            f"content has {len(content)} characters; {channel.value} allows at most {limit}."
        )


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        raise ValueError("scheduledAt must include a timezone (e.g. 2026-10-25T09:00:00-03:00).")
    return value


class PublicationCreate(BaseModel):
    source:         PublicationSource
    channel:        PublicationChannel
    title:          Optional[str] = Field(None, max_length=300)
    content:        str = Field("", max_length=MAX_CONTENT)
    subject:        Optional[str] = Field(None, max_length=150)     # email only
    preheader:      Optional[str] = Field(None, max_length=150)     # email only
    scheduledAt:    Optional[datetime] = None
    campaignId:     Optional[str] = None
    campaignItemId: Optional[str] = None

    @field_validator("scheduledAt")
    @classmethod
    def _tz(cls, v):
        return _aware(v)

    @model_validator(mode="after")
    def _coherent(self):
        _check_content(self.channel, self.content)
        if self.campaignItemId and not self.campaignId:
            raise ValueError("campaignItemId requires campaignId.")
        return self


class PublicationUpdate(BaseModel):
    """Partial update of a draft or scheduled publication.

    `scheduledAt: null` unschedules it (back to draft); a date schedules it.
    """
    channel:     Optional[PublicationChannel] = None
    title:       Optional[str] = Field(None, max_length=300)
    content:     Optional[str] = Field(None, max_length=MAX_CONTENT)
    subject:     Optional[str] = Field(None, max_length=150)
    preheader:   Optional[str] = Field(None, max_length=150)
    scheduledAt: Optional[datetime] = None

    @field_validator("scheduledAt")
    @classmethod
    def _tz(cls, v):
        return _aware(v)


class MarkPublished(BaseModel):
    """Record a publication done by hand (copy/paste or export) or by an integration."""
    externalUrl: Optional[HttpUrl] = None
    publishedAt: Optional[datetime] = None          # defaults to now
    note:        Optional[str] = Field(None, max_length=500)

    @field_validator("publishedAt")
    @classmethod
    def _tz(cls, v):
        return _aware(v)


class AdaptRequest(BaseModel):
    """Generate the channel-specific version of the content with AI."""
    language:     str = Field("Español", min_length=2, max_length=40)   # name or code ("es")
    tone:         str = Field("professional", max_length=40)
    instructions: Optional[str] = Field(None, max_length=1000)


class PublicationOut(FirestoreDocOut):
    id:             str
    userId:         str
    source:         StoredSource
    channel:        PublicationChannel
    title:          Optional[str] = None
    content:        str = ""
    subject:        Optional[str] = None
    preheader:      Optional[str] = None
    status:         PublicationStatus = PublicationStatus.draft
    approvalStatus: str = "not_required"
    scheduledAt:    Optional[datetime] = None
    publishedAt:    Optional[datetime] = None
    externalUrl:    Optional[str] = None
    error:          Optional[str] = None
    campaignId:     Optional[str] = None
    campaignItemId: Optional[str] = None
    history:        List[PublicationEvent] = []
    adaptJobId:     Optional[str] = None
    review:         Optional[ReviewOut] = None   # RF-MKT-05, derived on read
    metrics:        Optional[MetricsSnapshot] = None   # RF-MKT-11, latest snapshot
    # Derived on read
    characterCount: int = 0
    characterLimit: Optional[int] = None


class PublicationListResponse(BaseModel):
    items: List[PublicationOut]
    total: int
