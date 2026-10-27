"""Schemas for the content library (RF-MKT-04): brand assets, categories/tags and search."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import FirestoreDocOut

MAX_TAGS = 15
MAX_TAG_LEN = 30
MAX_CATEGORY_LEN = 50


class LibraryItemType(str, Enum):
    book        = "book"
    chapter     = "chapter"
    asset       = "asset"
    template    = "template"
    publication = "publication"
    brand_asset = "brand_asset"


# Types whose category/tags can be edited through PATCH /library/items/{type}/{id}.
# Chapters inherit the book's labels.
TAGGABLE_TYPES = (LibraryItemType.book, LibraryItemType.asset, LibraryItemType.template,
                  LibraryItemType.publication, LibraryItemType.brand_asset)


class BrandAssetKind(str, Enum):
    logo     = "logo"
    image    = "image"
    document = "document"


def clean_tags(values: Optional[List[str]]) -> List[str]:
    """Trim, lowercase, collapse spaces and de-duplicate, keeping the given order."""
    out: List[str] = []
    for raw in values or []:
        tag = " ".join((raw or "").split()).lstrip("#").lower()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LEN:
            raise ValueError(f"Cada etiqueta puede tener hasta {MAX_TAG_LEN} caracteres.")
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise ValueError(f"Máximo {MAX_TAGS} etiquetas.")
    return out


def clean_category(value: Optional[str]) -> Optional[str]:
    value = " ".join((value or "").split())
    if len(value) > MAX_CATEGORY_LEN:
        raise ValueError(f"La categoría puede tener hasta {MAX_CATEGORY_LEN} caracteres.")
    return value or None


class LibraryMetaUpdate(BaseModel):
    """category / tags of any library item. A field left out is not changed."""
    category: Optional[str]       = None
    tags:     Optional[List[str]] = None

    @field_validator("category")
    @classmethod
    def _category(cls, v: Optional[str]) -> Optional[str]:
        return clean_category(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        return None if v is None else clean_tags(v)


class BrandAssetUpdate(BaseModel):
    name:        Optional[str]            = Field(None, min_length=1, max_length=120)
    kind:        Optional[BrandAssetKind] = None
    description: Optional[str]            = Field(None, max_length=500)
    category:    Optional[str]            = None
    tags:        Optional[List[str]]      = None

    @field_validator("category")
    @classmethod
    def _category(cls, v: Optional[str]) -> Optional[str]:
        return clean_category(v)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        return None if v is None else clean_tags(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = " ".join(v.split())
        if not v:
            raise ValueError("El nombre no puede quedar vacío.")
        return v


class BrandAssetOut(FirestoreDocOut):
    id:           str
    userId:       str
    name:         str
    kind:         str
    description:  Optional[str] = None
    category:     Optional[str] = None
    tags:         List[str]     = []
    fileName:     str
    mimeType:     str
    sizeBytes:    int
    width:        Optional[int] = None
    height:       Optional[int] = None


class LibraryItem(BaseModel):
    type:      LibraryItemType
    id:        str
    title:     str
    subtitle:  Optional[str]  = None      # asset type, channel, template type, file kind…
    category:  Optional[str]  = None
    tags:      List[str]      = []
    excerpt:   Optional[str]  = None
    language:  Optional[str]  = None
    bookId:    Optional[str]  = None
    editable:  bool           = True      # False for shared templates of other users
    updatedAt: Optional[datetime] = None
    extra:     Dict[str, Any] = {}


class FacetCount(BaseModel):
    value: str
    count: int


class LibraryFacets(BaseModel):
    types:      List[FacetCount] = []
    categories: List[FacetCount] = []
    tags:       List[FacetCount] = []


class LibraryResponse(BaseModel):
    items:     List[LibraryItem]
    total:     int
    facets:    LibraryFacets
    truncated: bool = False   # True when the per-type scan cap was reached
