"""Content library (RF-MKT-04): turn books, chapters, assets, templates,
publications and brand assets into one list of items, and search it.

Firestore has no full-text search, so documents are loaded per user (owner
filter only, no composite index) and matched here. A user has tens to a few
hundred documents, so a linear scan per request is fine; each source is capped
(SCAN_CAP) and the response says when the cap was reached.
"""
from __future__ import annotations

import unicodedata
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from app.schemas.library import FacetCount, LibraryFacets, LibraryItem, LibraryItemType
from app.services.publication_export import html_to_text

SCAN_CAP = 500            # documents read per source
CHAPTER_BOOKS_CAP = 50    # books whose chapters are scanned on a text search
BODY_CHARS = 60_000       # body text considered for matching
EXCERPT_CHARS = 220

MIN_DATE = datetime.min.replace(tzinfo=timezone.utc)


# ── Text helpers ──────────────────────────────────────────────────────────────
def normalize(text: Optional[str]) -> str:
    """Lowercase without accents, so 'campaña' matches 'campana' and vice versa."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def plain_text(value: Optional[str]) -> str:
    value = (value or "")[:BODY_CHARS]
    if "<" in value and ">" in value:
        value = html_to_text(value)
    return " ".join(value.split())


def _excerpt(body: str, tokens: List[str]) -> Optional[str]:
    if not body:
        return None
    start = 0
    if tokens:
        norm = normalize(body)   # same length as body for Latin text (accents dropped 1:1)
        hits = [norm.find(t) for t in tokens if norm.find(t) >= 0]
        if hits and len(norm) == len(body):
            start = max(0, min(hits) - 60)
    snippet = body[start:start + EXCERPT_CHARS].strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if start + EXCERPT_CHARS < len(body) else ""
    return f"{prefix}{snippet}{suffix}"


def as_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


# ── Builders: Firestore doc → (item, searchable body) ─────────────────────────
class Entry:
    __slots__ = ("item", "body", "description")

    def __init__(self, item: LibraryItem, body: str = "", description: str = ""):
        self.item = item
        self.body = body
        self.description = description


def _labels(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {"category": doc.get("category") or None, "tags": list(doc.get("tags") or [])}


def from_book(doc: Dict[str, Any]) -> Entry:
    description = doc.get("description") or ""
    item = LibraryItem(
        type=LibraryItemType.book, id=doc["id"], title=(doc.get("title") or "Sin título").strip(),
        subtitle=doc.get("contentType") or "libro", language=doc.get("language"),
        bookId=doc["id"], updatedAt=as_dt(doc.get("updatedAt")),
        extra={"status": doc.get("status"), "keywords": doc.get("keywords") or []},
        **_labels(doc),
    )
    return Entry(item, plain_text(description), " ".join(doc.get("keywords") or []))


def from_chapter(doc: Dict[str, Any], book: Dict[str, Any]) -> Entry:
    variant = doc.get("segmentLabel") or doc.get("language")
    item = LibraryItem(
        type=LibraryItemType.chapter, id=doc["id"], title=(doc.get("title") or "Capítulo").strip(),
        subtitle="capítulo", language=doc.get("language"), bookId=book["id"],
        updatedAt=as_dt(doc.get("updatedAt")), editable=False,
        extra={"variant": variant, "variantType": doc.get("variantType"),
               "bookTitle": (book.get("title") or "").strip()},
        category=book.get("category") or None, tags=list(book.get("tags") or []),
    )
    return Entry(item, plain_text(doc.get("content")))


def from_asset(doc: Dict[str, Any]) -> Entry:
    item = LibraryItem(
        type=LibraryItemType.asset, id=doc["id"], title=(doc.get("title") or doc.get("type") or "Asset").strip(),
        subtitle=doc.get("type"), language=doc.get("language"), bookId=doc.get("bookId"),
        updatedAt=as_dt(doc.get("updatedAt")), extra={"status": doc.get("status")},
        **_labels(doc),
    )
    return Entry(item, plain_text(doc.get("content")))


def from_template(doc: Dict[str, Any], user_id: str) -> Entry:
    own = doc.get("userId") == user_id
    item = LibraryItem(
        type=LibraryItemType.template, id=doc["id"], title=(doc.get("name") or "Plantilla").strip(),
        subtitle=doc.get("type"), updatedAt=as_dt(doc.get("updatedAt")), editable=own,
        extra={"isPublic": bool(doc.get("isPublic")), "variables": doc.get("variables") or []},
        **_labels(doc),
    )
    return Entry(item, plain_text(doc.get("content")), doc.get("description") or "")


def from_publication(doc: Dict[str, Any]) -> Entry:
    source = doc.get("source") or {}
    item = LibraryItem(
        type=LibraryItemType.publication, id=doc["id"], title=(doc.get("title") or "Publicación").strip(),
        subtitle=doc.get("channel"), bookId=source.get("bookId"),
        updatedAt=as_dt(doc.get("updatedAt")), extra={"status": doc.get("status")},
        **_labels(doc),
    )
    return Entry(item, plain_text(doc.get("content")), doc.get("subject") or "")


def from_brand_asset(doc: Dict[str, Any]) -> Entry:
    item = LibraryItem(
        type=LibraryItemType.brand_asset, id=doc["id"], title=doc.get("name") or doc.get("fileName") or "Archivo",
        subtitle=doc.get("kind"), updatedAt=as_dt(doc.get("updatedAt")),
        extra={k: doc.get(k) for k in ("fileName", "mimeType", "sizeBytes", "width", "height")},
        **_labels(doc),
    )
    return Entry(item, "", doc.get("description") or "")


# ── Search ────────────────────────────────────────────────────────────────────
def tokenize(query: Optional[str]) -> List[str]:
    return [t for t in normalize(query).split() if t]


def score(entry: Entry, tokens: List[str]) -> int:
    """0 = no match. Every token must appear somewhere; title hits weigh most."""
    if not tokens:
        return 1
    item = entry.item
    title = normalize(item.title)
    labels = normalize(" ".join([item.category or "", *item.tags, item.subtitle or ""]))
    rest = normalize(f"{entry.description} {entry.body}")
    total = 0
    for tok in tokens:
        if tok in title:
            total += 3
        elif tok in labels:
            total += 2
        elif tok in rest:
            total += 1
        else:
            return 0
    return total


def search(entries: Iterable[Entry], query: Optional[str]) -> List[Entry]:
    tokens = tokenize(query)
    ranked = []
    for entry in entries:
        s = score(entry, tokens)
        if s:
            entry.item.excerpt = _excerpt(entry.body or entry.description, tokens)
            ranked.append((s, entry.item.updatedAt or MIN_DATE, entry))
    ranked.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [r[2] for r in ranked]


def facets(entries: List[Entry]) -> LibraryFacets:
    types = Counter(e.item.type.value for e in entries)
    cats = Counter(e.item.category for e in entries if e.item.category)
    tags = Counter(t for e in entries for t in e.item.tags)

    def top(counter: Counter, n: int) -> List[FacetCount]:
        return [FacetCount(value=v, count=c) for v, c in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]

    return LibraryFacets(types=top(types, 10), categories=top(cats, 30), tags=top(tags, 40))


def apply_filters(entries: List[Entry], types: Optional[List[LibraryItemType]],
                  category: Optional[str], tag: Optional[str]) -> List[Entry]:
    out = entries
    if types:
        wanted = set(types)
        out = [e for e in out if e.item.type in wanted]
    if category:
        cat = normalize(category)
        out = [e for e in out if normalize(e.item.category) == cat]
    if tag:
        t = normalize(tag.lstrip("#"))
        out = [e for e in out if t in {normalize(x) for x in e.item.tags}]
    return out
