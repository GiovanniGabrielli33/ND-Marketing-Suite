"""
Content agents — RF-MKT-01.

"Generar borradores de contenido (artículos, whitepapers, newsletters, posts,
etc.) a partir de un tema, palabras clave o brief, usando agentes de IA
especializados por tipo de contenido."

Each content type has its own agent: a role (who is writing), the structure
the piece must follow, a length target and type-specific rules. Every agent
works from one of two sources:

  * a BRIEF  — topic + keywords + free-text brief + audience, or
  * a BOOK   — an existing Book Concept (its original chapters, never the
               translations / segment variants), condensed into a context.

All calls go through gemini_service._chat_completion(), so brand guidelines
(RF-MKT-07) are applied automatically inside Celery tasks.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.services import gemini_service
from app.services.quality import ANTI_GENERIC_RULES, POST_CLOSING_RULE, find_generic
from app.services.text_utils import strip_active_content, strip_code_fences

# Types rendered as an HTML document (previewable + downloadable as PDF).
DOCUMENT_TYPES = ("article", "newsletter", "one_pager", "whitepaper")
# Every type the generic endpoint accepts.
BRIEF_TYPES = DOCUMENT_TYPES + ("social_post",)

MAX_SOURCE_CHARS = 14_000          # book context sent to the model
MAX_CHAPTER_EXCERPT = 2_500

SOCIAL_PLATFORMS = ("linkedin", "twitter", "facebook", "instagram")
# What we ask for per platform; the hard limit (SOCIAL_LIMITS) stays as the safety net.
SOCIAL_TARGETS = {
    "linkedin":  "900 to 1400 characters (a post, not an article: at most 3 short ideas)",
    "twitter":   "at most 250 characters",
    "facebook":  "400 to 1000 characters",
    "instagram": "600 to 1500 characters",
}

LANG_CODES = {"es": "Español", "en": "English", "pt": "Português", "fr": "Français", "de": "Deutsch", "it": "Italiano"}


def language_name(value: Optional[str]) -> str:
    """Requests may send 'es' / 'en'; the agents want a language name."""
    v = (value or "").strip()
    return LANG_CODES.get(v.lower(), v) or "Español"


@dataclass(frozen=True)
class ContentAgent:
    key: str
    label: str                      # shown in titles ("Artículo — …")
    role: str                       # system persona
    structure: List[str]
    length: str
    rules: List[str] = field(default_factory=list)
    min_headings: int = 1


AGENTS: Dict[str, ContentAgent] = {
    "article": ContentAgent(
        key="article",
        label="Artículo",
        role=("You are a senior B2B content marketer and SEO copywriter. You write blog articles "
              "that rank for their keywords and that decision-makers actually read to the end."),
        structure=[
            "<h1> title that includes the main keyword (max ~70 characters)",
            "Introduction (2 short paragraphs) with a hook that names the reader's problem",
            "3 to 5 sections with <h2> headings; use <h3>, bullet lists or a short example where it helps",
            "A practical section: steps, checklist or framework the reader can apply",
            "Conclusion with a clear call to action",
        ],
        length="900–1300 words",
        rules=[
            "Use every keyword naturally at least once (main keyword in the title, the intro and one <h2>); never keyword-stuff.",
            "Short paragraphs (2–4 sentences). Concrete examples over generic claims.",
            "Do not invent statistics, studies or quotes. If a figure is needed, describe it qualitatively.",
        ],
        min_headings=3,
    ),
    "newsletter": ContentAgent(
        key="newsletter",
        label="Newsletter",
        role=("You are an email marketing specialist who writes B2B newsletters with high open "
              "and click-through rates. You write like a trusted peer, not like an advert."),
        structure=[
            "First line: <p class=\"subject\"><strong>Asunto:</strong> …</p> — subject line, max 60 characters (translate the label to the output language)",
            "Second line: <p class=\"preheader\"><em>…</em></p> — preheader, max 100 characters",
            "<h1> headline",
            "Short greeting + 1 paragraph that hooks the reader",
            "2 or 3 blocks, each with an <h2>, 1–2 short paragraphs and one takeaway",
            "A single call-to-action paragraph with the CTA in <strong>",
            "Sign-off line",
        ],
        length="350–600 words",
        rules=[
            "Scannable: short paragraphs, one idea per block.",
            "Exactly ONE primary call to action.",
            "No spammy words in the subject (FREE, !!!, URGENT).",
        ],
        min_headings=2,
    ),
    "one_pager": ContentAgent(
        key="one_pager",
        label="One-Pager",
        role=("You are a B2B product marketer. You condense an offer into a one-page sales sheet "
              "that a busy executive understands in 60 seconds."),
        structure=[
            "<h1> headline with the core value proposition",
            "One-sentence subheadline",
            "<h2> section about the challenge the reader faces — 2–3 sentences",
            "<h2> section about the solution — 2–3 sentences",
            "<h2> section with the key benefits — a list of 3–4 bullets, each starting with a bold benefit",
            "<h2> section on why now / proof — 2 sentences (no invented numbers)",
            "A closing call-to-action paragraph wrapped in <p class=\"cta\">",
        ],
        length="250–400 words (it must fit on a single page)",
        rules=["Every sentence must earn its place: no filler, no long paragraphs."],
        min_headings=3,
    ),
    "whitepaper": ContentAgent(
        key="whitepaper",
        label="Whitepaper",
        role=("You are a research analyst writing an authoritative B2B whitepaper. You argue with "
              "structure and evidence, in a professional and neutral register."),
        structure=[
            "<h1> title",
            "<h2> executive summary section — 1 paragraph + 3 key findings as bullets",
            "<h2> section on the context and the problem",
            "<h2> analysis section — 2 or 3 sub-sections with <h3>",
            "<h2> section with the recommended approach / framework — numbered steps",
            "<h2> section on implementation considerations (risks, metrics to track)",
            "<h2> conclusion section",
        ],
        length="1500–2000 words",
        rules=[
            "Synthesize and argue — do not copy the source text paragraph by paragraph.",
            "Do not invent statistics, sources or quotes; when evidence is missing, say what should be measured.",
        ],
        min_headings=5,
    ),
}


# ── Sources ───────────────────────────────────────────────────────────────────
_TAG_RE = re.compile(r"<[^>]+>")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def brief_context(brief: Dict[str, Any]) -> str:
    lines = [f"TOPIC: {brief.get('topic', '').strip()}"]
    if brief.get("keywords"):
        lines.append("KEYWORDS: " + ", ".join(k.strip() for k in brief["keywords"] if k.strip()))
    if (brief.get("audience") or "").strip():
        lines.append(f"TARGET AUDIENCE: {brief['audience'].strip()}")
    if (brief.get("brief") or "").strip():
        lines.append(f"BRIEF / INSTRUCTIONS FROM THE MARKETER:\n{brief['brief'].strip()}")
    return "\n".join(lines)


def book_context(book: Dict[str, Any], chapters: List[Dict[str, Any]]) -> str:
    """Condense a Book Concept (original chapters only) into a source context."""
    originals = sorted(
        (c for c in chapters if not c.get("sourceChapterId")),
        key=lambda c: c.get("orderIndex", 0),
    )
    lines = [f"SOURCE BOOK: {book.get('title', '')}"]
    if book.get("description"):
        lines.append(f"BOOK DESCRIPTION: {book['description']}")
    if book.get("keywords"):
        lines.append("KEYWORDS: " + ", ".join(book["keywords"]))
    if book.get("targetAudience"):
        lines.append(f"TARGET AUDIENCE: {book['targetAudience']}")
    used = sum(len(line) for line in lines)
    if originals:
        lines.append("CHAPTERS (excerpts — use them as the factual base):")
    for i, ch in enumerate(originals, 1):
        body = _plain(ch.get("content") or ch.get("description") or "")
        budget = min(MAX_CHAPTER_EXCERPT, MAX_SOURCE_CHARS - used)
        if budget <= 200:
            lines.append(f"[{len(originals) - i + 1} more chapters omitted]")
            break
        excerpt = body[:budget] + ("…" if len(body) > budget else "")
        block = f"\n{i}. {ch.get('title', '')}\n{excerpt}"
        lines.append(block)
        used += len(block)
    return "\n".join(lines)


# ── Prompt + output handling ─────────────────────────────────────────────────
def build_messages(agent: ContentAgent, source: str, language: str, tone: str) -> List[Dict[str, str]]:
    structure = "\n".join(f"{i}. {s}" for i, s in enumerate(agent.structure, 1))
    rules = "\n".join(f"- {r}" for r in agent.rules)
    user = f"""Write a {agent.label.lower()} ({agent.key}) based ONLY on the source below.

