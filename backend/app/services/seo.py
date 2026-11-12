"""SEO evaluation of a piece of content (RF-MKT-06).

"Evaluar el contenido según criterios SEO (densidad de palabras clave,
extensión, meta descripción) y sugerir mejoras."

Deterministic: the same content always gets the same score, so a writer can
fix the checklist and see the score go up (the legacy endpoint asked an LLM for
a score, which changed on every call). The AI only suggests metadata and
rewrites (see seo_ai); the evaluation itself never calls a model.

Checks (weight in the score):
  keyword density · keyword in title / intro / subheadings · length for the
  content type · meta description (length + keyword) · SEO title length ·
  heading structure · readability (Fernández-Huerta in Spanish, Flesch in
  English) · long sentences · long paragraphs · links · image alt texts · slug

The key phrase matches when all its content words appear in a sentence (or
title / heading / meta), in any order and ignoring accents, case, plurals and
stopwords: "lead scoring con IA" matches "el scoring de leads con IA".

Each check is pass / warn / fail (or n/a when it does not apply); the score is
the weighted share of points (pass = 1, warn = 0.5, fail = 0) over the checks
that apply, 0–100.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

PASS, WARN, FAIL, NA = "pass", "warn", "fail", "na"
_POINTS = {PASS: 1.0, WARN: 0.5, FAIL: 0.0}

# Minimum words: (good, acceptable) per content type.
LENGTH_TARGETS: Dict[str, Tuple[int, int]] = {
    "article":     (900, 600),
    "blog":        (900, 600),
    "chapter":     (700, 400),
    "whitepaper":  (1500, 1000),
    "newsletter":  (200, 120),
    "one_pager":   (250, 150),
    "email":       (150, 80),
}
DEFAULT_LENGTH = (300, 150)

DENSITY_GOOD = (0.5, 2.5)          # keyword occurrences per 100 words
DENSITY_OK   = (0.3, 3.5)          # outside: too few / keyword stuffing
META_GOOD    = (120, 155)          # meta description characters
META_OK      = (70, 170)
TITLE_GOOD   = (30, 60)            # SEO title characters (Google cuts at ~60)
TITLE_OK     = (15, 70)
# Readability 0–100. B2B content is denser than general web copy: corporate
# Spanish usually scores 40–55, so "algo difícil" (50+) passes and below 35 fails.
READABILITY_GOOD, READABILITY_OK = 50, 35
LONG_SENTENCE = {"es": 25, "en": 20}   # words
LONG_PARAGRAPH = 150                   # words
WORDS_PER_MINUTE = 200

_WORD_RE = re.compile(r"\w+", re.UNICODE)
_SENTENCE_END_RE = re.compile(r"[.!?…]+(?=\s|$)")
_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


# ── Text extraction ───────────────────────────────────────────────────────────
@dataclass
class _Doc:
    blocks:   List[str] = field(default_factory=list)          # paragraphs / list items
    headings: List[Tuple[int, str]] = field(default_factory=list)
    links:    List[str] = field(default_factory=list)
    images:   List[Optional[str]] = field(default_factory=list)  # alt text per image


class _Extractor(HTMLParser):
    _BLOCKS = {"p", "li", "blockquote", "td", "div"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = _Doc()
        self._buf: List[str] = []
        self._heading: Optional[int] = None
        self._skip = 0

    def _flush(self) -> None:
        text = " ".join("".join(self._buf).split())
        self._buf = []
        if not text:
            return
        if self._heading:
            self.doc.headings.append((self._heading, text))
        else:
            self.doc.blocks.append(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush()
            self._heading = int(tag[1])
        elif tag in self._BLOCKS or tag == "br":
            self._flush()
        elif tag == "a" and attrs.get("href"):
            self.doc.links.append(attrs["href"])
        elif tag == "img":
            self.doc.images.append((attrs.get("alt") or "").strip() or None)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") or tag in self._BLOCKS:
            self._flush()
            self._heading = None

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


def _from_plain(text: str) -> _Doc:
    """Plain text / Markdown: blank lines separate blocks, '#' lines are headings."""
    doc = _Doc()
    for raw in re.split(r"\n\s*\n", text):
        for line in raw.splitlines() if raw.lstrip().startswith("#") else [raw]:
            line = " ".join(line.split())
            if not line:
                continue
            level = len(line) - len(line.lstrip("#"))
            if 0 < level <= 6 and line[level:level + 1] == " ":
                doc.headings.append((level, line[level:].strip()))
            else:
                doc.blocks.append(line)
    return doc


def extract(content: str) -> _Doc:
    content = content or ""
    if "<" in content and ">" in content:
        parser = _Extractor()
        parser.feed(content)
        parser.close()
        return parser.doc
    return _from_plain(content)


# ── Language helpers ──────────────────────────────────────────────────────────
def normalize(text: str) -> str:
    """Lowercase without accents, for keyword matching."""
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def words(text: str) -> List[str]:
    return _WORD_RE.findall(text or "")


def sentences(block: str) -> List[str]:
    parts = _SENTENCE_END_RE.split(block)
    return [p for p in parts if words(p)]


_STRONG = set("aeoáéó")
_ACCENTED_WEAK = set("íú")
_VOWELS_ES = set("aeiouáéíóúü")
_SILENT_U_RE = re.compile(r"(?<=[qg])u(?=[eiéí])")


def syllables_es(word: str) -> int:
    """Approximate Spanish syllables: vowel nuclei, splitting hiatus."""
    count, prev = 0, None
    for ch in _SILENT_U_RE.sub("", word.lower()):       # "que", "guía": the u is not a vowel
        if ch not in _VOWELS_ES:
            prev = None
            continue
        if prev is None:
            count += 1
        elif (prev in _STRONG and ch in _STRONG) or prev in _ACCENTED_WEAK or ch in _ACCENTED_WEAK:
            count += 1                                # hiatus: a new syllable
        prev = ch
    return max(1, count)


def syllables_en(word: str) -> int:
    w = word.lower()
    groups = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and groups > 1:
        groups -= 1
    return max(1, groups)


def readability(blocks: List[str], language: str) -> Optional[float]:
    """Fernández-Huerta (es) or Flesch reading ease (en); 0–100, higher = easier."""
    sents = [s for b in blocks for s in sentences(b)]
    toks = [w for b in blocks for w in words(b) if not w.isdigit()]
    if len(toks) < 30 or not sents:
        return None
    count_syl = syllables_es if language == "es" else syllables_en
    syl = sum(count_syl(w) for w in toks)
    if language == "es":
        # Fernández-Huerta with Law's correction: P = syllables per 100 words, F = words per sentence
        value = 206.84 - 0.60 * (100 * syl / len(toks)) - 1.02 * (len(toks) / len(sents))
    else:
        value = 206.835 - 1.015 * (len(toks) / len(sents)) - 84.6 * (syl / len(toks))
    return round(max(0.0, min(100.0, value)), 1)


_STOPWORDS = frozenset(normalize(w) for w in (
    "a al ante con contra de del desde el en entre hacia hasta la las lo los para por segun sin sobre "
    "su sus tras un una unos unas y o e u que como mas "
    "the a an and or of to in on for with by from at as is are your our"
).split())


def _stem(token: str) -> str:
    """Light plural folding: prospectos ≈ prospecto, leads ≈ lead."""
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


def keyword_terms(keyword: str) -> List[str]:
    """Content words of a key phrase (accents, case, plurals and stopwords ignored).
    'Lead scoring con IA' → ['lead', 'scoring', 'ia']."""
    toks = words(normalize(keyword))
    content = [t for t in toks if t not in _STOPWORDS]
    return [_stem(t) for t in (content or toks)]


def contains_keyword(text: str, terms: List[str]) -> bool:
    """All the key phrase's content words appear in the text, in any order —
    how SEO tools match a key phrase, so it can be written naturally."""
    if not terms:
        return False
    present = {_stem(t) for t in words(normalize(text))}
    return all(t in present for t in terms)


def count_phrase(tokens: List[str], phrase: List[str]) -> int:
    n = len(phrase)
    if not n:
        return 0
    return sum(1 for i in range(len(tokens) - n + 1) if tokens[i:i + n] == phrase)


def slugify(text: str, max_len: int = 75) -> str:
    slug = "-".join(words(normalize(text).replace("_", " ")))
    return slug[:max_len].rstrip("-")


# ── Checks ────────────────────────────────────────────────────────────────────
@dataclass
class Check:
    id:         str
    label:      str
    weight:     int
    status:     str
    message:    str
    suggestion: Optional[str] = None
    value:      Optional[float] = None

    def as_dict(self) -> Dict:
        return {k: v for k, v in self.__dict__.items()}


def _band(value: float, good: Tuple[float, float], ok: Tuple[float, float]) -> str:
    if good[0] <= value <= good[1]:
        return PASS
    return WARN if ok[0] <= value <= ok[1] else FAIL


@dataclass
class _Ctx:
    doc:        _Doc
    language:   str
    ctype:      str
    title:      str
    keyword:    List[str]
    keyword_raw: str
    meta:       str
    slug:       str
    tokens:     List[str]           # normalized words of the body


def _has_kw(ctx: _Ctx, text: str) -> bool:
    return contains_keyword(text, ctx.keyword)


def keyword_count(blocks: List[str], headings: List[str], terms: List[str]) -> int:
    """Sentences (and headings) that contain the key phrase."""
    units = [sent for b in blocks for sent in sentences(b)] + headings
    return sum(1 for u in units if contains_keyword(u, terms))


def _no_keyword(id_: str, label: str, weight: int) -> Check:
    return Check(id_, label, weight, FAIL, "No hay palabra clave principal.",
                 "Define la palabra clave por la que quieres que te encuentren.")


def check_density(ctx: _Ctx) -> Check:
    label, weight = "Densidad de la palabra clave", 12
    if not ctx.keyword:
        return _no_keyword("keyword_density", label, weight)
    n = keyword_count(ctx.doc.blocks, [t for _, t in ctx.doc.headings], ctx.keyword)
    density = round(100 * n / len(ctx.tokens), 2) if ctx.tokens else 0.0
    status = _band(density, DENSITY_GOOD, DENSITY_OK)
    msg = (f"{n} {'oración o título menciona' if n == 1 else 'oraciones o títulos mencionan'} "
           f"{_terms_text(ctx)} ({density:.2f} %).")
    tip = None
    if density < DENSITY_GOOD[0]:
        goal = max(1, math.ceil(DENSITY_GOOD[0] * len(ctx.tokens) / 100))
        tip = (f"Menciónala en al menos {goal} oraciones, en el orden que suene natural "
               f"(meta: {DENSITY_GOOD[0]}–{DENSITY_GOOD[1]} %).")
        if len(ctx.keyword) >= 3:
            tip += " Si cuesta, elige una palabra clave más corta (2 o 3 palabras)."
    elif density > DENSITY_GOOD[1]:
        tip = "Se repite demasiado (los buscadores lo penalizan): reemplaza algunas apariciones por sinónimos."
    return Check("keyword_density", label, weight, status, msg, tip, density)


def _terms_text(ctx: _Ctx) -> str:
    """'leads b2b en pymes' → «leads», «b2b» y «pymes» juntas (the words that must co-occur)."""
    shown = [w for w in words(ctx.keyword_raw) if normalize(w) not in _STOPWORDS] or words(ctx.keyword_raw)
    if len(shown) == 1:
        return f"«{shown[0]}»"
    return ", ".join(f"«{w}»" for w in shown[:-1]) + f" y «{shown[-1]}» juntas"


def check_kw_title(ctx: _Ctx) -> Check:
    label, weight = "Palabra clave en el título", 10
    if not ctx.keyword:
        return _no_keyword("keyword_in_title", label, weight)
    if _has_kw(ctx, ctx.title):
        return Check("keyword_in_title", label, weight, PASS, "El título contiene la palabra clave.")
    return Check("keyword_in_title", label, weight, FAIL, "El título no contiene la palabra clave.",
                 "Incluye la palabra clave en el título, idealmente al principio.")


def check_kw_intro(ctx: _Ctx) -> Check:
    label, weight = "Palabra clave en la introducción", 6
    if not ctx.keyword:
        return _no_keyword("keyword_in_intro", label, weight)
    intro = " ".join(words(" ".join(ctx.doc.blocks))[:100])
    if _has_kw(ctx, intro):
        return Check("keyword_in_intro", label, weight, PASS, "Aparece en las primeras 100 palabras.")
    return Check("keyword_in_intro", label, weight, FAIL, "No aparece en las primeras 100 palabras.",
                 "Menciona la palabra clave en el primer párrafo.")


def check_kw_headings(ctx: _Ctx) -> Check:
    label, weight = "Palabra clave en subtítulos", 6
    subs = [t for level, t in ctx.doc.headings if level in (2, 3)]
    if not subs:
        return Check("keyword_in_headings", label, weight, NA, "El contenido no tiene subtítulos (H2/H3).")
    if not ctx.keyword:
        return _no_keyword("keyword_in_headings", label, weight)
    hits = sum(1 for t in subs if _has_kw(ctx, t))
    if hits:
        return Check("keyword_in_headings", label, weight, PASS, f"Está en {hits} de {len(subs)} subtítulos.")
    return Check("keyword_in_headings", label, weight, WARN, "Ningún subtítulo la contiene.",
                 "Usa la palabra clave (o una variante) en al menos un H2.")


def check_length(ctx: _Ctx) -> Check:
    good, ok = LENGTH_TARGETS.get(ctx.ctype, DEFAULT_LENGTH)
    n = len(ctx.tokens)
    status = PASS if n >= good else WARN if n >= ok else FAIL
    tip = None if status == PASS else f"Para este tipo de contenido apunta a {good} palabras o más (faltan {good - n})."
    return Check("length", "Extensión", 12, status, f"{n} palabras.", tip, n)


def check_meta(ctx: _Ctx) -> Check:
    label, weight = "Meta descripción", 12
    if not ctx.meta:
        return Check("meta_description", label, weight, FAIL, "No tiene meta descripción.",
                     f"Escribe un resumen de {META_GOOD[0]}–{META_GOOD[1]} caracteres con la palabra clave y una invitación a leer.")
    n = len(ctx.meta)
    status = _band(n, META_GOOD, META_OK)
    issues = []
    if n < META_GOOD[0]:
        issues.append(f"alárgala a {META_GOOD[0]}–{META_GOOD[1]} caracteres")
    elif n > META_GOOD[1]:
        issues.append(f"acórtala a {META_GOOD[1]} caracteres o menos (Google corta el resto)")
    if ctx.keyword and not _has_kw(ctx, ctx.meta):
        issues.append("incluye la palabra clave")
        status = WARN if status == PASS else status
    tip = (issues[0][0].upper() + "; ".join(issues)[1:] + ".") if issues else None
    return Check("meta_description", label, weight, status, f"{n} caracteres.", tip, n)


def check_title_length(ctx: _Ctx) -> Check:
    label, weight = "Largo del título SEO", 6
    if not ctx.title:
        return Check("title_length", label, weight, FAIL, "No tiene título.", "Agrega un título.")
    n = len(ctx.title)
    status = _band(n, TITLE_GOOD, TITLE_OK)
    tip = None
    if n < TITLE_GOOD[0]:
        tip = f"Un título de {TITLE_GOOD[0]}–{TITLE_GOOD[1]} caracteres aprovecha mejor el resultado de búsqueda."
    elif n > TITLE_GOOD[1]:
        tip = f"Acórtalo a {TITLE_GOOD[1]} caracteres: Google corta el resto."
    return Check("title_length", label, weight, status, f"{n} caracteres.", tip, n)


def check_headings(ctx: _Ctx) -> Check:
    label, weight = "Estructura de encabezados", 8
    levels = [lvl for lvl, _ in ctx.doc.headings]
    h1 = levels.count(1)
    if h1 > 1:
        return Check("headings", label, weight, FAIL, f"Tiene {h1} títulos H1.",
                     "Deja un solo H1 (el título) y usa H2/H3 para las secciones.")
    if len(ctx.tokens) > 300 and not any(lvl in (2, 3) for lvl in levels):
        return Check("headings", label, weight, WARN, "Texto largo sin subtítulos.",
                     "Divide el contenido en secciones con H2: ayuda a leer y a posicionar.")
    jumps = any(b > a + 1 for a, b in zip([1] + levels, levels))
    if jumps:
        return Check("headings", label, weight, WARN, "Hay niveles salteados (ej. un H3 sin H2 antes).",
                     "Respeta el orden H1 → H2 → H3.")
    return Check("headings", label, weight, PASS, f"{len(levels)} encabezados con jerarquía correcta.")


def check_readability(ctx: _Ctx) -> Check:
    label = "Legibilidad (Fernández-Huerta)" if ctx.language == "es" else "Legibilidad (Flesch)"
    value = readability(ctx.doc.blocks, ctx.language)
    if value is None:
        return Check("readability", label, 10, NA, "Texto demasiado corto para medirla.")
    status = PASS if value >= READABILITY_GOOD else WARN if value >= READABILITY_OK else FAIL
    tip = None if status == PASS else "Usa oraciones más cortas y palabras más simples."
    word = ("fácil" if value >= 70 else "normal" if value >= 60 else "algo difícil" if value >= 50
            else "difícil" if value >= 30 else "muy difícil")
    return Check("readability", label, 10, status, f"{value:.0f}/100 ({word}).", tip, value)


def check_sentences(ctx: _Ctx) -> Check:
    limit = LONG_SENTENCE.get(ctx.language, 20)
    sents = [s for b in ctx.doc.blocks for s in sentences(b)]
    if len(sents) < 3:
        return Check("long_sentences", "Oraciones largas", 6, NA, "Muy pocas oraciones para medirlo.")
    long_ = sum(1 for s in sents if len(words(s)) > limit)
    pct = round(100 * long_ / len(sents), 1)
    status = PASS if pct <= 25 else WARN if pct <= 35 else FAIL
    tip = None if status == PASS else f"Divide las oraciones de más de {limit} palabras (meta: 25 % o menos)."
    return Check("long_sentences", "Oraciones largas", 6, status,
                 f"{pct:.0f} % de las oraciones tiene más de {limit} palabras.", tip, pct)


def check_paragraphs(ctx: _Ctx) -> Check:
    long_ = sum(1 for b in ctx.doc.blocks if len(words(b)) > LONG_PARAGRAPH)
    if not long_:
        return Check("long_paragraphs", "Párrafos largos", 4, PASS, f"Ningún párrafo supera {LONG_PARAGRAPH} palabras.")
    return Check("long_paragraphs", "Párrafos largos", 4, WARN,
                 f"{long_} párrafo(s) con más de {LONG_PARAGRAPH} palabras.", "Divídelos en párrafos más cortos.", long_)


def check_links(ctx: _Ctx) -> Check:
    if ctx.ctype in ("chapter", "newsletter", "email", "one_pager"):
        return Check("links", "Enlaces", 3, NA, "No se exige en este tipo de contenido.")
    n = len(ctx.doc.links)
    if n:
        return Check("links", "Enlaces", 3, PASS, f"{n} enlace(s).", value=n)
    return Check("links", "Enlaces", 3, WARN, "No tiene enlaces.",
                 "Enlaza a otro contenido propio o a una fuente confiable.", 0)


def check_images(ctx: _Ctx) -> Check:
    imgs = ctx.doc.images
    if not imgs:
        return Check("image_alt", "Texto alternativo de imágenes", 3, NA, "No hay imágenes.")
    missing = sum(1 for alt in imgs if not alt)
    if not missing:
        return Check("image_alt", "Texto alternativo de imágenes", 3, PASS, "Todas las imágenes tienen alt.")
    return Check("image_alt", "Texto alternativo de imágenes", 3, FAIL, f"{missing} de {len(imgs)} imágenes sin alt.",
                 "Describe cada imagen en su atributo alt (idealmente con la palabra clave).", missing)


def check_slug(ctx: _Ctx) -> Check:
    label = "URL amigable (slug)"
    if not ctx.slug:
        return Check("slug", label, 2, NA, "Sin slug definido.")
    if not _SLUG_RE.fullmatch(ctx.slug) or len(ctx.slug) > 75:
        return Check("slug", label, 2, FAIL, "Usa minúsculas, números y guiones, 75 caracteres máx.",
                     f"Prueba con «{slugify(ctx.slug)}».")
    if ctx.keyword and not contains_keyword(ctx.slug.replace("-", " "), ctx.keyword):
        return Check("slug", label, 2, WARN, "El slug no contiene la palabra clave.",
                     f"Prueba con «{slugify(ctx.keyword_raw)}».")
    return Check("slug", label, 2, PASS, "Slug correcto.")


CHECKS = (
    check_density, check_kw_title, check_meta, check_length, check_readability, check_headings,
    check_kw_intro, check_kw_headings, check_title_length, check_sentences, check_paragraphs,
    check_links, check_images, check_slug,
)


# ── Entry point ───────────────────────────────────────────────────────────────
def analysis_language(value: Optional[str]) -> str:
    """'es' / 'Español' / 'Spanish' → 'es'; anything else is measured as English."""
    v = normalize(value or "es").strip()
    return "es" if v.startswith(("es", "spanish", "castellano")) else "en"


def clip(text: str, limit: int) -> str:
    """Cut at a word boundary so a meta text never ends mid-word."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0] if " " in text[:limit + 1] else text[:limit]
    return cut.rstrip(" ,;:-–—")


