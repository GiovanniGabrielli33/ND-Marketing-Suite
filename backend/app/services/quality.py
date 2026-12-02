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
- Vary sentence length. No stacks of adjectives, no rhetorical triplets, no exclamation-mark enthusiasm.
- Sound like a person, not like a model. Do NOT use: the "no es solo X, es Y" / "not just X, but Y" contrast;
  closers like "en conclusión" / "en resumen" / "in conclusion"; hooks like "¿Sabías que…?" or "Imagina un mundo…";
  em dashes (—): use a comma, a period or parentheses instead (one at most in the whole text).
- Prefer plain, concrete verbs and nouns over abstract ones ("potenciar", "optimizar", "soluciones integrales",
  "sinergia", "holístico", "disruptivo", "leverage", "seamless"). Do not end every paragraph with a punchy one-line moral.
- Headings must say what the section contains ("Cómo se arma el pedido", not "Introducción" or "Conclusión")."""

# One form of address from the first line to the last. Exposed on its own so prompts that do not carry the
# full rules (SEO metadata) can include it.
ADDRESS_RULE = (
    "Address the reader with ONE form from the first line to the last. In Spanish use \u00abt\u00fa\u00bb and never mix it with "
    "\u00abusted\u00bb (no \u00abSu equipo\u00bb next to \u00abtu equipo\u00bb, no \u00abLea\u00bb in the same text as \u00abescribe\u00bb), unless the "
    "brand guidelines or the source clearly set \u00abusted\u00bb. In any language keep one consistent register."
)
NO_ABSOLUTES_RULE = (
    "Do not state absolutes the source does not back (never, always, guaranteed, \u00abjam\u00e1s\u00bb, \u00absiempre\u00bb, "
    "\u00abgarantizado\u00bb, \u00absin excepci\u00f3n\u00bb): say what the source supports or what usually happens."
)
ANTI_GENERIC_RULES += "\n- " + ADDRESS_RULE + "\n- " + NO_ABSOLUTES_RULE

# Social posts that all end with a question read like a template.
POST_CLOSING_RULE = (
    "Do not close every post with a question. Pick the ending that fits: a concrete next step, a plain statement "
    "of the takeaway, or (only if it is a real question the audience can answer from experience) one question. "
    "Never use \u00abte leo en los comentarios\u00bb, \u00abcu\u00e9ntame en los comentarios\u00bb or \u00ablet me know in the comments\u00bb."
)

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
    r"(?:te leo|cu[eé]ntame|d[eé]jame (?:tu|un) comentario) (?:en los comentarios|abajo)",
    r"no (?:es|son) (?:solo|solamente|simplemente|s[oó]lo) [^.;:!?]{1,60}?[,;]? (?:sino|es|son)\b",
    r"\ben (?:conclusi[oó]n|resumen),",
    r"¿sab[ií]as que\b",
    r"imagina (?:un|una|que|por un momento)\b",
    r"\b(?:hol[ií]stic[oa]s?|sinergias?|disruptiv[oa]s?)\b",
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
    r"let me know in the comments",
    r"(?:it'?s|this is|that'?s) not (?:just|only|merely) [^.;:!?]{1,60}?,? (?:it'?s|but|this is)\b",
    r"\bin (?:conclusion|summary),",
    r"imagine (?:a world|if|a future)\b",
    r"\b(?:tapestry|seamless(?:ly)?|synerg(?:y|ies)|holistic)\b",
]
_GENERIC_RE = re.compile("|".join(f"(?:{p})" for p in _GENERIC_PATTERNS), re.I)
_TAG_RE = re.compile(r"<[^>]+>")

# Em dashes are the most recognisable machine tell: a couple are fine, a sprinkling is not.
EM_DASH_LIMIT = 3
EM_DASH_LABEL = "raya larga (—) usada repetidamente"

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
    if plain.count("—") >= EM_DASH_LIMIT:
        found.append(EM_DASH_LABEL)
    return found


def build_specificity_fix_prompt(text: str, found: List[str]) -> str:
    return (
        "The text below contains generic filler phrases that make it sound machine-written: "
        f"{'; '.join(found)}.\n"
        "Rewrite ONLY the sentences that contain them: replace each with a concrete statement that uses "
        "details already present in the text, or delete the sentence if it adds nothing. For repeated em dashes (—), replace them with "
        "commas, periods or parentheses and keep at most one. Invent no facts, "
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
