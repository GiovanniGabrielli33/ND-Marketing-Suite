"""
LLM service — Google Gemini or NVIDIA NIM (LLM_PROVIDER), both through their
OpenAI-compatible APIs with the same client.

Provides typed helpers for all AI operations in the application:
  - generate_chapters()      → chapter outline from book concept
  - generate_chapter_content() → full chapter body
  - refine_content()         → targeted refinement of existing content
  - generate_social_posts()  → platform-specific social media posts
  - generate_proposal_draft()→ full proposal from template + line items
  - translate_content()      → multilingual translation
  - summarize_for_asset()    → condensed content for one-pagers / whitepapers
  - chat_response()          → AI Marketing Strategist conversational response

NOTE: this module keeps the filename `gemini_service.py` and every public
function signature unchanged on purpose — routers/ and workers/tasks/ import
it by these exact names. Only the underlying provider changed (Gemini → NVIDIA
NIM / Nemotron), migrated 2026-09-22 after the Gemini free-tier daily quota
(20-500 req/day depending on model) proved too restrictive for dev/testing.
NVIDIA NIM free tier: 40 req/min, no daily cap. On 22-oct-2026 the client
provided a company Gemini key and Gemini became the default provider again
(NVIDIA kept as fallback, see app/config.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)

from app.config import settings
from app.services.segments import segment_brief
from app.services.domain_guard import CHAT_SCOPE_RULES
from app.services.quality import (
    ANTI_GENERIC_RULES,
    POST_CLOSING_RULE,
    build_specificity_fix_prompt,
    find_generic,
    is_better_rewrite,
)
from app.services.text_utils import is_placeholder_title, plain_chat_text, strip_active_content, strip_code_fences
from app.services.brand_service import (
    build_brand_instructions,
    build_fix_prompt,
    find_forbidden,
    get_current_brand,
    record_enforcement,
    strip_meta_commentary,
)

logger = logging.getLogger(__name__)

# ── Active provider, resolved once from settings ──────────────────────────────
@dataclass(frozen=True)
class LLMConfig:
    provider: str
    api_key: str
    base_url: str
    model: str
    max_tokens: int
    temperature: float
    top_p: float
    timeout: float
    retries: int
    extra_body: Optional[Dict[str, Any]] = None


def active_llm(s=settings) -> LLMConfig:
    """Settings of the provider in LLM_PROVIDER. Gemini without a key falls back
    to NVIDIA (logged), so a missing key never takes the whole app down."""
    provider = s.llm_provider
    if provider == "gemini" and not s.gemini_api_key:
        logger.warning("LLM_PROVIDER=gemini but GEMINI_API_KEY is empty — using NVIDIA.")
        provider = "nvidia"

    if provider == "gemini":
        extras = {"reasoning_effort": s.gemini_reasoning_effort} if s.gemini_reasoning_effort else None
        return LLMConfig("gemini", s.gemini_api_key, s.gemini_base_url, s.gemini_default_model,
                         s.gemini_max_tokens, s.gemini_temperature, s.gemini_top_p,
                         s.gemini_timeout_seconds, s.gemini_retries, extras)

    # NVIDIA: the reasoning switch is only sent when configured — some hosted
    # models reject it (Nemotron 3.5 Super VL → HTTP 500 with enable_thinking=false).
    extras = (None if s.nvidia_enable_thinking is None
              else {"chat_template_kwargs": {"enable_thinking": s.nvidia_enable_thinking}})
    return LLMConfig("nvidia", s.nvidia_api_key, s.nvidia_base_url, s.nvidia_default_model,
                     s.nvidia_max_tokens, s.nvidia_temperature, s.nvidia_top_p,
                     s.nvidia_timeout_seconds, s.nvidia_retries, extras)


_LLM = active_llm()
logger.info("LLM provider: %s (model=%s)", _LLM.provider, _LLM.model)

_client = AsyncOpenAI(
    api_key=_LLM.api_key,
    base_url=_LLM.base_url,
    timeout=_LLM.timeout,
    max_retries=0,  # retried in _raw_completion (transient errors only, with backoff)
)

# Errors worth retrying: the call may succeed a few seconds later.
_TRANSIENT_ERRORS = (APITimeoutError, APIConnectionError, RateLimitError, InternalServerError)
_RETRY_BACKOFF_SECONDS = (3, 10, 20)

# ── Writing style prompts ─────────────────────────────────────────────────────
STYLE_PROMPTS = {
    "professional":    "Use a professional, authoritative and polished tone: clear and direct, never stiff or bureaucratic.",
    "conversational":  "Use a friendly, approachable, and natural tone.",
    "academic":        "Use rigorous academic language with citations where appropriate.",
    "creative":        "Use vivid, engaging, and imaginative language.",
    "technical":       "Use precise technical language with clear definitions.",
    "persuasive":      "Use compelling, evidence-backed language designed to persuade.",
}

CONTENT_LENGTH = {
    "full":  "Write a comprehensive piece of 2000–4000 words.",
    "long":  "Write a detailed piece of 800–1500 words.",
    "short": "Write a concise piece of 100–280 characters.",
}

SOCIAL_LIMITS = {
    "linkedin":  {"chars": 3000, "note": "Professional tone, include 3–5 relevant hashtags."},
    "twitter":   {"chars": 280,  "note": "Punchy and conversational. One key insight."},
    "facebook":  {"chars": 2000, "note": "Engaging, encourage shares. Friendly tone."},
    "instagram": {"chars": 2200, "note": "Inspiring caption. Include 10–15 relevant hashtags."},
    "tiktok":    {"chars": 300,  "note": "Ultra-short hook. Trendy and energetic."},
    "medium":    {"chars": 5000, "note": "Long-form intro paragraph with a compelling hook."},
}


async def _raw_completion(
    messages: List[Dict[str, str]],
    model_name: Optional[str] = None,
) -> str:
    """Single provider call — no brand logic. Use _chat_completion() instead.

    Transient provider errors (timeout, 429, 5xx, connection) are retried up to
    the provider's `retries` times with backoff; anything else is raised at once.
    """
    llm = _LLM
    attempts = max(0, llm.retries) + 1
    for attempt in range(attempts):
        try:
            response = await _client.chat.completions.create(
                model=model_name or llm.model,
                messages=messages,  # type: ignore[arg-type]  # plain role/content dicts
                temperature=llm.temperature,
                top_p=llm.top_p,
                max_tokens=llm.max_tokens,
                extra_body=llm.extra_body,
            )
            break
        except _TRANSIENT_ERRORS as exc:
            if attempt == attempts - 1:
                raise
            wait = _RETRY_BACKOFF_SECONDS[min(attempt, len(_RETRY_BACKOFF_SECONDS) - 1)]
            logger.warning("LLM call failed (%s), retry %d/%d in %ds",
                           type(exc).__name__, attempt + 1, attempts - 1, wait)
            await asyncio.sleep(wait)
    choice = response.choices[0]
    if choice.finish_reason == "length":
        logger.warning(
            "LLM output truncated at max_tokens=%s (provider=%s, model=%s) — raise *_MAX_TOKENS.",
            llm.max_tokens, llm.provider, model_name or llm.model,
        )
    return (choice.message.content or "").strip()


def _with_system(messages: List[Dict[str, str]], system_text: str) -> List[Dict[str, str]]:
    """Prepend `system_text` as system instruction, merging into an existing
    leading system message (some chat templates accept only one)."""
    msgs = [dict(m) for m in messages]
    if msgs and msgs[0].get("role") == "system":
        msgs[0]["content"] = f"{system_text}\n\n{msgs[0]['content']}"
    else:
        msgs.insert(0, {"role": "system", "content": system_text})
    return msgs


async def _chat_completion(
    messages: List[Dict[str, str]],
    model_name: Optional[str] = None,
) -> str:
    """
    Every LLM call in the app goes through here, so this is where brand
    guidelines (RF-MKT-07) are applied automatically:
      1. inject the active brand's guidelines as a system instruction;
      2. verify the output against the forbidden-word list;
      3. if something slipped through, run ONE corrective rewrite pass.
    """
    brand = get_current_brand()
    if not brand:
        return await _raw_completion(messages, model_name)

    system_text = build_brand_instructions(brand)
    forbidden = brand.get("forbidden") or []
    text = strip_meta_commentary(
        await _raw_completion(_with_system(messages, system_text), model_name), forbidden)

    found = find_forbidden(text, forbidden)
    if not found:
        return text

    logger.info("Brand check: forbidden words %s found — running corrective pass.", found)
    fixed = strip_meta_commentary(await _raw_completion(
        _with_system([{"role": "user", "content": build_fix_prompt(text, found)}], system_text),
        model_name,
    ), forbidden)
    remaining = find_forbidden(fixed, forbidden)
    if remaining:
        logger.warning("Brand check: forbidden words still present after correction: %s", remaining)
    record_enforcement({"found": found, "remaining": remaining})
    # Keep the correction only if it actually improved things and isn't empty.
    return fixed if fixed and len(remaining) < len(found) else text


# The book editor (TipTap StarterKit) has no table support: a <table> is flattened
# into run-together text ("AspectoVentas TradicionalesVentas…"). Ask for lists.
_EDITOR_SAFE_HTML = ("Do NOT use tables (<table>): present comparisons as bullet lists "
                     "(e.g. <li><strong>Aspect:</strong> traditional vs. AI-powered</li>).")

_WRAPPER_TAGS_RE = re.compile(r"</?(html|head|body)[^>]*>", re.I)


def clean_generated_html(text: str) -> str:
    """Strip code fences, document wrappers and anything executable."""
    t = strip_code_fences(text)
    t = re.sub(r"<head[^>]*>.*?</head>", "", t, flags=re.I | re.S)
    return strip_active_content(_WRAPPER_TAGS_RE.sub("", t)).strip()


def _safe_json(text: str) -> Any:
    """Extract and parse JSON from a model response that may include markdown fences."""
    # Remove ```json ... ``` wrappers if present
    cleaned = re.sub(r"```(?:json)?\s*", "", text).strip().rstrip("`").strip()
    return json.loads(cleaned)


async def _generate_text(prompt: str, model_name: Optional[str] = None) -> str:
    """Low-level helper: send a plain text prompt and return the response."""
    return await _chat_completion([{"role": "user", "content": prompt}], model_name)


async def remove_generic(text: str, model_name: Optional[str] = None) -> str:
    """If `text` still has stock filler phrases ("en el mundo actual…"), run ONE corrective
    rewrite. The rewrite is kept only if it removed filler without gutting the text."""
    found = find_generic(text)
    if not found:
        return text
    logger.info("Quality check: generic phrases %s found — running corrective pass.", found)
    fixed = await _chat_completion(
        [{"role": "user", "content": build_specificity_fix_prompt(text, found)}], model_name)
    fixed = strip_code_fences(fixed)
    return fixed if is_better_rewrite(text, fixed, found, find_generic(fixed)) else text


# ─────────────────────────────────────────────────────────────────────────────
# Chapter generation
# ─────────────────────────────────────────────────────────────────────────────
async def generate_chapters(
    title: str,
    description: str,
    keywords: List[str],
    chapter_count: int = 5,
    model_name: Optional[str] = None,
) -> List[Dict[str, str]]:
    """
    Ask the LLM to propose N chapters for a book concept.
    Returns list of { title, description } dicts.
    """
    keywords_str = ", ".join(keywords) if keywords else "none provided"

    prompt = f"""You are an expert content strategist.

