"""Schemas for the SEO evaluation (RF-MKT-06). See app/services/seo.py."""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

ContentType = Literal["article", "blog", "chapter", "whitepaper", "newsletter", "one_pager", "email", "other"]


class SeoAnalyzeRequest(BaseModel):
    content:         str = Field(..., max_length=200_000)
    title:           str = Field("", max_length=300)
    focusKeyword:    str = Field("", max_length=100)
    metaDescription: str = Field("", max_length=500)
    slug:            str = Field("", max_length=200)
    language:        str = Field("es", max_length=10)
    contentType:     ContentType = "article"


class SeoCheck(BaseModel):
    id:         str
    label:      str
    weight:     int
    status:     Literal["pass", "warn", "fail", "na"]
    message:    str
    suggestion: Optional[str] = None
    value:      Optional[float] = None


class SeoStats(BaseModel):
    words:          int
    sentences:      int
    paragraphs:     int
    readingMinutes: int
    keywordCount:   int
    keywordDensity: float
    readability:    Optional[float] = None
    headings:       Dict[str, int]
    links:          int
    images:         int


class SeoReport(BaseModel):
    score:       int
    grade:       Literal["good", "ok", "poor"]
    checks:      List[SeoCheck]
    suggestions: List[str]
    stats:       SeoStats
    language:    str
    contentType: str


# ── SEO data stored on each piece (chapter, asset, blog publication) ─────────
class SeoFields(BaseModel):
    """PUT body: a field left out (None) is unchanged; "" clears it."""
    focusKeyword:    Optional[str] = Field(None, max_length=100)
    metaTitle:       Optional[str] = Field(None, max_length=120)
    metaDescription: Optional[str] = Field(None, max_length=300)
    slug:            Optional[str] = Field(None, max_length=200)
    bookId:          Optional[str] = None                 # required for chapters


class SeoData(BaseModel):
    focusKeyword:    str = ""
    metaTitle:       str = ""
    metaDescription: str = ""
    slug:            str = ""
    lastScore:       Optional[int] = None
    updatedAt:       Optional[datetime] = None


class SeoState(BaseModel):
    kind:        str
    id:          str
    title:       str
    contentType: str
    seo:         SeoData
    report:      SeoReport


class SeoSuggestRequest(BaseModel):
    focusKeyword: Optional[str] = Field(None, max_length=100)   # default: the stored one
    bookId:       Optional[str] = None


class KeywordSuggestion(BaseModel):
    keyword: str
    reason:  str = ""


class SeoSuggestions(BaseModel):
    keywords:        List[KeywordSuggestion]
    metaTitle:       str
    metaDescription: str
    slug:            str
    warnings:        List[str] = []
