"""RAG over the user's own content (books, chapters, assets, templates, publications, brand files).

The chat assistant answers from its marketing expertise AND from what the user already has in the app: the
fragments most relevant to the question are retrieved and handed to the model as CONTEXT.user_library, so the
advice is about THEIR products and copy instead of generic. Retrieval never gates the answer: with no relevant
fragment the assistant simply answers from general expertise (it must never reply "no tengo información").

Design:
  * Corpus  — the RF-04 library builders (library_service.from_*) over the owner's documents only (the same
              owner-filtered, capped reads the library search uses), split into overlapping word windows.
  * Ranking — BM25 over accent-folded, lightly stemmed terms. Lexical on purpose: the corpus is tens to a few
              hundred documents per user, so there is no vector store to run, no embedding quota to spend and
              no extra network hop. `retrieve()` is the only function that would change to add embeddings.
  * Cost    — the corpus is cached per user for CACHE_TTL_SECONDS; a follow-up question costs no Firestore reads.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services import library_service as lib
from app.services.firestore_service import (
    assets_repo,
    books_repo,
    brand_assets_repo,
    publications_repo,
    templates_repo,
)

logger = logging.getLogger(__name__)

CHUNK_CHARS = 600                  # a window is sized in characters so that nothing is ever cut off mid-excerpt
CHUNK_OVERLAP_CHARS = 120          # tail of a window repeated at the head of the next one
TOP_K = 4
MAX_PER_SOURCE = 2                 # one long chapter must not fill the whole context
MAX_CONTEXT_CHARS = 3600
MIN_SCORE = 0.8                    # BM25 floor: below it the chunk only shares filler words
CACHE_TTL_SECONDS = 60
CACHE_MAX_USERS = 64
K1, B = 1.5, 0.75
STEM_LEN = 6                       # crude prefix stemming: calificar / calificación / calificando → "califi"

_STOPWORDS = frozenset("""
de la el los las un una unos unas y o u e que en por para con sin sobre entre al del lo le les me te se mi mis tu
tus su sus es son ser esta este estos estas eso esa ese como cual cuales cuando donde quien hay muy mas menos ya no
si pero hacer haz hazme dame dime quiero quisiera puedes puede podrias ayuda ayudame favor necesito tengo tiene
the a an and or of to in on for with about how what can you give make is are be my your it this that
""".split())
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CORPUS_CACHE: Dict[str, Tuple[float, List["Chunk"]]] = {}


@dataclass(frozen=True)
class Chunk:
    source: str                    # human label, e.g. «Guía de ventas» (capítulo de «Libro»)
    text: str                      # what the model will read
    terms: Tuple[str, ...]         # stemmed terms of title + description + text (for BM25)


# ── Text ─────────────────────────────────────────────────────────────────────
def _stem(token: str) -> str:
    if len(token) > 3 and token.endswith("s"):
        token = token[:-1]
    return token[:STEM_LEN]


def terms_of(text: Optional[str]) -> List[str]:
    out = []
    for tok in _TOKEN_RE.findall(lib.normalize(text)):
        if tok in _STOPWORDS or (len(tok) < 3 and not tok.isdigit()):
            continue
        out.append(_stem(tok))
    return out


def _windows(words: List[str]) -> List[str]:
    """Overlapping windows of at most CHUNK_CHARS characters, always cut between words."""
    out: List[str] = []
    cur: List[str] = []
    size = 0
    for w in words:
        w = w[:CHUNK_CHARS]
        if cur and size + 1 + len(w) > CHUNK_CHARS:
            out.append(" ".join(cur))
            tail: List[str] = []
            kept = 0
            for t in reversed(cur):                       # carry the last ~CHUNK_OVERLAP_CHARS into the next window
                if kept + len(t) + 1 > CHUNK_OVERLAP_CHARS:
                    break
                tail.insert(0, t)
                kept += len(t) + 1
            cur, size = tail, sum(len(t) + 1 for t in tail) - (1 if tail else 0)
        cur.append(w)
        size += len(w) + (1 if len(cur) > 1 else 0)
    if cur:
        out.append(" ".join(cur))
    return out


def _label(entry: lib.Entry) -> str:
    item = entry.item
    kind = {"chapter": "capítulo", "asset": "contenido", "book": "libro", "template": "plantilla",
            "publication": "publicación", "brand_asset": "archivo de marca"}.get(item.type.value, item.type.value)
    book = (item.extra or {}).get("bookTitle")
    suffix = f" de «{book}»" if book else ""
    return f"{kind} «{item.title}»{suffix}"


def chunks_of(entry: lib.Entry) -> List[Chunk]:
    """One chunk per word window; the title and description are part of every chunk's searchable terms."""
    head = f"{entry.item.title} {entry.description}".strip()
    words = (entry.body or "").split()
    windows = _windows(words) or ([entry.description] if entry.description else [])
    label = _label(entry)
    return [Chunk(label, w, tuple(terms_of(f"{head} {w}"))) for w in windows if w.strip()]


