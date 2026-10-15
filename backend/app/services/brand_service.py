"""
Brand guidelines — RF-MKT-07.

"Configurar lineamientos de marca (tono, vocabulario permitido/prohibido,
estilo) que los agentes apliquen automáticamente."

How it works
------------
1. Configured ONCE per account in Settings → stored at settings.brand:
       { enabled, tone, style, language, allowedWords[], forbiddenWords[] }
2. Applied AUTOMATICALLY to every LLM call made on that user's behalf:
   gemini_service._chat_completion() reads the active brand and injects it as
   a system instruction — every agent (chapters, content, refine, social
   posts, proposals, translation, chat) goes through that single function.
3. VERIFIED after generation: forbidden words are searched in the output
   (case/accent-insensitive, whole words, simple plurals). If any slipped
   through, one corrective rewrite pass runs; leftovers are logged.

The active brand travels in a ContextVar, so no public LLM function
signature had to change:
  - Celery tasks  → set by a task_prerun signal from the job's userId
                    (app/workers/brand_signals.py)
  - API endpoints → `with brand_context(await load_brand(user.sub)): ...`
"""
from __future__ import annotations

import contextvars
import logging
import re
import unicodedata
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

from app.services.firestore_service import settings_repo

logger = logging.getLogger(__name__)

_current_brand: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "current_brand", default=None
)
# Records what the post-generation check found/fixed (used by the preview endpoint).
_enforcement_events: contextvars.ContextVar[Optional[List[Dict[str, Any]]]] = contextvars.ContextVar(
    "brand_enforcement_events", default=None
)

LANGUAGE_NAMES = {
    "es": "Spanish (neutral Latin American)",
    "en": "English",
    "pt": "Portuguese",
}


# ── Loading / normalising ─────────────────────────────────────────────────────
def _clean_words(values: Any) -> List[str]:
    if not isinstance(values, list):
        return []
    out: List[str] = []
    for v in values:
        if isinstance(v, str) and v.strip() and v.strip() not in out:
            out.append(v.strip())
    return out[:50]


def normalize_brand(raw: Any) -> Optional[Dict[str, Any]]:
    """Return a clean brand dict, or None when disabled / nothing configured."""
    if not isinstance(raw, dict) or raw.get("enabled") is False:
        return None
    brand = {
        "tone":      (raw.get("tone") or "").strip(),
        "style":     (raw.get("style") or "").strip(),
        "language":  (raw.get("language") or "").strip(),
        "allowed":   _clean_words(raw.get("allowedWords")),
        "forbidden": _clean_words(raw.get("forbiddenWords")),
    }
    if not any(brand.values()):
        return None
    return brand