def plain_text(content: str, limit: int = 6000) -> str:
    doc = extract(content)
    parts = [t for _, t in doc.headings[:1]] + doc.blocks
    text = "\n".join(parts)
    return text if len(text) <= limit else clip(text, limit)


def analyze(content: str, *, title: str = "", keyword: str = "", meta_description: str = "",
            slug: str = "", language: str = "es", content_type: str = "article") -> Dict:
    language = analysis_language(language)
    doc = extract(content)
    h1 = next((t for lvl, t in doc.headings if lvl == 1), "")
    keyword_raw = " ".join((keyword or "").split())
    ctx = _Ctx(
        doc=doc, language=language, ctype=content_type or "article",
        title=" ".join((title or h1).split()), keyword=keyword_terms(keyword_raw), keyword_raw=keyword_raw,
        meta=" ".join((meta_description or "").split()), slug=(slug or "").strip(),
        tokens=words(normalize(" ".join(doc.blocks + [t for _, t in doc.headings]))),
    )
    checks = [fn(ctx) for fn in CHECKS]
    applicable = [c for c in checks if c.status != NA]
    total = sum(c.weight for c in applicable)
    score = round(100 * sum(c.weight * _POINTS[c.status] for c in applicable) / total) if total else 0
    sents = [s for b in doc.blocks for s in sentences(b)]
    kw_count = keyword_count(doc.blocks, [t for _, t in doc.headings], ctx.keyword)
    todo = sorted((c for c in applicable if c.status != PASS and c.suggestion),
                  key=lambda c: (c.status != FAIL, -c.weight))
    return {
        "score":   score,
        "grade":   "good" if score >= 80 else "ok" if score >= 50 else "poor",
        "checks":  [c.as_dict() for c in checks],
        "suggestions": [f"{c.label}: {c.suggestion}" for c in todo],
        "stats": {
            "words":           len(ctx.tokens),
            "sentences":       len(sents),
            "paragraphs":      len(doc.blocks),
            "readingMinutes":  max(1, round(len(ctx.tokens) / WORDS_PER_MINUTE)) if ctx.tokens else 0,
            "keywordCount":    kw_count,
            "keywordDensity":  round(100 * kw_count / len(ctx.tokens), 2) if ctx.tokens else 0.0,
            "readability":     readability(doc.blocks, language),
            "headings":        {f"h{i}": sum(1 for lvl, _ in doc.headings if lvl == i) for i in (1, 2, 3)},
            "links":           len(doc.links),
            "images":          len(doc.images),
        },
        "language": language,
        "contentType": ctx.ctype,
    }