# ── Corpus ───────────────────────────────────────────────────────────────────
async def _mine(repo: Any, user_id: str) -> List[Dict[str, Any]]:
    # Owner filter ONLY: the corpus of one user never contains another user's documents.
    return await repo.list(filters=[("userId", "==", user_id)], limit=lib.SCAN_CAP)


async def _chapter_entries(books: List[Dict[str, Any]]) -> List[lib.Entry]:
    async def one(book: Dict[str, Any]) -> List[lib.Entry]:
        try:
            return [lib.from_chapter(c, book) for c in await books_repo.get_chapters(book["id"])
                    if not c.get("sourceChapterId")]            # originals only, never translations/variants
        except Exception as exc:  # noqa: BLE001 — one broken book must not break the retrieval
            logger.warning("rag: could not read chapters of %s: %s", book.get("id"), exc)
            return []
    groups = await asyncio.gather(*(one(b) for b in books[:lib.CHAPTER_BOOKS_CAP]))
    return [e for g in groups for e in g]


async def load_corpus(user_id: str) -> List[Chunk]:
    now = time.monotonic()
    hit = _CORPUS_CACHE.get(user_id)
    if hit and now - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]
    books, assets, templates, publications, brand = await asyncio.gather(
        _mine(books_repo, user_id), _mine(assets_repo, user_id), _mine(templates_repo, user_id),
        _mine(publications_repo, user_id), _mine(brand_assets_repo, user_id))
    entries: List[lib.Entry] = (
        [lib.from_book(b) for b in books]
        + [lib.from_asset(a) for a in assets]
        + [lib.from_template(t, user_id) for t in templates]
        + [lib.from_publication(p) for p in publications]
        + [lib.from_brand_asset(b) for b in brand]
        + await _chapter_entries(books)
    )
    corpus = [c for e in entries for c in chunks_of(e)]
    if len(_CORPUS_CACHE) >= CACHE_MAX_USERS:
        _CORPUS_CACHE.clear()
    _CORPUS_CACHE[user_id] = (now, corpus)
    return corpus


# ── Ranking ──────────────────────────────────────────────────────────────────
def retrieve(corpus: Sequence[Chunk], query: str, top_k: int = TOP_K) -> List[Chunk]:
    """Most relevant chunks for `query` (BM25). Empty when nothing is really about the question."""
    q_terms = list(dict.fromkeys(terms_of(query)))
    if not corpus or not q_terms:
        return []
    n = len(corpus)
    df = Counter(t for c in corpus for t in set(c.terms))
    in_corpus = [t for t in q_terms if t in df]
    if not in_corpus:
        return []
    avg_len = sum(len(c.terms) for c in corpus) / n or 1.0
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in in_corpus}
    need = 2 if len(q_terms) >= 3 else 1           # one shared word is not enough for a question with several
    ranked: List[Tuple[float, Chunk]] = []
    for c in corpus:
        tf = Counter(c.terms)
        matched = [t for t in in_corpus if tf[t]]
        if len(matched) < need:
            continue
        s = sum(idf[t] * tf[t] * (K1 + 1) / (tf[t] + K1 * (1 - B + B * len(c.terms) / avg_len)) for t in matched)
        if s >= MIN_SCORE:
            ranked.append((s, c))
    ranked.sort(key=lambda r: r[0], reverse=True)
    picked: List[Chunk] = []
    per_source: Counter = Counter()
    for _, c in ranked:
        if per_source[c.source] >= MAX_PER_SOURCE:
            continue
        per_source[c.source] += 1
        picked.append(c)
        if len(picked) == top_k:
            break
    return picked


def _as_context(chunks: Sequence[Chunk]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    used = 0
    for c in chunks:
        if used + len(c.text) > MAX_CONTEXT_CHARS:
            break
        used += len(c.text)
        out.append({"source": c.source, "excerpt": c.text})
    return out


async def retrieve_for_chat(user_id: str, message: str, history: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    """Excerpts of the user's library for this question, as [{"source", "excerpt"}]. Never raises: the
    assistant must keep answering when the library cannot be read."""
    try:
        previous = next((m["content"] for m in reversed(history or []) if m.get("role") == "user"), "")
        # The previous user turn keeps follow-ups ("y para el segundo?") anchored to their subject.
        corpus = await load_corpus(user_id)
        return _as_context(retrieve(corpus, f"{previous} {message}"))
    except Exception:  # noqa: BLE001
        logger.warning("rag: retrieval failed, answering without library context.", exc_info=True)
        return []
