"""RAG: the chat answers from reference material the AI did not write itself.

Retrieval-augmented generation: the fragments most relevant to the question are retrieved and handed to the
model as CONTEXT.user_library, so the advice is grounded instead of generic. Retrieval never gates the answer:
with no relevant fragment the assistant simply answers from general marketing expertise (it must never reply
"no tengo información").

What is indexed (and what is not) is the important decision:
  * Indexed  — material with a human or curated origin, in two separate corpora:
               - the owner's templates and the descriptions of their brand files (`load_corpus`, per account);
               - the curated marketing knowledge base built from official sources (`load_kb_corpus`, shared,
                 read-only, see services/knowledge.py). Business sources uploaded by the user would be a third.
  * NOT indexed — anything the app generated with the model: books, chapters, assets, publications. Feeding the
               model its own output back as "facts" adds no information and amplifies generic wording. Those
               stay searchable in the library (RF-04); they are just never used as grounding.

Design:
  * Corpus  — the RF-04 library builders (library_service.from_*) over the owner's documents only (the same
              owner-filtered, capped reads the library search uses), split into overlapping windows.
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
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services import embeddings, knowledge
from app.services import library_service as lib
from app.services.firestore_service import brand_assets_repo, templates_repo

logger = logging.getLogger(__name__)

CHUNK_CHARS = 600                  # a window is sized in characters so that nothing is ever cut off mid-excerpt
CHUNK_OVERLAP_CHARS = 120          # tail of a window repeated at the head of the next one
TOP_K = 4
MAX_PER_SOURCE = 2                 # one long chapter must not fill the whole context
MAX_CONTEXT_CHARS = 3600
KB_TOP_K = 3                       # the knowledge base gets its own slice of the prompt, next to the user's library
KB_MAX_CONTEXT_CHARS = 2400
SEM_CANDIDATES = 20                # semantic candidates that enter the fusion
RRF_K = 60                         # reciprocal-rank-fusion constant (standard value)
MIN_SCORE = 0.8                 # BM25 floor: below it the chunk only shares filler words
CACHE_TTL_SECONDS = 60
CACHE_MAX_USERS = 64
K1, B = 1.5, 0.75
STEM_LEN = 7                       # crude prefix stemming: calificar / calificación / calificando → "calific" (7 keeps general ≠ generated)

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
    url: str = ""                  # only knowledge-base chunks: canonical page of the source
    license: str = ""              # only knowledge-base chunks: license the material is used under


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
    kind = {"template": "plantilla", "brand_asset": "archivo de marca"}.get(item.type.value, item.type.value)
    return f"{kind} «{item.title}»"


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


async def load_corpus(user_id: str) -> List[Chunk]:
    now = time.monotonic()
    hit = _CORPUS_CACHE.get(user_id)
    if hit and now - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]
    templates, brand = await asyncio.gather(_mine(templates_repo, user_id), _mine(brand_assets_repo, user_id))
    entries: List[lib.Entry] = (
        [lib.from_template(t, user_id) for t in templates]
        + [lib.from_brand_asset(b) for b in brand]
    )
    corpus = [c for e in entries for c in chunks_of(e)]
    if len(_CORPUS_CACHE) >= CACHE_MAX_USERS:
        _CORPUS_CACHE.clear()
    _CORPUS_CACHE[user_id] = (now, corpus)
    return corpus


# ── Knowledge base (shared, static) ──────────────────────────────────────────
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(\S.*)$")


def kb_chunks_of(doc: knowledge.Doc) -> List[Chunk]:
    """Chunks of one knowledge document. Windows never cross a heading, and every chunk is prefixed with its
    section («Section › Subsection»), so a fragment keeps its subject and the heading words are searchable."""
    sections: List[Tuple[str, List[str]]] = []
    path: Dict[int, str] = {}
    for line in doc.text.replace("**", "").splitlines():
        h = _HEADING_RE.match(line)
        if h:
            level = len(h.group(1))
            path = {lv: t for lv, t in path.items() if lv < level}
            path[level] = h.group(2).rstrip()
            sections.append((" › ".join(path[lv] for lv in sorted(path) if lv >= 2), []))
        elif line.strip():
            if not sections:
                sections.append(("", []))
            sections[-1][1].extend(line.split())
    label = f"{doc.source} — {doc.title}"
    out: List[Chunk] = []
    for heading, words in sections:
        for w in _windows(words):
            text = f"[{heading}] {w}" if heading else w
            out.append(Chunk(label, text, tuple(terms_of(f"{doc.title} {heading} {w}")), doc.url, doc.license))
    return out


@lru_cache(maxsize=1)
def load_kb_corpus() -> Tuple[Chunk, ...]:
    """All chunks of the knowledge base. Static content, so it is built once per process."""
    return tuple(c for d in knowledge.load_documents() for c in kb_chunks_of(d))


# The knowledge base is mostly written in English while questions arrive in Spanish. Until the retrieval moves to
# multilingual embeddings, the Spanish marketing vocabulary below is expanded with its English equivalents.
_BRIDGE_SRC: Dict[str, str] = {
    "publicidad": "advertising advertisement", "anuncio": "advertising advertisement ad", "precio": "price pricing",
    "mercado": "market", "objetivo": "target", "segmentacion": "segmentation segment", "segmentar": "segmentation segment",
    "segmento": "segmentation segment", "posicionamiento": "positioning", "posicionar": "positioning",
    "marca": "brand branding", "cliente": "customer", "consumidor": "consumer customer", "investigacion": "research",
    "encuesta": "survey", "competencia": "competitor competition", "competidor": "competitor competition",
    "estrategia": "strategy strategic", "comunicacion": "communication communications", "promocion": "promotion promotional",
    "venta": "sales selling", "redes": "social media network", "correo": "email direct", "contenido": "content",
    "influencer": "influencer", "influenciador": "influencer", "etica": "ethics ethical", "etico": "ethics ethical",
    "sostenible": "sustainable sustainability", "sostenibilidad": "sustainable sustainability", "diversidad": "diverse diversity",
    "inclusion": "inclusive diversity", "metrica": "metrics measure", "lealtad": "loyalty", "fidelizacion": "loyalty retention",
    "valor": "value", "producto": "product", "servicio": "service", "movil": "mobile", "relaciones": "public relations",
    "descuento": "discount sales promotion", "comportamiento": "behavior", "compra": "purchase buying",
    "necesidad": "needs wants", "presupuesto": "budget", "campana": "campaign", "audiencia": "audience",
    "engano": "deceptive misleading", "mensaje": "message", "canal": "channel", "distribucion": "distribution",
    "ciclo": "life cycle", "tendencia": "trend trends", "muestra": "sample sampling", "demografico": "demographic",
    # SEO and content quality (Google Search Central)
    "seo": "seo search engine optimization", "buscador": "search engine google", "google": "google search",
    "busqueda": "search", "titulo": "title", "descripcion": "description snippet meta", "enlace": "link links",
    "imagen": "image images alt", "clave": "keywords keyword", "indexar": "index indexing crawl", "rastreo": "crawl crawler",
    "duplicado": "duplicate canonical", "autor": "author byline", "calidad": "quality helpful", "util": "helpful useful",
    "inteligencia": "artificial intelligence generative ai", "generado": "generated generative ai", "alucinacion": "hallucinations",
    # email, consent and advertising law (FTC, GDPR)
    "consentimiento": "consent", "privacidad": "privacy personal data", "baja": "opt out unsubscribe",
    "suscriptor": "subscriber subscribers subscription", "suscripcion": "subscription subscribers", "spam": "spam commercial email",
    "boletin": "newsletter email", "newsletter": "newsletter email", "patrocinado": "sponsored ad disclosure",
    "patrocinio": "sponsored disclosure", "divulgacion": "disclosure disclose", "recomendacion": "endorsement endorse",
    "ley": "law legal", "legal": "legal law", "cumplimiento": "compliance", "opt": "opt out",
    "rgpd": "gdpr general data protection regulation", "gdpr": "gdpr general data protection regulation",
    "europa": "european union eu gdpr", "europeo": "european union eu gdpr", "retirar": "withdraw withdrawal consent",
    "revocar": "withdraw withdrawal consent", "derecho": "right", "personales": "personal data privacy",
    # platform specs and email deliverability (Gmail, LinkedIn, X)
    "autenticacion": "authentication spf dkim dmarc", "autenticar": "authentication spf dkim dmarc",
    "entregabilidad": "deliverability delivered spam", "carrusel": "carousel", "tamano": "size dimensions pixels",
    "caracter": "characters character limit", "dimension": "dimensions pixels", "formato": "format aspect ratio",
    "limite": "limit maximum", "linkedin": "linkedin ads", "dominio": "domain",
    # video and image platforms (YouTube, TikTok, Pinterest, Instagram)
    "miniatura": "thumbnail thumbnails", "youtube": "youtube video", "tiktok": "tiktok video ads", "pinterest": "pinterest pin",
    "reel": "reels video vertical", "reels": "reels video vertical", "instagram": "instagram feed reels", "duracion": "duration length video",
    "resolucion": "resolution pixels", "hashtag": "hashtags", "pin": "pin pins",
    # accessibility, web writing, analytics, responsible advertising (WCAG, NN/g, GA4, ICC)
    "accesibilidad": "accessibility accessible wcag", "accesible": "accessibility accessible wcag",
    "contraste": "contrast ratio", "alternativo": "alternative text alt", "discapacidad": "disability accessible",
    "wcag": "wcag accessibility", "pantalla": "screen reader", "escaneable": "scannable scan", "redaccion": "writing web writing",
    "redactar": "writing web writing", "conciso": "concise", "lectura": "reading users read",
    "analitica": "analytics google analytics", "analytics": "analytics google analytics", "rebote": "bounce rate engagement",
    "interaccion": "engagement engaged", "sesion": "session sessions engaged", "conversion": "key event conversion",
    "tasa": "rate", "ga4": "ga4 google analytics", "icc": "icc code advertising marketing communications",
    "responsable": "responsible", "honesto": "honest truthful", "veraz": "truthful honest", "autorregulacion": "self-regulation code",
    "nino": "children teens", "adolescente": "teens children", "decente": "decent", "denigrar": "denigrate competitors",
    "camara": "chamber international chamber of commerce icc", "comercio": "commerce chamber of commerce", "internacional": "international",
    "principio": "principles code", "principios": "principles code",
    "testimonio": "testimonials endorsements", "ambiental": "environmental claims", "afirmacion": "claims substantiate",
}
_BRIDGE: Dict[str, str] = {_stem(lib.normalize(es)): en for es, en in _BRIDGE_SRC.items()}


def kb_query(query: str) -> str:
    """The question plus English equivalents of its Spanish marketing terms (see _BRIDGE)."""
    extra = [_BRIDGE[s] for s in dict.fromkeys(_stem(t) for t in _TOKEN_RE.findall(lib.normalize(query))) if s in _BRIDGE]
    return f"{query} {' '.join(extra)}" if extra else query


# ── Ranking ──────────────────────────────────────────────────────────────────
def _bm25_rank(corpus: Sequence[Chunk], query: str) -> List[Tuple[float, int]]:
    """(score, corpus index) of every chunk that is really about `query` (BM25), best first."""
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
    ranked: List[Tuple[float, int]] = []
    for i, c in enumerate(corpus):
        tf = Counter(c.terms)
        matched = [t for t in in_corpus if tf[t]]
        if len(matched) < need:
            continue
        s = sum(idf[t] * tf[t] * (K1 + 1) / (tf[t] + K1 * (1 - B + B * len(c.terms) / avg_len)) for t in matched)
        if s >= MIN_SCORE:
            ranked.append((s, i))
    ranked.sort(key=lambda r: r[0], reverse=True)
    return ranked


def _pick(corpus: Sequence[Chunk], order: Sequence[int], top_k: int) -> List[Chunk]:
    """The first `top_k` chunks of `order`, at most MAX_PER_SOURCE from each source."""
    picked: List[Chunk] = []
    per_source: Counter = Counter()
    for i in order:
        c = corpus[i]
        if per_source[c.source] >= MAX_PER_SOURCE:
            continue
        per_source[c.source] += 1
        picked.append(c)
        if len(picked) == top_k:
            break
    return picked


def retrieve(corpus: Sequence[Chunk], query: str, top_k: int = TOP_K) -> List[Chunk]:
    """Most relevant chunks for `query` (BM25). Empty when nothing is really about the question."""
    return _pick(corpus, [i for _, i in _bm25_rank(corpus, query)], top_k)


def retrieve_hybrid(corpus: Sequence[Chunk], query: str, sem_scores: Sequence[Optional[float]],
                    top_k: int = KB_TOP_K, min_similarity: float = 0.58) -> List[Chunk]:
    """Lexical (BM25) and semantic (embedding cosine) rankings merged by reciprocal rank fusion.

    `sem_scores[i]` is the cosine of the question with chunk i (None when the chunk has no vector yet). A chunk
    enters through either door: the words (exact terms, names, numbers) or the meaning (any language), and one
    that both agree on rises. Semantic candidates must reach `min_similarity`, so an off-topic question still
    retrieves nothing."""
    lexical = [i for _, i in _bm25_rank(corpus, query)]
    scored = [(v, i) for i, v in enumerate(sem_scores) if v is not None and v >= min_similarity]
    semantic = [i for _, i in sorted(scored, reverse=True)[:SEM_CANDIDATES]]
    fused: Dict[int, float] = {}
    for ranking in (lexical, semantic):
        for rank, i in enumerate(ranking):
            fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank)
    return _pick(corpus, sorted(fused, key=lambda i: fused[i], reverse=True), top_k)


def _as_context(chunks: Sequence[Chunk], budget: int = MAX_CONTEXT_CHARS) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    used = 0
    for c in chunks:
        if used + len(c.text) > budget:
            break
        used += len(c.text)
        item = {"source": c.source, "excerpt": c.text}
        if c.url:
            item["url"] = c.url
            item["license"] = c.license
        out.append(item)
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


@lru_cache(maxsize=1)
def _kb_keys() -> Tuple[str, ...]:
    return tuple(embeddings.chunk_key(c.text) for c in load_kb_corpus())


@lru_cache(maxsize=1)
def _semantic_index() -> Optional[embeddings.Index]:
    """The committed embedding index, or None (then retrieval is lexical only)."""
    return embeddings.load_index()


def _kb_search(query: str, query_vec: Optional[Sequence[float]] = None) -> List[Dict[str, str]]:
    corpus = load_kb_corpus()
    index = _semantic_index() if query_vec is not None else None
    if index is not None and query_vec is not None:
        try:
            scores = index.scores(_kb_keys(), query_vec)
            chunks = retrieve_hybrid(corpus, kb_query(query), scores, KB_TOP_K,
                                     embeddings.get_settings().embedding_min_similarity)
            return _as_context(chunks, KB_MAX_CONTEXT_CHARS)
        except Exception:  # noqa: BLE001 - e.g. a vector of the wrong size: the lexical result is still good
            logger.warning("rag: semantic ranking failed, using lexical retrieval only.", exc_info=True)
    return _as_context(retrieve(corpus, kb_query(query), KB_TOP_K), KB_MAX_CONTEXT_CHARS)


async def retrieve_knowledge(message: str, history: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    """Excerpts of the curated knowledge base for this question, as [{"source", "excerpt", "url", "license"}].
    Never raises: the assistant keeps answering from general expertise when nothing matches or the base fails."""
    try:
        previous = next((m["content"] for m in reversed(history or []) if m.get("role") == "user"), "")
        question = f"{previous} {message}"
        query_vec = await embeddings.embed_query(question)       # None -> lexical retrieval only
        return await asyncio.to_thread(_kb_search, question, query_vec)
    except Exception:  # noqa: BLE001
        logger.warning("rag: knowledge base retrieval failed, answering without it.", exc_info=True)
        return []