Book title: {title}
Book description: {description}
Keywords: {keywords_str}

Generate exactly {chapter_count} chapters for this book.
Respond ONLY with a JSON array. Each element must have exactly two fields:
  "title"       – the chapter title (max 80 characters)
  "description" – a one-paragraph writing prompt for this chapter (100–200 words)

Example format:
[
  {{"title": "Chapter Title", "description": "Write a prompt here..."}},
  ...
]"""

    text = await _chat_completion([{"role": "user", "content": prompt}], model_name)
    return _safe_json(text)


# ─────────────────────────────────────────────────────────────────────────────
# Full chapter content generation
# ─────────────────────────────────────────────────────────────────────────────
# "Capítulo 4", "Chapter 2", "" … — the default title of a chapter added by hand.
# is_placeholder_title (imported from text_utils) is re-exported here: callers
# use gemini_service.is_placeholder_title to detect titles with no real subject.


def split_leading_h1(html: str) -> tuple[Optional[str], str]:
    """Split a leading <h1>…</h1> off the content → (plain title | None, rest)."""
    m = re.match(r"\s*<h1[^>]*>(.*?)</h1>\s*", html or "", re.I | re.S)
    if not m:
        return None, html
    title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1))).strip()
    return (title[:255] or None), html[m.end():]


async def generate_chapter_content(
    book_title: str,
    book_description: str,
    chapter_title: str,
    chapter_description: str,
    content_type: str = "long",
    style: str = "professional",
    model_name: Optional[str] = None,
    outline: Optional[List[str]] = None,
    position: Optional[int] = None,
) -> str:
    """Generate the full HTML body for a chapter.

    `outline` (all chapter titles in order) and `position` (1-based) let the model
    avoid re-covering other chapters — a chapter written in isolation tended to
    repeat the book's fundamentals. When the chapter only has a placeholder title
    ("Capítulo 4") the model picks a complementary subject and returns it as a
    leading <h1>, which the caller turns into the chapter title (split_leading_h1).
    """
    length_instruction = CONTENT_LENGTH.get(content_type, CONTENT_LENGTH["long"])
    style_instruction  = STYLE_PROMPTS.get(style, STYLE_PROMPTS["professional"])
    placeholder = is_placeholder_title(chapter_title)

    outline_block = ""
    if outline:
        lines = "\n".join(f"{i}. {t}" for i, t in enumerate(outline, 1))
        here = f"chapter {position}" if position else "the chapter below"
        outline_block = f"""
