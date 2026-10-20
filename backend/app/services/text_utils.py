"""Small text helpers shared by services, routers and workers.

They replace regexes flagged by SonarQube (S8786, S5850, S5855) whose
overlapping ``\\s*`` quantifiers allowed super-linear backtracking on long
runs of whitespace. Every helper here runs in linear time.
"""
from __future__ import annotations

import re
from typing import Optional

_LEADING_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*")
_PLACEHOLDER_TITLE_RE = re.compile(r"(?:cap[ií]tulo|chapter|cap\.?|ch\.?)?\s*\d*", re.I)


def strip_code_fences(text: Optional[str]) -> str:
    """Remove a leading ```lang fence and a trailing ``` fence, if present."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = _LEADING_FENCE_RE.sub("", t, count=1)
    if t.endswith("```"):
        t = t[:-3].rstrip()
    return t


def strip_lang_suffix(title: Optional[str]) -> str:
    """Remove every trailing "[Language]" tag: "Intro [EN] [ES]" → "Intro".

    Uses plain string scans instead of a regex, because an unanchored regex
    search for this pattern is quadratic on long whitespace runs. Falls back to
    the original title when nothing would be left.
    """
    original = title or ""
    t = original
    while True:
        s = t.rstrip()
        if not s.endswith("]"):
            break
        start = s.rfind("[", 0, len(s) - 1)
        inner = s[start + 1:-1]
        if start < 0 or not inner or "]" in inner:
            break
        t = s[:start]
    return t.strip() or original


def is_placeholder_title(title: Optional[str]) -> bool:
    """True for empty or generic titles such as "Capítulo 3", "Chapter", "Cap. 2", "7"."""
    return bool(_PLACEHOLDER_TITLE_RE.fullmatch((title or "").strip()))