{source}

OUTPUT LANGUAGE: {language} — write EVERYTHING in {language}: title, every heading, labels and body.
The REQUIRED STRUCTURE below is written in English only to describe each section: never copy its
wording as a heading — write your own specific, descriptive headings in {language}.
TONE: {tone}
LENGTH: {agent.length}

REQUIRED STRUCTURE:
{structure}

RULES:
{rules}
- Stay faithful to the source: do not contradict it and do not add facts about real companies or people.
- Output clean HTML only: <h1>, <h2>, <h3>, <p>, <ul>, <ol>, <li>, <strong>, <em>, <blockquote>.
- No <html>, <head>, <body>, <style> or <script> tags, no markdown, no code fences, no comments before or after.

{ANTI_GENERIC_RULES}"""
    return [{"role": "system", "content": agent.role}, {"role": "user", "content": user}]


_WRAPPER_RE = re.compile(r"</?(html|head|body)[^>]*>", re.I)


def clean_html(text: str) -> str:
    """Strip fences, document wrappers and anything executable."""
    out = strip_code_fences(text)
    out = re.sub(r"<head[^>]*>.*?</head>", "", out, flags=re.I | re.S)
    out = _WRAPPER_RE.sub("", out)
    return strip_active_content(out).strip()


def extract_title(document: str, fallback: str) -> str:
    m = re.search(r"<h1[^>]*>(.*?)</h1>", document, re.I | re.S)
    title = _plain(m.group(1)) if m else ""
    return (title or fallback)[:200]


# English section names the model tends to copy verbatim from a template.
_ENGLISH_HEADINGS = {
    "the challenge", "challenge", "the solution", "solution", "key benefits", "benefits",
    "why now", "why now / proof", "proof", "executive summary", "the context", "context",
    "the problem", "the context / problem", "analysis", "recommended approach", "framework",
    "recommended approach / framework", "implementation considerations", "conclusion",
    "conclusions", "introduction", "key takeaways", "next steps", "call to action", "summary",
    "subject", "preheader", "overview", "key findings",
}


def _is_english(language: str) -> bool:
    lang = (language or "").strip().lower()
    return lang in {"en", "english", "inglés", "ingles"} or lang.startswith(("en-", "english "))


def english_headings(document: str) -> List[str]:
    found = []
    for m in re.finditer(r"<h[1-3][^>]*>(.*?)</h[1-3]>", document, re.I | re.S):
        text = _plain(m.group(1)).strip(" :.-—").lower()
        if text in _ENGLISH_HEADINGS:
            found.append(_plain(m.group(1)))
    return found


_CLOSED_END_RE = re.compile(r"</(p|ul|ol|li|h[1-6]|blockquote|table|div|section|article|footer)>\s*$", re.I)


def looks_truncated(document: str) -> bool:
    """The model stopped mid-document (e.g. "...<li>Descargas de material"): a
    complete HTML document always ends by closing a block element."""
    doc = (document or "").strip()
    return bool(doc) and not _CLOSED_END_RE.search(doc[-200:])


def problems(agent: ContentAgent, document: str, language: str = "Español") -> List[str]:
    """Cheap structural checks — a failed check triggers one retry with feedback."""
    issues = []
    if looks_truncated(document):
        issues.append("the document is cut off at the end: write it complete, closing every section")
    if not _is_english(language):
        copied = english_headings(document)
        if copied:
            issues.append(f"these headings are in English, translate them to {language}: " + ", ".join(copied))
    text = _plain(document)
    if len(text.split()) < 120:
        issues.append("the text is far too short")
    generic = find_generic(document)
    if generic:
        issues.append("it uses generic filler phrases (" + "; ".join(generic) + "): replace each with a "
                      "concrete statement taken from the source, or delete the sentence")
    if not re.search(r"<h1[^>]*>", document, re.I):
        issues.append("there is no <h1> title")
    if len(re.findall(r"<h2[^>]*>", document, re.I)) < agent.min_headings:
        issues.append(f"it needs at least {agent.min_headings} <h2> sections")
    return issues


async def write_document(
    asset_type: str,
    source: str,
    language: str = "Español",
    tone: str = "professional",
    max_attempts: int = 2,
) -> Dict[str, str]:
    """Run the agent for `asset_type`. Returns {"title", "html"}."""
    agent = AGENTS[asset_type]
    tone_text = gemini_service.STYLE_PROMPTS.get(tone, tone)
    messages = build_messages(agent, source, language, tone_text)
    best, best_rank = "", None
    for attempt in range(max_attempts):
        raw = await gemini_service._chat_completion(messages)
        document = clean_html(raw)
        found = problems(agent, document, language)
        # Prefer the attempt with fewer problems; on a tie, the longer one.
        rank = (len(found), -len(_plain(document)))
        if best_rank is None or rank < best_rank:
            best, best_rank = document, rank
        if not found:
            break
        messages = messages + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Rewrite it completely: " + "; ".join(found)
             + ". Follow the REQUIRED STRUCTURE and output only the HTML."},
        ]
    if len(_plain(best).split()) < 40:
        raise ValueError("El modelo no devolvió un documento utilizable.")
    if looks_truncated(best):                  # never save a document that stops mid-sentence
        raise ValueError("El modelo devolvió el documento incompleto (cortado al final). Intenta de nuevo.")
    return {"title": extract_title(best, agent.label), "html": best}


async def write_social_posts(
    source: str,
    platforms: List[str],
    language: str = "Español",
    tone: str = "professional",
) -> List[Dict[str, Any]]:
    """One platform-specific post per platform (each platform has its own rules)."""
    posts = []
    for platform in platforms:
        meta: Dict[str, Any] = gemini_service.SOCIAL_LIMITS.get(platform, {"chars": 1000, "note": ""})
        prompt = f"""You are a B2B social media manager. Write ONE post for {platform.upper()} based on the source.