Book outline (all chapters, in order):
{lines}

You are writing {here}. Cover ONLY this chapter's subject. Do not re-explain what the other
chapters cover (no second introduction or "fundamentals" section unless this chapter IS that one).
The outline is context for you: do NOT summarize it or recap the previous chapters in the text,
and do not cite chapters by number. At most, mention another chapter's subject in passing
where it genuinely helps the reader.
"""

    if placeholder:
        subject_rule = (
            f'- This chapter has no subject yet (placeholder title "{chapter_title}"). Choose a specific '
            "subject that fits its position in the outline, complements the other chapters and is NOT "
            "covered by any of them.\n"
            "- Start your answer with <h1>the chapter title you chose</h1> (short, specific, no "
            '"Chapter N" prefix), then the content.\n'
            "- Write in the same language as the book title and outline."
        )
    else:
        subject_rule = "- Do NOT repeat the chapter title at the start: begin directly with the first paragraph."

    prompt = f"""You are an expert content writer.

Book: {book_title}
Book context: {book_description}
{outline_block}
Chapter: {chapter_title}
Chapter directive: {chapter_description}

Instructions:
- {length_instruction}
- {style_instruction}
- Format your response as clean HTML using <h2>, <h3>, <p>, <ul>, <ol>, <strong>, <em> tags.
- {_EDITOR_SAFE_HTML}
{subject_rule}
- Do NOT include <html>, <head>, or <body> wrapper tags.
- Do NOT include any preamble or meta-commentary — output the chapter content directly.

