"""AI suggestions for SEO metadata (RF-MKT-06: "…y sugerir mejoras").

The evaluation (seo.py) is deterministic; the model only proposes what a writer
would otherwise draft by hand: candidate focus keywords, an SEO title, a meta
description and a slug. Nothing is saved here — the user picks what to keep.

The output is validated: lengths are enforced at a word boundary, the slug is
rebuilt locally, keywords are de-duplicated, and when the user already chose a
focus keyword the meta texts must contain it (one corrective retry, otherwise
the suggestion comes back with a warning).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.services import gemini_service, seo
from app.services.quality import ADDRESS_RULE

logger = logging.getLogger(__name__)

MAX_KEYWORDS = 5
_TYPE_NAMES = {
    "article": "blog article", "blog": "blog post", "chapter": "book chapter",
    "whitepaper": "whitepaper", "newsletter": "newsletter", "one_pager": "one-pager",
}


class SuggestionError(Exception):
    """The model did not return usable suggestions."""


def _prompt(text: str, title: str, keyword: str, language_name: str, ctype: str, fix: Optional[str]) -> str:
    kw_rule = (f'The focus keyword is "{keyword}": keep it as the first keyword and use it in metaTitle and '
               f'metaDescription, written naturally (proper capitalization and acronyms like IA/AI/B2B in '
               f'capitals; small connecting words may change, the meaningful words may not).' if keyword else
               "Propose the focus keywords people would search to find this content.")
    return f"""You are a B2B SEO specialist. Write SEO metadata for this {_TYPE_NAMES.get(ctype, 'content')}.
Write everything in {language_name}. {kw_rule}

Rules:
- keywords: up to {MAX_KEYWORDS} search phrases of 1 to 4 words that really appear in or match the text,
  most valuable first, each with a one-line reason.
- metaTitle: {seo.TITLE_GOOD[0]}–{seo.TITLE_GOOD[1]} characters, the focus keyword near the start.
- metaDescription: {seo.META_GOOD[0]}–{seo.META_GOOD[1]} characters, with the focus keyword, a concrete
  benefit and an invitation to read. No invented figures, no clickbait.
- {ADDRESS_RULE}
- slug: lowercase words joined by hyphens, max 6 words.
{f"- Fix this in your previous answer: {fix}" if fix else ""}
Current title: {title or "(none)"}

CONTENT:
{text}

Return ONLY JSON: {{"keywords": [{{"keyword": "...", "reason": "..."}}], "metaTitle": "...",
"metaDescription": "...", "slug": "..."}}"""


def _clean_keywords(raw: Any, keyword: str) -> List[Dict[str, str]]:
    out, seen = [], set()
    items = ([{"keyword": keyword, "reason": ""}] if keyword else []) + (raw if isinstance(raw, list) else [])
    for item in items:
        kw = item.get("keyword") if isinstance(item, dict) else item
        kw = " ".join(str(kw or "").split()).strip(" .,;:\"'")
        key = seo.normalize(kw)
        if not kw or len(kw) > 60 or len(kw.split()) > 6 or key in seen:
            continue
        seen.add(key)
        reason = item.get("reason") if isinstance(item, dict) else ""
        out.append({"keyword": kw, "reason": " ".join(str(reason or "").split())[:200]})
    return out[:MAX_KEYWORDS]


def _clean(data: Any, keyword: str) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise SuggestionError("La IA no devolvió sugerencias válidas.")
    keywords = _clean_keywords(data.get("keywords"), keyword)
    focus = keyword or (keywords[0]["keyword"] if keywords else "")
    meta_title = seo.clip(str(data.get("metaTitle") or ""), seo.TITLE_GOOD[1])
    meta_desc = seo.clip(str(data.get("metaDescription") or ""), seo.META_GOOD[1])
    slug = seo.slugify(str(data.get("slug") or "") or focus or meta_title)
    if not (meta_title and meta_desc):
        raise SuggestionError("La IA no devolvió meta título ni meta descripción.")
    return {"keywords": keywords, "metaTitle": meta_title, "metaDescription": meta_desc, "slug": slug}


def _problems(s: Dict[str, Any], keyword: str) -> List[str]:
    out = []
    if keyword:
        kw = seo.keyword_terms(keyword)
        for field in ("metaTitle", "metaDescription"):
            if not seo.contains_keyword(s[field], kw):
                out.append(f'{field} must contain "{keyword}"')
    if len(s["metaDescription"]) < seo.META_OK[0]:
        out.append(f"metaDescription is too short ({len(s['metaDescription'])} characters)")
    return out


async def suggest(content: str, *, title: str = "", keyword: str = "", language_name: str = "Español",
                  content_type: str = "article") -> Dict[str, Any]:
    """{keywords, metaTitle, metaDescription, slug, warnings}. Raises SuggestionError."""
    text = seo.plain_text(content)
    if len(seo.words(text)) < 20:
        raise SuggestionError("El contenido es demasiado corto para sugerir metadatos.")
    keyword = " ".join((keyword or "").split())
    best, fix = None, None
    for _ in range(2):
        raw = await gemini_service._chat_completion(
            [{"role": "user", "content": _prompt(text, title, keyword, language_name, content_type, fix)}])
        try:
            current = _clean(gemini_service._safe_json(raw or ""), keyword)
        except (SuggestionError, ValueError):
            logger.info("SEO suggest: unusable model output, retrying.")
            fix = "return valid JSON with every field filled"
            continue
        problems = _problems(current, keyword)
        if best is None or len(problems) < len(best[1]):
            best = (current, problems)
        if not problems:
            break
        fix = "; ".join(problems)
    if best is None:
        raise SuggestionError("La IA no devolvió sugerencias válidas. Intenta de nuevo.")
    result, problems = best
    warnings = []
    if any("must contain" in p for p in problems):
        warnings.append(f"Revisa que la meta descripción y el título incluyan «{keyword}».")
    if any("too short" in p for p in problems):
        warnings.append("La meta descripción sugerida quedó corta: complétala antes de usarla.")
    return {**result, "warnings": warnings}
