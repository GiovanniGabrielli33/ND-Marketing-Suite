"""Pydantic schemas for the Marketing Assets module."""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional, List
from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import FirestoreDocOut


class AssetType(str, Enum):
    article      = "article"
    newsletter   = "newsletter"
    one_pager    = "one_pager"
    whitepaper   = "whitepaper"
    social_post  = "social_post"
    infographic  = "infographic"
    image        = "image"


class AssetStatus(str, Enum):
    pending    = "pending"
    generating = "generating"
    ready      = "ready"
    error      = "error"


class GenerateOnePagerRequest(BaseModel):
    bookId:      Optional[str] = None   # redundant: the book comes from the URL path
    style:       str = "professional"
    language:    str = "es"
    maxPages:    int = Field(2, ge=1, le=5)


class GenerateWhitepaperRequest(BaseModel):
    bookId:      Optional[str] = None   # redundant: the book comes from the URL path
    chapterIds:  Optional[List[str]] = None   # None = all chapters
    style:       str = "academic"
    language:    str = "es"


class GenerateSocialPostsRequest(BaseModel):
    bookId:      Optional[str] = None   # redundant: the book comes from the URL path
    chapterId:   Optional[str] = None
    platforms:   List[str] = ["linkedin", "twitter", "instagram"]
    tone:        str = "professional"
    language:    str = "es"


class GenerateInfographicRequest(BaseModel):
    bookId:      Optional[str] = None   # redundant: the book comes from the URL path
    chapterId:   Optional[str] = None
    style:       str = "modern"
    language:    str = Field("Español", max_length=40)


# ── RF-MKT-01: generic generation from a brief or a book ─────────────────────
SOCIAL_PLATFORMS = ("linkedin", "twitter", "facebook", "instagram")


class AssetBrief(BaseModel):
    """Topic + keywords + brief: the 'tema, palabras clave o brief' of RF-MKT-01."""
    topic:    str            = Field(..., min_length=3, max_length=200)
    keywords: List[str]      = Field(default_factory=list, max_length=15)
    brief:    Optional[str]  = Field(None, max_length=3000)
    audience: Optional[str]  = Field(None, max_length=200)

    @field_validator("topic")
    @classmethod
    def _topic_not_blank(cls, v: str) -> str:
        if len(v.strip()) < 3:
            raise ValueError("El tema debe tener al menos 3 caracteres.")
        return v.strip()

    @field_validator("keywords")
    @classmethod
    def _clean_keywords(cls, v: List[str]) -> List[str]:
        out = []
        for k in v:
            k = (k or "").strip()
            if len(k) > 60:
                raise ValueError("Cada palabra clave puede tener hasta 60 caracteres.")
            if k and k.lower() not in {o.lower() for o in out}:
                out.append(k)
        return out


class GenerateAssetRequest(BaseModel):
    type:      Literal["article", "newsletter", "one_pager", "whitepaper", "social_post"]
    bookId:    Optional[str]        = None
    brief:     Optional[AssetBrief] = None
    language:  str                  = Field("Español", min_length=2, max_length=40)
    tone:      str                  = Field("professional", max_length=40)
    platforms: List[str]            = Field(default_factory=lambda: ["linkedin", "twitter", "instagram"])

    @model_validator(mode="after")
    def _one_source(self):
        if bool(self.bookId) == bool(self.brief):
            raise ValueError("Indica un libro (bookId) o un brief, pero no ambos.")
        if self.type == "social_post":
            bad = [p for p in self.platforms if p not in SOCIAL_PLATFORMS]
            if bad or not self.platforms:
                raise ValueError(f"Plataformas válidas: {', '.join(SOCIAL_PLATFORMS)}.")
            self.platforms = list(dict.fromkeys(self.platforms))
        return self


class AssetOut(FirestoreDocOut):
    id:          str
    type:        str
    bookId:      Optional[str] = None
    userId:      str
    status:      str
    title:       Optional[str] = None
    content:     Optional[str] = None    # HTML / JSON / markdown depending on type
    downloadUrl: Optional[str] = None    # absent while the asset is still pending
    mimeType:    Optional[str] = None
    source:      Optional[str] = None    # "brief" | "book" (RF-MKT-01 generator)
    language:    Optional[str] = None
    error:       Optional[str] = None    # last failure reason, when status == "error"


class AssetListResponse(BaseModel):
    items: List[AssetOut]
    total: int
