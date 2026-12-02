"""Channel adaptation for publications — RF-MKT-08.

Turns a piece of source content (book, chapter or asset) into the version a
specific channel needs:

  * linkedin / x / facebook / instagram → one native post, within the
    channel's character limit (one corrective retry, then a safe trim);
  * blog  → a full SEO article (reuses the RF-MKT-01 "article" agent);
  * email → subject + preheader + HTML body (reuses the "newsletter" agent).

Every call goes through gemini_service._chat_completion(), so brand
guidelines (RF-MKT-07) apply automatically inside the Celery task.
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.services import content_agents, gemini_service
from app.services.quality import ANTI_GENERIC_RULES, POST_CLOSING_RULE
from app.services.text_utils import strip_code_fences

logger = logging.getLogger(__name__)

MAX_INSTRUCTIONS = 1000
MAX_FIELD = 150                    # subject / preheader length accepted by the schema


@dataclass(frozen=True)
class PostSpec:
    name: str
    limit: int                     # hard limit enforced by the API
    target: str                    # what we ask the model for (safely under the limit)
    rules: List[str]


POST_SPECS: Dict[str, PostSpec] = {
    "linkedin": PostSpec(
        name="LinkedIn", limit=3000, target="900 to 1400 characters (a post, not an article: at most 3 short ideas)",
        rules=[
            "The first two lines are the hook: they are all readers see before 'see more'.",
            "Short paragraphs of 1–2 sentences separated by a blank line; a short list is fine.",
            "Deliver one concrete insight or framework from the source, written for B2B decision-makers.",
            POST_CLOSING_RULE,
            "End with 3 to 5 relevant hashtags on the last line.",
        ],
    ),
    "x": PostSpec(
        name="X (Twitter)", limit=280, target="at most 250 characters, hashtags included",
        rules=[
            "One single idea, punchy and specific. No thread, no numbering.",
            "At most 2 hashtags. No emojis unless they add meaning.",
        ],
    ),
    "facebook": PostSpec(
        name="Facebook", limit=63206, target="400 to 1000 characters",
        rules=[
            "Conversational and close, but still professional.",
            POST_CLOSING_RULE,
            "At most 3 hashtags.",
        ],
    ),
    "instagram": PostSpec(
        name="Instagram", limit=2200, target="600 to 1500 characters",
        rules=[
            "The first 125 characters must work alone as a hook (Instagram cuts the caption there).",
            "Short lines with line breaks; emojis allowed but sparingly.",
            "Call to action that does not rely on a clickable link (e.g. 'link in bio', 'save this post').",
            POST_CLOSING_RULE,
            "End with 5 to 10 relevant hashtags.",
        ],
    ),
}

DOCUMENT_CHANNELS = {"blog": "article", "email": "newsletter"}
CHANNELS = tuple(POST_SPECS) + tuple(DOCUMENT_CHANNELS)


# ── Source context ────────────────────────────────────────────────────────────
def _plain(text: str) -> str:
    return content_agents._plain(text)


def book_source(book: Dict[str, Any], chapters: List[Dict[str, Any]]) -> str:
    return content_agents.book_context(book, chapters)


def chapter_source(book: Dict[str, Any], chapter: Dict[str, Any]) -> str:
    body = _plain(chapter.get("content") or chapter.get("description") or "")
    limit = content_agents.MAX_SOURCE_CHARS
    lines = [f"SOURCE BOOK: {book.get('title', '')}", f"SOURCE CHAPTER: {chapter.get('title', '')}"]
    if book.get("targetAudience"):
        lines.append(f"TARGET AUDIENCE: {book['targetAudience']}")
    lines.append("CHAPTER TEXT (use it as the factual base):\n" + body[:limit] + ("…" if len(body) > limit else ""))
    return "\n".join(lines)


def asset_source(asset: Dict[str, Any], channel: str) -> str:
    """Assets store HTML (documents) or JSON (social posts, infographics)."""
    raw = asset.get("content") or ""
    text = ""
    if (asset.get("mimeType") or "").endswith("json") or raw.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, list):
            names = {channel, "twitter"} if channel == "x" else {channel}
            same = [p for p in data if isinstance(p, dict) and p.get("platform") in names]
            text = "\n\n".join(str(p.get("content", "")) for p in (same or data) if isinstance(p, dict))
        elif isinstance(data, dict):
            text = json.dumps(data, ensure_ascii=False)
    if not text:
        text = _plain(raw)
    limit = content_agents.MAX_SOURCE_CHARS
    return f"SOURCE ASSET: {asset.get('title', '')}\nCONTENT:\n{text[:limit]}"


MIN_SOURCE_WORDS = 50


def has_enough_source(source_text: str) -> bool:
    """With only a title and a few words the model can only invent."""
    return len(_plain(source_text).split()) >= MIN_SOURCE_WORDS


# ── Short posts ───────────────────────────────────────────────────────────────
_TAG = re.compile(r"<[^>]+>")


def _clean_post(text: str) -> str:
    t = strip_code_fences(text)
    t = html.unescape(_TAG.sub("", t)).strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'“”":
        t = t[1:-1].strip()
    return re.sub(r"\n{3,}", "\n\n", t)


def trim_to(text: str, limit: int) -> str:
    """Cut at a word boundary and add an ellipsis, staying within `limit` characters."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:-\n") + "…"