{ANTI_GENERIC_RULES}
"""

    raw = await _chat_completion([{"role": "user", "content": prompt}], model_name)
    return clean_generated_html(await remove_generic(raw, model_name))


# ─────────────────────────────────────────────────────────────────────────────
# Content refinement
# ─────────────────────────────────────────────────────────────────────────────
async def refine_content(
    existing_content: str,
    instruction: str,
    model_name: Optional[str] = None,
) -> str:
    """
    Apply a targeted refinement instruction to existing HTML content and return
    the COMPLETE revised chapter (the editor replaces the whole chapter with it).

    Guards (each retried once with feedback to the model):
      * unchanged — on long chapters the model tends to copy the text back
        without applying the instruction (seen 07-oct: 1894 → 1894 words). The
        instruction is therefore repeated AFTER the content, and an unchanged
        answer is rejected; if it is still unchanged the job fails with a clear
        message instead of offering a no-op "proposal".
      * partial — "add an example at the end" sometimes comes back as only the
        new paragraph. Unless the user asked to shorten, a much shorter answer is
        retried; if still partial it is appended to the original, so accepting
        the proposal never loses content.
    """
    prompt = f"""You are an expert editor. Your job is to APPLY the user's instruction to a chapter
of a B2B marketing book and return the revised chapter.

INSTRUCTION FROM THE USER:
{instruction}

ORIGINAL CHAPTER (HTML):
{existing_content}

NOW APPLY THE INSTRUCTION: "{instruction}"
The result MUST visibly reflect the instruction (if it asks to add something, add it; if it asks to
rewrite, rewrite). Returning the original unchanged is a failure.

Output rules:
- Return the COMPLETE revised chapter as HTML, not only the part you changed; the parts the
  instruction does not concern stay as they are.
- Keep the same HTML structure (<h2>, <h3>, <p>, <ul>, <ol>, <strong>, <em>, <blockquote>).
- {_EDITOR_SAFE_HTML}
- Write in the same language as the original chapter.
- No explanations, notes or code fences — output only the revised HTML.
"""
    messages = [{"role": "user", "content": prompt}]
    revised = clean_generated_html(await _chat_completion(messages, model_name))

    for _ in range(1):  # one corrective round
        if _unchanged(existing_content, revised):
            feedback = (f'You returned the chapter UNCHANGED. Apply the instruction now: "{instruction}". '
                        "Return the complete revised chapter as HTML.")
        elif not _wants_shorter(instruction) and _dropped_content(existing_content, revised):
            feedback = ("That is only part of the chapter. Return the COMPLETE chapter with the "
                        "instruction applied — every original section included.")
        else:
            return revised
        logger.warning("refine_content: retrying (%s)", feedback[:40])
        messages += [{"role": "assistant", "content": revised}, {"role": "user", "content": feedback}]
        revised = clean_generated_html(await _chat_completion(messages, model_name))

    if _unchanged(existing_content, revised):
        raise ValueError("La IA devolvió el capítulo sin cambios. Prueba con una instrucción más "
                         "concreta (por ejemplo: 'Agrega al final una sección <h2> con un ejemplo…').")
    if not _wants_shorter(instruction) and _dropped_content(existing_content, revised):
        # Still partial: treat the answer as an addition instead of a replacement.
        return f"{existing_content}\n{revised}" if revised.strip() else existing_content
    return revised


def _unchanged(original: str, revised: str) -> bool:
    """True when the visible text is (practically) identical to the original."""
    a = " ".join(_TAG_RE.sub(" ", original or "").split())
    b = " ".join(_TAG_RE.sub(" ", revised or "").split())
    if a == b:
        return True
    if not a or not b:
        return False
    # Cheap length check first; SequenceMatcher only on near-equal lengths.
    if abs(len(a) - len(b)) > 0.01 * len(a):
        return False
    import difflib
    return difflib.SequenceMatcher(None, a.split(), b.split(), autojunk=False).ratio() > 0.995


_SHORTEN_RE = re.compile(r"shorten|short|summar|condens|reduc|acort|resum|recort|sintetiz|breve|menos palabras", re.I)


def _wants_shorter(instruction: str) -> bool:
    return bool(_SHORTEN_RE.search(instruction or ""))


def _dropped_content(original: str, revised: str) -> bool:
    """True when the revision lost most of the original (partial answer)."""
    orig = _visible_text_len(original)
    return orig >= 300 and _visible_text_len(revised) < 0.6 * orig


# ─────────────────────────────────────────────────────────────────────────────
# Social media posts
# ─────────────────────────────────────────────────────────────────────────────
async def generate_social_posts(
    book_title: str,
    content_summary: str,
    platforms: List[str],
    tone: str = "professional",
    model_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Generate one social post per platform."""
    results = []

    for platform in platforms:
        meta = SOCIAL_LIMITS.get(platform, {"chars": 1000, "note": ""})
        prompt = f"""Write a single social media post for {platform.upper()}.

Book/Content: {book_title}
Summary: {content_summary}
Tone: {tone}
Platform rules: Max {meta['chars']} characters. {meta['note']}
{POST_CLOSING_RULE}

{ANTI_GENERIC_RULES}

Output ONLY the post text. No labels, no quotes, no commentary.
"""
        text = await remove_generic(
            await _chat_completion([{"role": "user", "content": prompt}], model_name), model_name)
        results.append({
            "platform":       platform,
            "content":        text,
            "characterCount": len(text),
        })

    return results


