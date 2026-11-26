"""Content analysis router — SEO evaluation (RF-MKT-06), AI-detection, plagiarism check."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.seo import SeoAnalyzeRequest, SeoReport
from app.services import gemini_service, seo
from app.services.domain_guard import require_in_scope

router = APIRouter(prefix="/analysis", tags=["Content Analysis"])


class ContentAnalysisRequest(BaseModel):
    content:    str = Field(..., max_length=200_000)
    bookId:     Optional[str] = None
    chapterId:  Optional[str] = None
    language:   str = "es"


# ── SEO evaluation (RF-MKT-06) ────────────────────────────────────────────────
@router.post("/seo", response_model=SeoReport)
async def analyse_seo(
    body: SeoAnalyzeRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Score 0–100 and checklist (keyword density, length, meta description,
    headings, readability…) with a suggestion per failed check. Deterministic:
    no LLM call, the same content always gets the same score."""
    return seo.analyze(
        body.content, title=body.title, keyword=body.focusKeyword,
        meta_description=body.metaDescription, slug=body.slug,
        language=body.language, content_type=body.contentType,
    )


# ── AI Detection ──────────────────────────────────────────────────────────────
@router.post("/ai-detection")
async def ai_detection(
    body: ContentAnalysisRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Estimate the probability that content was AI-generated.
    Uses heuristic analysis via Gemini (not a dedicated detector model).
    Returns: score 0-100, indicators, suggestions to humanise.
    """
    await require_in_scope(body.content)
    prompt = (
        "You are an AI content detection expert. Analyse the following text and estimate:\n"
        "1. AI probability score (0-100, where 100 = definitely AI-generated)\n"
        "2. Key indicators that suggest AI or human authorship\n"
        "3. Specific suggestions to make the text sound more human\n\n"
        f"Text to analyse:\n{body.content[:4000]}\n\n"
        'Return JSON: {"score": 0-100, "verdict": "...", '
        '"indicators": ["..."], "suggestions": ["..."]}'
    )
    raw = await gemini_service._generate_text(prompt)
    result = gemini_service._safe_json(raw)
    return result if isinstance(result, dict) else {"score": 0, "verdict": "analysis_failed", "indicators": [], "suggestions": []}


# ── Plagiarism Check ──────────────────────────────────────────────────────────
@router.post("/plagiarism")
async def plagiarism_check(
    body: ContentAnalysisRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Lightweight originality analysis using Gemini.
    Note: This is NOT a full web plagiarism check — it analyses structural
    patterns and common phrases that may indicate derivative content.
    Returns: originality_score, flagged_phrases, recommendations.
    """
    await require_in_scope(body.content)
    prompt = (
        "You are a content originality expert. Analyse the following text for:\n"
        "1. Originality score (0-100, where 100 = fully original)\n"
        "2. Any phrases that sound generic, clichéd, or potentially derivative\n"
        "3. Recommendations to improve originality\n\n"
        f"Text:\n{body.content[:4000]}\n\n"
        'Return JSON: {"originality_score": 0-100, "verdict": "...", '
        '"flagged_phrases": ["..."], "recommendations": ["..."]}'
    )
    raw = await gemini_service._generate_text(prompt)
    result = gemini_service._safe_json(raw)
    return result if isinstance(result, dict) else {
        "originality_score": 75, "verdict": "analysis_inconclusive",
        "flagged_phrases": [], "recommendations": [],
    }
