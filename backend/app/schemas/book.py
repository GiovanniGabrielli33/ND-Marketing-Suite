"""Pydantic schemas for Book Concepts and Chapters."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, ConfigDict

from app.schemas.limits import DESCRIPTION, SHORT, TagList

# Upper bound for an AI-generated outline (wizard selector + generate endpoint).
MAX_CHAPTERS = 15


class BookStatus(str, Enum):
    draft     = "draft"
    outlined  = "outlined"
    generated = "generated"
    published = "published"


class ChapterStatus(str, Enum):
    pending   = "pending"
    generated = "generated"
    edited    = "edited"
    draft     = "draft"


class ContentType(str, Enum):
    full  = "full"
    long  = "long"
    short = "short"


class WritingStyle(str, Enum):
    professional   = "professional"
    conversational = "conversational"
    academic       = "academic"
    creative       = "creative"
    technical      = "technical"
    persuasive     = "persuasive"


# ── Chapter ───────────────────────────────────────────────────────────────────
class ChapterBase(BaseModel):
    title: str       = Field(..., max_length=255)
    description: Optional[str] = Field(None, max_length=DESCRIPTION)


class ChapterCreate(ChapterBase):
    pass


class ChapterUpdate(BaseModel):
    title:       Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=DESCRIPTION)


class ChapterOut(ChapterBase):
    id:               str
    book_id:          str = Field(alias="bookId")
    order_index:      int = Field(alias="orderIndex")
    status:           ChapterStatus
    word_count:       int = Field(0, alias="wordCount")
    content_available: bool = Field(False, alias="contentAvailable")
    created_at:       datetime = Field(alias="createdAt")
    updated_at:       datetime = Field(alias="updatedAt")

    model_config = ConfigDict(populate_by_name=True)


class ChapterReorder(BaseModel):
    chapter_ids: List[str] = Field(..., alias="chapterIds", min_length=1)

    model_config = ConfigDict(populate_by_name=True)


class ChapterContentSave(BaseModel):
    content: str   = Field(..., max_length=100_000)
    format:  str   = Field("html", pattern="^(html|markdown)$")


# ── Book ──────────────────────────────────────────────────────────────────────
# NOTE: `document_type` (JSON alias "contentType") is the book's DOCUMENT GENRE
# (whitepaper / ebook / guide / case_study / report) — a different concept from
# GenerateContentRequest.content_type below, which controls generated-text
# LENGTH (full / long / short). They share a JSON key name by historical
# accident (the frontend's book-intake form field is called "contentType");
# they are NOT interchangeable. `writing_style` here DOES reuse the same
# WritingStyle vocabulary as GenerateContentRequest.style and is meant to be
# forwarded to it when generating content for this book.
class BookCreate(BaseModel):
    title:           str            = Field(..., max_length=255)
    description:     str            = Field(..., min_length=10, max_length=DESCRIPTION)
    keywords:        TagList        = Field(default_factory=list)
    writing_style:   Optional[str]  = Field(None, alias="writingStyle", max_length=SHORT)
    document_type:   Optional[str]  = Field(None, alias="contentType", max_length=SHORT)
    target_audience: Optional[str]  = Field(None, alias="targetAudience", max_length=DESCRIPTION)
    # How many chapters the user asked for in the wizard (the AI outline uses it).
    chapter_count:   int            = Field(5, ge=1, le=MAX_CHAPTERS, alias="chapterCount")

    model_config = ConfigDict(populate_by_name=True)


class BookUpdate(BaseModel):
    title:           Optional[str]       = Field(None, max_length=255)
    description:     Optional[str]       = Field(None, max_length=DESCRIPTION)
    keywords:        Optional[TagList]   = None
    writing_style:   Optional[str]       = Field(None, alias="writingStyle", max_length=SHORT)
    document_type:   Optional[str]       = Field(None, alias="contentType", max_length=SHORT)
    target_audience: Optional[str]       = Field(None, alias="targetAudience", max_length=DESCRIPTION)
    chapter_count:   Optional[int]       = Field(None, ge=1, le=MAX_CHAPTERS, alias="chapterCount")

    model_config = ConfigDict(populate_by_name=True)


class BookOut(BaseModel):
    id:              str
    title:           str
    description:     str
    keywords:        List[str]
    status:          BookStatus
    writing_style:   Optional[str] = Field(None, alias="writingStyle")
    document_type:   Optional[str] = Field(None, alias="contentType")
    target_audience: Optional[str] = Field(None, alias="targetAudience")
    user_id:         str      = Field(alias="userId")
    chapters:        List[ChapterOut] = []
    created_at:      datetime = Field(alias="createdAt")
    updated_at:      datetime = Field(alias="updatedAt")

    model_config = ConfigDict(populate_by_name=True)


class BookListItem(BaseModel):
    id:            str
    title:         str
    status:        BookStatus
    chapter_count: int      = Field(0, alias="chapterCount")
    created_at:    datetime = Field(alias="createdAt")
    updated_at:    datetime = Field(alias="updatedAt")

    model_config = ConfigDict(populate_by_name=True)


class BookListResponse(BaseModel):
    data:  List[BookListItem]
    total: int
    page:  int
    limit: int


# ── Generation params ─────────────────────────────────────────────────────────
class GenerateChaptersRequest(BaseModel):
    chapter_count: int  = Field(5, ge=1, le=MAX_CHAPTERS, alias="chapterCount")
    # The book already has chapters → the caller must opt in explicitly, because
    # the new outline REPLACES them (content, translations and variants included).
    replace:       bool = False

    model_config = ConfigDict(populate_by_name=True)


class GenerateContentRequest(BaseModel):
    content_type: ContentType  = Field(ContentType.long,         alias="contentType")
    style:        WritingStyle = Field(WritingStyle.professional, alias="style")
    language:     str          = Field("en", max_length=5)
    # Edit flow: only write chapters that have no content yet (new ones), keeping
    # what the user already edited.
    only_missing: bool         = Field(False, alias="onlyMissing")

    model_config = ConfigDict(populate_by_name=True)


class RefineContentRequest(BaseModel):
    instruction:     str           = Field(..., max_length=500)
    # What the user currently sees in the editor (may include unsaved edits).
    # Falls back to the stored chapter content when omitted.
    current_content: Optional[str] = Field(None, max_length=200_000, alias="currentContent")

    model_config = ConfigDict(populate_by_name=True)
