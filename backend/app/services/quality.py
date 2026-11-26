"""Anti-generic writing rules.

The generated copy must read like a specialist wrote it for THIS business, not
like a template ("en el mundo actual…", "lleva tu negocio al siguiente nivel").
Three pieces, used by every generation path:

  * ANTI_GENERIC_RULES  — appended to the generation prompts;
  * find_generic()      — deterministic detector for stock filler phrases;
  * build_specificity_fix_prompt() — one corrective rewrite when the detector
    still finds something (same idea as the brand forbidden-word pass).
"""
from __future__ import annotations

import re
from typing import List

ANTI_GENERIC_RULES = """WRITING QUALITY — sound like a specialist who knows this business, not like a template:
- Be specific: tie every claim, benefit or tip to a concrete detail of the source/brief (product, audience,
  offer, number, example). If the source gives nothing concrete for a point, leave that point out instead of padding.
- Never invent statistics, customers, testimonials, prices or results.
- Do not open with a definition of the topic or with a line about how important or fast-moving it is: open with the
  reader's concrete problem or with the offer.
- Avoid stock filler in any language, for example: "in today's fast-paced world", "en el mundo actual",
  "en la era digital", "hoy en día", "no dudes en", "lleva tu negocio al siguiente nivel", "take it to the next level",
  "unlock the power", "game-changer", "es importante destacar", "cabe destacar", "sin lugar a dudas", "dive into".
- Vary sentence length. No stacks of adjectives, no rhetorical triplets, no exclamation-mark enthusiasm."""

# Stock phrases that mark text as machine-written. Deliberately narrow: each entry is
# something a human copywriter would be embarrassed to ship, not a normal word.
_GENERIC_PATTERNS = [
    # Spanish
    r"en (?:el|este) mundo (?:actual|de hoy|digital|moderno)",
    r"en la era (?:digital|actual|moderna)",
    r"hoy en d[ií]a",
    r"en un mundo (?:cada vez )?(?:m[aá]s )?(?:competitivo|digital|globalizado|conectado|cambiante|acelerado)",
    r"en el (?:din[aá]mico|vertiginoso|acelerado|cambiante) mundo",
    r"no dudes en",
    r"(?:lleva|llevar|llevarlo|llevarte)[^.]{0,30}al siguiente nivel",
    r"es (?:importante|fundamental|crucial|esencial) (?:destacar|mencionar|se[ñn]alar|recordar)",
    r"cabe (?:destacar|mencionar|se[ñn]alar)",
    r"sin lugar a dudas",
    r"(?:un )?cambio de juego",
    r"desbloquea (?:el|todo el) (?:poder|potencial)",
    # English
    r"in today'?s (?:fast[- ]paced|digital|competitive|ever[- ]changing|modern) (?:world|landscape|era|age)",
    r"in the (?:ever[- ]evolving|digital) (?:world|landscape|age)",
    r"take (?:your|the|it)\b[^.]{0,30}to the next level",
    r"unlock the (?:power|potential)",
    r"game[- ]changer",
    r"dive (?:in|into)\b",
    r"\bdelve\b",
    r"it'?s (?:important|worth) (?:to note|noting|to remember)",
    r"look no further",
]
_GENERIC_RE = re.compile("|".join(f"(?:{p})" for p in _GENERIC_PATTERNS), re.I)
_TAG_RE = re.compile(r"<[^>]+>")

# A rewrite that shrinks the text this much has deleted content instead of rephrasing it.
MIN_KEPT_RATIO = 0.6


def find_generic(text: str) -> List[str]:
    """Stock filler phrases present in `text` (HTML tags ignored), in order, de-duplicated."""
    plain = " ".join(_TAG_RE.sub(" ", text or "").split())      # tags and line breaks must not split a phrase
    found: List[str] = []
    for m in _GENERIC_RE.finditer(plain):
        phrase = " ".join(m.group(0).split()).lower()
        if phrase not in found:
            found.append(phrase)
    return found


def build_specificity_fix_prompt(text: str, found: List[str]) -> str:
    return (
        "The text below contains generic filler phrases that make it sound machine-written: "
        f"{'; '.join(found)}.\n"
        "Rewrite ONLY the sentences that contain them: replace each with a concrete statement that uses "
        "details already present in the text, or delete the sentence if it adds nothing. Invent no facts, "
        "numbers or names. Keep everything else, the language, the length and the EXACT same format "
        "(HTML tags, JSON structure or plain text). Output ONLY the corrected text, with no commentary: "
        "do not mention these phrases or this correction.\n\n"
        f"TEXT:\n{text}"
    )


def is_better_rewrite(original: str, fixed: str, before: List[str], after: List[str]) -> bool:
    """Keep the corrective rewrite only if it removed filler without gutting the text."""
    if not fixed or len(after) >= len(before):
        return False
    return len(_TAG_RE.sub("", fixed)) >= MIN_KEPT_RATIO * len(_TAG_RE.sub("", original))