{source}

OUTPUT LANGUAGE: {language}
TONE: {gemini_service.STYLE_PROMPTS.get(tone, tone)}
PLATFORM RULES: max {meta['chars']} characters. {meta['note']}
LENGTH TARGET: {SOCIAL_TARGETS.get(platform, "under the limit")}.
Start with a hook in the first line and deliver one concrete insight. {POST_CLOSING_RULE}

{ANTI_GENERIC_RULES}

Output ONLY the post text: no labels, no quotes, no commentary."""
        text = strip_code_fences(await gemini_service.remove_generic(strip_code_fences(
            await gemini_service._chat_completion([{"role": "user", "content": prompt}]))))
        if len(text) > meta["chars"]:
            text = text[: meta["chars"] - 1].rstrip() + "…"
        posts.append({"platform": platform, "content": text, "characterCount": len(text)})
    return posts


# ── Rendering for preview / PDF ───────────────────────────────────────────────
def social_posts_html(title: str, raw_json: str) -> str:
    try:
        posts = json.loads(raw_json or "[]")
    except ValueError:
        posts = []
    blocks = "".join(
        f"<h2>{html.escape(str(p.get('platform', '')).capitalize())}</h2>"
        f"<p>{html.escape(str(p.get('content', ''))).replace(chr(10), '<br>')}</p>"
        for p in posts if isinstance(p, dict)
    )
    return f"<h1>{html.escape(title)}</h1>{blocks}"


def infographic_html(title: str, raw_json: str) -> str:
    try:
        data = json.loads(raw_json or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    parts = [f"<h1>{html.escape(str(data.get('title') or title))}</h1>"]
    if data.get("subtitle"):
        parts.append(f"<p><em>{html.escape(str(data['subtitle']))}</em></p>")
    for s in data.get("sections") or []:
        if isinstance(s, dict):
            parts.append(f"<h2>{html.escape(str(s.get('heading', '')))}</h2>")
            if s.get("stat"):
                parts.append(f"<p><strong>{html.escape(str(s['stat']))}</strong></p>")
            if s.get("description"):
                parts.append(f"<p>{html.escape(str(s['description']))}</p>")
    if data.get("keyPoints"):
        parts.append("<ul>" + "".join(f"<li>{html.escape(str(k))}</li>" for k in data["keyPoints"]) + "</ul>")
    if data.get("callToAction"):
        parts.append(f'<p class="cta">{html.escape(str(data["callToAction"]))}</p>')
    return "".join(parts)


ASSET_CSS = """
@page { size: A4; margin: 2cm 2cm 2.2cm;
        @bottom-center { content: counter(page); font-size: 9pt; color: #6b7280; } }
body { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; font-size: 10.5pt;
       line-height: 1.55; color: #111827; }
h1 { font-size: 21pt; line-height: 1.2; color: #312e81; margin: 0 0 .4cm; }
h2 { font-size: 13.5pt; color: #3730a3; margin: .6cm 0 .2cm; }
h3 { font-size: 11.5pt; margin: .4cm 0 .15cm; }
ul, ol { padding-left: 1.2em; } li { margin: .1cm 0; }
blockquote { border-left: 3px solid #c7d2fe; margin-left: 0; padding-left: .4cm; color: #374151; }
.subject, .preheader { color: #4b5563; margin: 0 0 .1cm; }
.cta { background: #eef2ff; border-left: 4px solid #4f46e5; padding: .3cm .4cm; font-weight: bold; }
.meta { font-size: 8.5pt; color: #9ca3af; margin-top: .8cm; border-top: 1px solid #e5e7eb; padding-top: .2cm; }
"""


def asset_document_html(asset: Dict[str, Any]) -> str:
    """Full HTML document for an asset (any type) — used by the PDF download."""
    title = asset.get("title") or "Asset"
    if asset.get("type") == "social_post":
        body = social_posts_html(title, asset.get("content") or "")
    elif asset.get("type") == "infographic":
        body = infographic_html(title, asset.get("content") or "")
    else:
        body = clean_html(asset.get("content") or "")
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{ASSET_CSS}</style></head><body>{body}"
            f'<p class="meta">NoonDalton AI Marketing Suite — borrador generado con IA</p></body></html>')