def _post_prompt(spec: PostSpec, source: str, language: str, tone: str, instructions: str) -> str:
    rules = "\n".join(f"- {r}" for r in spec.rules)
    extra = f"\nEXTRA INSTRUCTIONS FROM THE MARKETER:\n{instructions}\n" if instructions else ""
    return f"""You are a B2B social media manager. Write ONE native {spec.name} post based ONLY on the source below.

{source}
{extra}
OUTPUT LANGUAGE: {language}
TONE: {gemini_service.STYLE_PROMPTS.get(tone, tone)}
LENGTH: {spec.target} (hard limit {spec.limit} characters).

RULES:
{rules}
- Stay faithful to the source; do not invent figures, clients, quotes or results.
- Output ONLY the post text: no title, no labels, no quotes around it, no markdown, no commentary.

{ANTI_GENERIC_RULES}"""


async def _write_post(channel: str, source: str, language: str, tone: str, instructions: str) -> Dict[str, Any]:
    spec = POST_SPECS[channel]
    messages = [{"role": "user", "content": _post_prompt(spec, source, language, tone, instructions)}]
    text = _clean_post(await gemini_service.remove_generic(await gemini_service._chat_completion(messages)))
    if len(text) > spec.limit:
        messages += [
            {"role": "assistant", "content": text},
            {"role": "user", "content": f"That has {len(text)} characters; the limit is {spec.limit}. "
                                        f"Rewrite it in {spec.target}. Output only the post."},
        ]
        text = _clean_post(await gemini_service.remove_generic(await gemini_service._chat_completion(messages)))
    text = trim_to(text, spec.limit)
    if not text:
        raise ValueError("El modelo no devolvió texto para la publicación.")
    return {"content": text}


# ── Blog / email ──────────────────────────────────────────────────────────────
def _pop_paragraph(document: str, css_class: str):
    """Find the <p class="css_class">…</p> paragraph; return (inner_html, document_without_it).

    Plain string scans instead of a regex (no backtracking on odd model output).
    """
    lower = document.lower()
    marker = lower.find(f'class="{css_class}"')
    if marker < 0:
        return None, document
    start = lower.rfind("<p", 0, marker)
    open_end = lower.find(">", marker)
    close = lower.find("</p>", open_end)
    if start < 0 or open_end < 0 or close < 0:
        return None, document
    return document[open_end + 1:close], document[:start] + document[close + 4:]


def _label_free(fragment: str) -> str:
    """'<strong>Asunto:</strong> Hola' → 'Hola' (the label is in the output language)."""
    text = _plain(fragment)
    head, sep, tail = text.partition(":")
    if sep and len(head) <= 20 and tail.strip():
        text = tail.strip()
    return text[:MAX_FIELD]


def split_email(document: str) -> Dict[str, Optional[str]]:
    """Pull subject / preheader out of a newsletter document; the rest is the body."""
    subject, document = _pop_paragraph(document, "subject")
    preheader, document = _pop_paragraph(document, "preheader")
    return {
        "subject": (_label_free(subject) or None) if subject else None,
        "preheader": (_label_free(preheader) or None) if preheader else None,
        "content": document.strip(),
    }


def _with_instructions(source: str, instructions: str) -> str:
    return f"{source}\n\nEXTRA INSTRUCTIONS FROM THE MARKETER:\n{instructions}" if instructions else source