# ─────────────────────────────────────────────────────────────────────────────
# Proposal draft generation
# ─────────────────────────────────────────────────────────────────────────────
async def generate_proposal_draft(
    template_content: str,
    proposal_name: str,
    customer_name: str,
    customer_company: str,
    proposal_date: str,
    line_items: List[Dict[str, Any]],
    subtotal: float,
    discount: float,
    tax_rate: float,
    total: float,
    business_process: str = "",
    model_name: Optional[str] = None,
) -> str:
    """
    Merge the proposal template with business data and generate
    a polished HTML draft, replacing all {{placeholder}} variables.
    """
    items_text = "\n".join(
        f"- {item['name']}: {item['quantity']} × ${item['unitPrice']:.2f} = ${item['subtotal']:.2f}  — {item.get('description','')}"
        for item in line_items
    )

    prompt = f"""You are a professional proposal writer.

TEMPLATE STRUCTURE (fill in all {{{{placeholder}}}} variables):
{template_content}

PROPOSAL DATA:
- Proposal Name: {proposal_name}
- Customer Name: {customer_name}
- Customer Company: {customer_company}
- Date: {proposal_date}
- Business Context: {business_process or 'Not specified'}

LINE ITEMS:
{items_text}

FINANCIAL SUMMARY:
- Subtotal:  ${subtotal:.2f}
- Discount:  ${discount:.2f}
- Tax ({tax_rate}%): ${(subtotal - discount) * tax_rate / 100:.2f}
- TOTAL:     ${total:.2f}

Generate a complete, professional proposal by:
1. Filling in all {{{{placeholder}}}} variables with the appropriate data.
2. Writing compelling, customised text for each section based on the business context.
3. Formatting the output as clean HTML.
4. Including a formatted services table with all line items.

Output ONLY the HTML content. No preamble or commentary.
"""

    return await _chat_completion([{"role": "user", "content": prompt}], model_name)


# ─────────────────────────────────────────────────────────────────────────────
# Translation
# ─────────────────────────────────────────────────────────────────────────────
TRANSLATION_SYSTEM_PROMPT = """You are a senior B2B marketing translator and localization specialist.
You translate marketing and sales content (ebooks, whitepapers, case studies, guides)
written for business decision-makers, so that it reads as if it had been written
natively for a professional audience in the target market."""


