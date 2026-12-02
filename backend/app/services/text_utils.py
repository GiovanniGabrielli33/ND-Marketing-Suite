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


_DANGEROUS_RE = re.compile(r"<(script|style|iframe|object|embed)[^>]*>.*?</\1\s*>", re.I | re.S)
_DANGEROUS_OPEN_RE = re.compile(r"</?(script|iframe|object|embed|frame|frameset|base|meta|link)\b[^>]*>", re.I)
_ON_ATTR_RE = re.compile(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_JS_URL_RE = re.compile(r"(href|src)\s*=\s*([\"'])\s*javascript:[^\"']*\2", re.I)


def strip_active_content(html_text: str) -> str:
    """Remove anything executable from model / user HTML: script-like elements
    (with their body when closed, the bare tag otherwise), on* handlers and
    javascript: URLs. Defence in depth: every preview is also sandboxed."""
    out = _DANGEROUS_RE.sub("", html_text)
    out = _DANGEROUS_OPEN_RE.sub("", out)
    out = _ON_ATTR_RE.sub("", out)
    return _JS_URL_RE.sub(r'\1="#"', out)


_MD_FENCE_RE = re.compile(r"(?:^```[^\n]*\n?)|(?:\n?```$)", re.M)
_MD_HEADING_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.M)
_MD_BULLET_RE = re.compile(r"^([ \t]*)[*\u2022][ \t]+", re.M)
_MD_BOLD_RE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_MD_ITALIC_RE = re.compile(r"(?<![\w*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![\w*])")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_BLANKS_RE = re.compile(r"\n{3,}")


def plain_chat_text(text: Optional[str]) -> str:
    """The chat bubble shows plain text, so markdown the model still emits would appear as symbols:
    drop headings/bold/italics/fences, turn "* item" into "- item" and "[t](u)" into "t (u)"."""
    t = (text or "").replace("\r\n", "\n")
    t = _MD_FENCE_RE.sub("", t)
    t = _MD_HEADING_RE.sub("", t)
    t = _MD_BULLET_RE.sub(r"\1- ", t)
    t = _MD_BOLD_RE.sub(r"\2", t)
    t = _MD_ITALIC_RE.sub(r"\1", t)
    t = _MD_LINK_RE.sub(r"\1 (\2)", t)
    t = t.replace("`", "")
    return _BLANKS_RE.sub("\n\n", t).strip()