async def load_brand(user_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Fetch the user's guidelines. Never raises — generation must not break
    because settings couldn't be read."""
    if not user_id:
        return None
    try:
        doc = await settings_repo.get_by_user(user_id)
    except Exception:
        logger.exception("Could not load brand guidelines for user=%s", user_id)
        return None
    return normalize_brand((doc or {}).get("brand"))


# ── Context propagation ───────────────────────────────────────────────────────
def get_current_brand() -> Optional[Dict[str, Any]]:
    return _current_brand.get()


def activate_brand(brand: Optional[Dict[str, Any]]):
    """Low-level: set brand + fresh event log; returns tokens for deactivate_brand()."""
    return (_current_brand.set(brand), _enforcement_events.set([]))


def deactivate_brand(tokens) -> None:
    brand_token, events_token = tokens
    _current_brand.reset(brand_token)
    _enforcement_events.reset(events_token)


@contextmanager
def brand_context(brand: Optional[Dict[str, Any]]):
    tokens = activate_brand(brand)
    try:
        yield
    finally:
        deactivate_brand(tokens)


def record_enforcement(event: Dict[str, Any]) -> None:
    events = _enforcement_events.get()
    if events is not None:
        events.append(event)


def get_enforcement_events() -> List[Dict[str, Any]]:
    return list(_enforcement_events.get() or [])


# ── Prompt building ───────────────────────────────────────────────────────────
def build_brand_instructions(brand: Dict[str, Any]) -> str:
    lines = ["BRAND GUIDELINES — mandatory for every piece of text you produce:"]
    if brand.get("tone"):
        lines.append(f"- Tone of voice: {brand['tone']}")
    if brand.get("style"):
        lines.append(f"- Writing style: {brand['style']}")
    if brand.get("language"):
        lang = LANGUAGE_NAMES.get(brand["language"], brand["language"])
        lines.append(
            f"- Write in {lang}, unless the task explicitly asks for another language "
            "(e.g. a translation to a target language)."
        )
    if brand.get("allowed"):
        lines.append(
            "- Preferred brand vocabulary — use these terms naturally where relevant: "
            + ", ".join(brand["allowed"])
        )
    if brand.get("forbidden"):
        lines.append(
            "- FORBIDDEN words/expressions — never use them, nor their plural or "
            "inflected forms; always use a suitable alternative: "
            + ", ".join(brand["forbidden"])
        )
    lines.append(
        "- These guidelines take precedence over any tone/style hint in the request, "
        "but never change the requested output FORMAT (HTML, JSON or plain text)."
    )
    lines.append(
        "- Apply the guidelines SILENTLY: never mention them, never quote or name a forbidden "
        "word (not even to say you avoided it), and never add notes, preambles or explanations "
        "about them. If the request itself uses a forbidden word, just use an alternative."
    )
    return "\n".join(lines)


def build_fix_prompt(text: str, found: List[str]) -> str:
    return (
        "The text below violates the brand guidelines: it contains these FORBIDDEN "
        f"words/expressions: {', '.join(found)}.\n"
        "Rewrite it replacing EVERY occurrence (including plural and inflected forms) "
        "with suitable alternatives. Change nothing else: keep the same meaning, length, "
        "language and the EXACT same format (HTML tags, JSON structure or plain text). "
        "Output ONLY the corrected text, with no commentary: do not mention the forbidden "
        "words, the guidelines or this correction.\n\n"
        f"TEXT:\n{text}"
    )


# ── Meta-commentary ───────────────────────────────────────────────────────────
# Seen 07-oct: asked for "una plataforma revolucionaria", the model answered
# 'No podemos usar la palabra "revolucionario" según las directrices de marca.
# Aquí tienes un post…' — leaking the guideline AND the forbidden word itself.
_META_RE = re.compile(
    r"directric|lineamiento|guideline|pautas de marca|palabras? prohibid|forbidden word"
    r"|no (?:podemos|puedo|se puede|debo) usar|can(?:no|')t use|"
    r"^\s*(?:aqu[ií] (?:tienes|est[aá]|va)|here(?:'s| is| are))\b",
    re.I,
)
_PARA_SPLIT_RE = re.compile(r"(?<=</p>)|\n\s*\n")


def strip_meta_commentary(text: str, forbidden: Optional[List[str]] = None) -> str:
    """Drop leading/trailing paragraphs in which the model talks ABOUT the
    guidelines (instead of just following them). Only short boundary
    paragraphs are touched, so real content is never removed."""
    if not text or not text.strip():
        return text
    blocks = [b for b in _PARA_SPLIT_RE.split(text) if b and b.strip()]
    if len(blocks) < 2:
        return text

    def is_meta(block: str) -> bool:
        plain = re.sub(r"<[^>]+>", " ", block).strip()
        return len(plain) < 500 and bool(_META_RE.search(plain))

    while len(blocks) > 1 and is_meta(blocks[0]):
        blocks.pop(0)
    while len(blocks) > 1 and is_meta(blocks[-1]):
        blocks.pop()
    joiner = "" if text.lstrip().startswith("<") else "\n\n"
    return joiner.join(b.strip() for b in blocks).strip()


# ── Verification ──────────────────────────────────────────────────────────────
def _fold(s: str) -> str:
    """lowercase + strip accents, so 'Barató' / 'BARATO' / 'barato' all match."""
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def find_forbidden(text: str, forbidden: List[str]) -> List[str]:
    """Forbidden entries present in `text` (HTML stripped; whole words,
    case/accent-insensitive; simple plurals s/es; multi-word phrases OK)."""
    if not text or not forbidden:
        return []
    plain = _fold(re.sub(r"<[^>]+>", " ", text))
    found: List[str] = []
    for word in forbidden:
        w = _fold(word).strip()
        if not w:
            continue
        # Gender/number inflection of every word: "revolucionario" also matches
        # revolucionaria / revolucionarios / revolucionarias (seen 07-oct: the
        # feminine form slipped through); "precio bajo" matches "precios bajos".
        def inflect(part: str) -> str:
            if len(part) > 3 and part[-1] in "oa":
                return re.escape(part[:-1]) + r"(?:o|a|os|as)"
            return re.escape(part) + r"(?:s|es)?"
        body = r"\s+".join(inflect(p) for p in w.split())
        if re.search(rf"(?<!\w){body}(?!\w)", plain):
            found.append(word)
    return found