async def translate_content(
    content: str,
    target_language: str,
    adapt_cultural_nuances: bool = True,
    model_name: Optional[str] = None,
) -> str:
    """Translate HTML content to the target language for international B2B markets (RF-MKT-09)."""
    if adapt_cultural_nuances:
        localization_rules = f"""- Localize for B2B readers in {target_language}-speaking markets: replace idioms,
  sayings and culture-specific references with natural local equivalents that carry the same meaning.
- NEVER translate an idiom or figurative expression word for word. If a native speaker would not
  say it, use the idiomatic equivalent (e.g. Spanish "remar contra la corriente" -> English
  "swimming upstream" / "fighting an uphill battle", not "rowing against the current").
- Adapt examples, number formats, dates and units to local conventions where it does not change the facts.
- Keep currency amounts as in the source (do not convert values); only adapt their formatting."""
    else:
        localization_rules = """- Translate faithfully, keeping the original phrasing, examples and references as close as possible."""

    prompt = f"""Translate the following HTML content to {target_language}.

Message & tone:
- Preserve the original message, arguments, value proposition and call-to-action. Do not add, remove or soften claims.
- Use a professional, corporate register appropriate for business decision-makers (no slang, no overly casual tone).
- Use the standard B2B / industry terminology of the target market. Keep widely used English business terms
  (e.g. ROI, SaaS, KPI, lead, pipeline) when that is how professionals in the target market actually say them.

Localization:
{localization_rules}

Do NOT translate:
- Brand, company and product names, trademarks, people's names, URLs, email addresses and code.

Format:
- Preserve all HTML tags, attributes and structure exactly; only translate the text content.
- Output ONLY the translated HTML. No commentary, no markdown code fences.

CONTENT:
{content}
"""

    result = await _chat_completion(
        [
            {"role": "system", "content": TRANSLATION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        model_name,
    )
    return _strip_code_fences(result)


async def translate_title(
    title: str,
    target_language: str,
    model_name: Optional[str] = None,
) -> str:
    """Translate a short plain-text title (chapter/book) for B2B audiences. Returns one line."""
    prompt = f"""Translate this B2B marketing title to {target_language}.
Keep brand/product names and business terms like ROI, KPI, SaaS, lead, pipeline as they are.
Adapt number and currency formatting to local conventions without converting amounts.
Output ONLY the translated title on a single line: no quotes, no explanations, no markdown.

TITLE: {title}"""
    result = await _chat_completion(
        [
            {"role": "system", "content": TRANSLATION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        model_name,
    )
    return _clean_single_line(result, fallback=title)


def _clean_single_line(text: str, fallback: str) -> str:
    """First line of an LLM answer, without quotes/markdown/'Title:' prefix."""
    lines = _strip_code_fences(text).splitlines() if text and text.strip() else []
    line = lines[0] if lines else ""
    line = line.strip().strip('"').strip("'").strip("*").strip()
    if line.lower().startswith("title:"):
        line = line[6:].strip()
    return line or fallback


def _strip_code_fences(text: str) -> str:
    """Remove a ```html ... ``` wrapper if the model added one despite instructions."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Personalization by buyer segment (RF-MKT-02)
# ─────────────────────────────────────────────────────────────────────────────
_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"<h[1-6]\b", re.IGNORECASE)


def _visible_text_len(html: str) -> int:
    """Length of the human-visible text of an HTML fragment (tags removed, whitespace collapsed)."""
    return len(" ".join(_TAG_RE.sub(" ", html or "").split()))


def _looks_incomplete(source: str, adapted: str) -> bool:
    """
    Guard against truncated or lazy LLM output on an adaptation.
    A variant must keep the source's structure and roughly its length; if the model hit
    max_tokens, or dropped sections/headings, the result is unusable and must not be saved.
    """
    if not adapted.strip():
        return True
    src_len = _visible_text_len(source)
    if src_len >= 300 and _visible_text_len(adapted) < 0.6 * src_len:
        return True
    return len(_HEADING_RE.findall(adapted)) < len(_HEADING_RE.findall(source))


# Elements that must survive an adaptation EXACTLY (they are facts, not wording):
# quotes attributed to a real person, URLs, e-mail addresses and dd/mm/yyyy dates.
_ATTRIBUTED_QUOTE_RE = re.compile(
    # "Como dice Max Kreimermann, Product Owner ...: “...”" -> the speaker must be NAMED (capitalised word right
    # after the verb), so "un mensaje que dice: “Vi que tu equipo...”" (a sample message) is not protected.
    r"(?i:dice|dijo|afirma|afirm\u00f3|comenta|coment\u00f3|says|said|according to)\s+[A-Z\u00c1\u00c9\u00cd\u00d3\u00da\u00d1]"
    r"[^\u201c\"\u00ab<>]{0,90}[:,]\s*[\u201c\"\u00ab]([^\u201d\"\u00bb]{10,400})[\u201d\"\u00bb]",
)
_LINK_RE = re.compile(r"https?://[^\s<>\"')]+|www\.[^\s<>\"')]+|[\w.+-]+@[\w-]+\.[\w.-]+")
_DATE_RE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b")


def _protected_elements(text: str) -> List[str]:
    flat = " ".join(_TAG_RE.sub(" ", text or "").split())
    found = [m.group(1).strip() for m in _ATTRIBUTED_QUOTE_RE.finditer(flat)]
    found += [m.group(0).rstrip(".,;:") for m in _LINK_RE.finditer(flat)]
    found += _DATE_RE.findall(flat)
    return found


def _missing_protected(source: str, adapted: str) -> List[str]:
    """Protected elements of the source that are missing or were reworded in the adapted text."""
    flat = " ".join(_TAG_RE.sub(" ", adapted or "").split())
    return [item for item in dict.fromkeys(_protected_elements(source)) if item not in flat]


MAX_PERSONALIZATION_ATTEMPTS = 3
MIN_CHANGED_RATIO = 0.30            # at least 30% of the source sentences must differ in a variant
MIN_SENTENCES_FOR_DEPTH_CHECK = 8   # very short texts are not judged on depth


def _split_sentences(html: str) -> List[str]:
    text = " ".join(_TAG_RE.sub(" ", html or "").split())
    return [s.strip() for s in re.split(r"(?<=[.!?\u2026])\s+", text) if len(s.strip()) >= 20]


def _changed_ratio(source: str, adapted: str) -> float:
    """Share (0-1) of the source's sentences that do NOT appear verbatim in the adapted text."""
    src = _split_sentences(source)
    if not src:
        return 1.0
    adp = set(_split_sentences(adapted))
    return 1 - sum(1 for sentence in src if sentence in adp) / len(src)


def _too_shallow(source: str, adapted: str) -> bool:
    """True when a variant is practically the source again (e.g. only one example was swapped)."""
    if len(_split_sentences(source)) < MIN_SENTENCES_FOR_DEPTH_CHECK:
        return False
    return _changed_ratio(source, adapted) < MIN_CHANGED_RATIO


PERSONALIZATION_SYSTEM_PROMPT = """You are a senior B2B content strategist. You adapt EXISTING marketing
content (ebooks, whitepapers, guides, case studies) to specific buyer segments, producing a variant of
the same piece — never a new piece written from scratch."""


async def personalize_content(
    content: str,
    segment: Dict[str, Any],
    model_name: Optional[str] = None,
) -> str:
    """
    Adapt existing HTML content to a buyer segment (industry / company size / role).

    The result is validated: it must be complete (not truncated, same structure) and the
    adaptation must be visible (not just one swapped example). Up to MAX_PERSONALIZATION_ATTEMPTS
    calls are made, each retry telling the model what was wrong with the previous attempt.
    """
    prompt = f"""Adapt the following HTML content for this target segment:
{segment_brief(segment)}

GOAL: a reader from this segment must feel the piece was written for THEM. It is still a VARIANT of the
same piece (same sections, same argument, same facts) — NOT a rewrite from scratch — but the adaptation
must be clearly visible throughout the whole text, not limited to a single example.

Keep unchanged:
- The structure: same sections and headings in the same order, same lists and HTML layout.
- The core message and the intent of the call-to-action.
- Real facts about the company and its results: figures, dates, brand/product/people names, URLs and e-mails.
- Quotes attributed to a real person: copy them WORD FOR WORD.
- Passages that tell the company's own real story (its results, customers, dates, metrics and what they
  mean): keep the same facts, the same actors and the same metric definitions. Do not reframe them for
  the segment, and never add definitions, thresholds, product features, approvals or customers that the
  source does not state.
- The language of the source text (do NOT translate it) and roughly the same length (within ±15%).
- Write correct, natural prose in the source language: proofread it, no typos or foreign-word slips.

Adapt, in EVERY section where it applies. Aim to rewrite at least 40% of the sentences, and make sure every
paragraph that is not a real-company passage or an attributed quote shows at least one segment-specific
change. Each dimension listed above must be clearly visible somewhere in the text (industry vocabulary,
the role's priorities, and the company-size context), not just one of them:
1. Opening hook and framing -> start from the situation this reader lives in.
2. Examples, scenarios, analogies and illustrative cases -> replace them with equivalent ones from the
   target industry. Keep their narrative role and illustrative numbers, but make every detail plausible
   for the segment (do not keep fields, terms or situations that belong to another sector).
3. The reader's role -> speak to them directly and make them the protagonist. Where the source lists
   several stakeholders, give the target role the central place: what they care about, their objections,
   how they judge value, their KPIs (e.g. CFO: cost, ROI, payback, risk; CMO: pipeline, CAC, brand;
   CEO: growth and competitive advantage; commercial manager: sales, conversion, ticket size, team
   productivity; IT/operations: implementation, integration, security).
4. Company size -> references to scale, budget, team, timelines and the buying process.
5. Vocabulary, tone and the wording of the CTA and the closing -> what resonates with this persona.

Only adapt the dimensions listed above; leave the others as in the source.
Do not invent statistics, customers, quotes or results: illustrative examples must stay clearly
hypothetical, may be rescaled to be plausible for the company size, and must remain internally consistent
(e.g. volumes, rates and costs that make arithmetic sense). Real data from the source stays as is.
Preserve all HTML tags. Output ONLY the adapted HTML: no commentary, no markdown code fences.

CONTENT:
{content}
"""
    nudge = ""
    best: Optional[str] = None          # most-adapted COMPLETE output so far
    best_ratio = -1.0
    last_problem = "incomplete"

    for attempt in range(1, MAX_PERSONALIZATION_ATTEMPTS + 1):
        result = await _chat_completion(
            [
                {"role": "system", "content": PERSONALIZATION_SYSTEM_PROMPT},
                {"role": "user", "content": prompt + nudge},
            ],
            model_name,
        )
        adapted = _strip_code_fences(result)

        if _looks_incomplete(content, adapted):
            last_problem = "incomplete"
            logger.warning(
                "Personalization output looks incomplete (attempt %d/%d): source=%d chars, adapted=%d chars",
                attempt, MAX_PERSONALIZATION_ATTEMPTS, _visible_text_len(content), _visible_text_len(adapted),
            )
            nudge = (
                "\n\nIMPORTANT: your previous attempt was cut off or lost sections. "
                "Output the COMPLETE adapted content, every section, in the same structure."
            )
            continue

        missing = _missing_protected(content, adapted)
        if missing:
            last_problem = "altered"
            logger.warning("Personalization altered protected elements (attempt %d/%d): %s",
                           attempt, MAX_PERSONALIZATION_ATTEMPTS, missing)
            nudge = (
                "\n\nIMPORTANT: your previous attempt changed elements that must stay EXACTLY as in the source. "
                "Copy these word for word: " + " | ".join(f"\"{m}\"" for m in missing[:6]) + ". "
                "Keep adapting everything else to the segment."
            )
            continue

        ratio = _changed_ratio(content, adapted)
        if ratio > best_ratio:
            best, best_ratio = adapted, ratio
        if not _too_shallow(content, adapted):
            return adapted

        last_problem = "shallow"
        logger.warning(
            "Personalization too shallow (attempt %d/%d): only %.0f%% of the sentences changed",
            attempt, MAX_PERSONALIZATION_ATTEMPTS, ratio * 100,
        )
        nudge = (
            f"\n\nIMPORTANT: your previous attempt changed only {ratio * 100:.0f}% of the sentences, so a "
            "reader from this segment would not notice enough difference. Redo the adaptation much more deeply, "
            "in every section, following points 1-5. Each of these must be clearly visible in the text:\n"
            f"{segment_brief(segment)}\n"
            "Keep real-company facts and attributed quotes exactly as in the source."
        )

    if best is not None:
        logger.warning("Personalization stayed shallow after %d attempts (%.0f%% changed); returning the best one.",
                       MAX_PERSONALIZATION_ATTEMPTS, best_ratio * 100)
        return best
    if last_problem == "altered":
        raise ValueError(
            "La variante alteró citas, enlaces o fechas del texto original y se descartó para no falsear datos. "
            "Vuelve a intentarlo."
        )
    raise ValueError(
        "La variante salió incompleta (el modelo cortó la respuesta o perdió secciones). "
        "Vuelve a intentarlo o personaliza capítulo por capítulo."
    )


async def personalize_title(
    title: str,
    segment: Dict[str, Any],
    model_name: Optional[str] = None,
) -> str:
    """Adapt a chapter title to a buyer segment. Same language, same core promise. Returns one line."""
    prompt = f"""Adapt this B2B content title so it speaks directly to the segment below.
Keep it close to the original: same language, same core promise, similar length.
Keep brand/product names and terms like ROI, KPI, SaaS, lead, pipeline as they are.
Output ONLY the adapted title on a single line: no quotes, no explanations, no markdown.

SEGMENT:
{segment_brief(segment)}

TITLE: {title}"""
    result = await _chat_completion(
        [
            {"role": "system", "content": PERSONALIZATION_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        model_name,
    )
    return _clean_single_line(result, fallback=title)


# ─────────────────────────────────────────────────────────────────────────────
# AI Marketing Chat
# ─────────────────────────────────────────────────────────────────────────────
CHAT_FORMAT_RULES = """FORMAT — your answer appears as plain text in a chat bubble, not as a rendered page:
- No markdown: no #, **, tables or code blocks.
- Short paragraphs separated by a blank line (2 to 4 in total); for a list, one item per line starting with "- "."""

SYSTEM_PROMPT = """You are an expert AI Marketing Strategist for NoonDalton AI Marketing Suite.
Your role is to help marketing managers and content creators with:
- Content strategy and planning
- Marketing performance analysis
- Publishing schedule optimisation
- Audience targeting and engagement
- B2B proposal best practices

Be concise, actionable, and data-driven in your responses.
When referencing specific content or proposals from the context provided, use them to give personalised advice.

""" + CHAT_SCOPE_RULES + "\n\n" + ANTI_GENERIC_RULES + "\n\n" + CHAT_FORMAT_RULES


async def chat_response(
    message: str,
    history: List[Dict[str, str]],
    context: Optional[Dict[str, Any]] = None,
    model_name: Optional[str] = None,
) -> str:
    """Generate a conversational AI marketing strategist response."""
    context_block = ""
    if context:
        context_block = f"\n\nCONTEXT:\n{json.dumps(context, indent=2)}"

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": f"{SYSTEM_PROMPT}{context_block}"}
    ]
    # history entries already use OpenAI-compatible roles ("user" / "assistant")
    messages.extend({"role": msg["role"], "content": msg["content"]} for msg in history)
    messages.append({"role": "user", "content": message})

    return plain_chat_text(await _chat_completion(messages, model_name))