# ── Figures the source does not support ──────────────────────────────────────
# Real test, 22-oct-2026 (Gemini 3.8 Flash): LinkedIn and Instagram claimed "a
# prediction accuracy above 70%" although the book never says it, despite the
# prompt forbidding invented figures. So it is checked, not just asked for.
# A number glued to letters (B2B, H2, Q3) is not a figure: the look-arounds skip it.
# A plain number is compared WITH the word after it ("10 días"), because a book
# almost always contains a bare "10" somewhere; a percentage is compared by value.
# Limitation: numbers written in words ("diez días") are not detected.
_FIGURE_RE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)*)(\s?%)?(?![\w%])(?:\s+([^\W\d_]+))?")


def _figures(text: str) -> List[tuple]:
    """(shown text, keys) per figure: keys = what must appear in the source for it
    to count as supported."""
    out = []
    for m in _FIGURE_RE.finditer(_plain(text)):
        value = m.group(1).replace(",", ".")
        if m.group(2):                                   # percentage → by value
            out.append((m.group(1) + "%", {f"{value}%"}))
        elif m.group(3):                                 # number + unit word
            out.append((f"{m.group(1)} {m.group(3)}", {f"{value} {m.group(3).lower()}"}))
        else:                                            # bare number
            out.append((m.group(1), {value}))
    return out


def invented_figures(text: str, allowed: str) -> List[str]:
    """Figures in `text` that the source + the marketer's instructions do not
    support, in order of appearance, without duplicates."""
    known = set()
    for m in _FIGURE_RE.finditer(_plain(allowed)):
        value = m.group(1).replace(",", ".")
        known.add(value)
        if m.group(2):
            known.add(f"{value}%")
        if m.group(3):
            known.add(f"{value} {m.group(3).lower()}")
    found: List[str] = []
    for shown, keys in _figures(text):
        if not keys & known and shown not in found:
            found.append(shown)
    return found


async def _drop_figures(text: str, figures: List[str], is_html: bool) -> str:
    """One corrective pass: rewrite the claims that rely on unsupported figures."""
    kind = "HTML" if is_html else "plain text"
    prompt = f"""The text below contains figures that do NOT appear in its source: {", ".join(figures)}.
Rewrite ONLY the sentences that use them so the claim no longer depends on a number
(describe it qualitatively or drop the claim). Keep everything else exactly as it is:
same language, tone, structure, length, hashtags and call to action.
Output ONLY the corrected {kind}, with no comments before or after.

TEXT:
{text}"""
    fixed = await gemini_service._chat_completion([{"role": "user", "content": prompt}])
    return content_agents.clean_html(fixed) if is_html else _clean_post(fixed)


async def _without_invented_figures(text: str, allowed: str, is_html: bool, channel: str) -> str:
    figures = invented_figures(text, allowed)
    if not figures:
        return text
    logger.info("adapt %s: unsupported figures %s — corrective pass", channel, figures)
    fixed = await _drop_figures(text, figures, is_html)
    remaining = invented_figures(fixed, allowed)
    if remaining:
        logger.warning("adapt %s: figures still unsupported after correction: %s", channel, remaining)
    # Keep the correction only if it helped and did not cut the text: a rewrite
    # that comes back shorter or unfinished would replace a complete document.
    shortened = len(_plain(fixed)) < 0.85 * len(_plain(text))
    truncated = is_html and content_agents.looks_truncated(fixed)
    if shortened or truncated:
        logger.warning("adapt %s: figure correction came back cut — keeping the original", channel)
        return text
    return fixed if fixed.strip() and len(remaining) < len(figures) else text


# Public name for other agents (RF-MKT-03 orchestration).
without_invented_figures = _without_invented_figures


# ── Entry point ───────────────────────────────────────────────────────────────
async def adapt(
    channel: str,
    source: str,
    language: str = "Español",
    tone: str = "professional",
    instructions: Optional[str] = None,
) -> Dict[str, Any]:
    """Return the fields to store on the publication: content (+ title / subject / preheader)."""
    extra = (instructions or "").strip()[:MAX_INSTRUCTIONS]
    allowed = f"{source}\n{extra}"
    if channel in POST_SPECS:
        post = await _write_post(channel, source, language, tone, extra)
        content = await _without_invented_figures(post["content"], allowed, False, channel)
        return {"content": trim_to(content, POST_SPECS[channel].limit)}
    if channel not in DOCUMENT_CHANNELS:
        raise ValueError(f"Canal no soportado: {channel}")

    doc = await content_agents.write_document(
        DOCUMENT_CHANNELS[channel], _with_instructions(source, extra), language, tone)
    html_doc = await _without_invented_figures(doc["html"], allowed, True, channel)
    if channel == "blog":
        return {"content": html_doc, "title": doc["title"][:300]}
    email = split_email(html_doc)
    return {**email, "title": doc["title"][:300]}
