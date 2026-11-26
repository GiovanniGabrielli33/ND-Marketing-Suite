"""Settings router — per-org configuration (CRM, LLM model, social)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional

from app.dependencies.auth import CurrentUser, get_current_user
from app.services import gemini_service
from app.services.domain_guard import require_in_scope
from app.services.brand_service import (
    brand_context,
    build_brand_instructions,
    find_forbidden,
    get_enforcement_events,
    load_brand,
    normalize_brand,
)
from app.services.firestore_service import settings_repo

router = APIRouter(prefix="/settings", tags=["Settings"])


class BrandGuidelines(BaseModel):
    """RF-MKT-07 — brand guidelines applied automatically by every AI agent."""
    enabled:        bool      = True
    tone:           str       = Field("", max_length=500)
    style:          str       = Field("", max_length=1000)
    language:       str       = Field("es", max_length=5)
    allowedWords:   List[str] = Field(default_factory=list, max_length=50)
    forbiddenWords: List[str] = Field(default_factory=list, max_length=50)


class SettingsUpdate(BaseModel):
    llm:                Optional[Dict[str, Any]] = None
    crm:                Optional[Dict[str, Any]] = None
    socialConnections:  Optional[List[str]] = None
    brand:              Optional[BrandGuidelines] = None


class BrandPreviewRequest(BaseModel):
    prompt: str = Field("", max_length=1000)
    # Test unsaved values from the form; falls back to the saved guidelines.
    brand:  Optional[BrandGuidelines] = None


DEFAULT_PREVIEW_PROMPT = (
    "Escribe un párrafo corto para redes sociales presentando la marca y sus productos."
)


MASK = "•"


def mask_secrets(doc: Dict[str, Any]) -> Dict[str, Any]:
    """The CRM API key never leaves the server: the UI gets "••••••••abcd"."""
    crm = doc.get("crm")
    if isinstance(crm, dict) and crm.get("apiKey"):
        key = str(crm["apiKey"])
        doc = {**doc, "crm": {**crm, "apiKey": MASK * 8 + key[-4:] if len(key) > 8 else MASK * 8}}
    return doc


def _is_masked(key: str) -> bool:
    return key.startswith(MASK)


@router.get("")
async def get_settings(user: CurrentUser = Depends(get_current_user)):
    """Return the current org settings (keyed by user.sub), secrets masked."""
    return mask_secrets(await settings_repo.get_by_user(user.sub))


@router.put("")
async def update_settings(
    body: SettingsUpdate,
    user: CurrentUser = Depends(get_current_user),
):
    """Upsert org settings."""
    existing = await settings_repo.get(user.sub)
    payload = body.model_dump(exclude_none=True)
    payload["userId"] = user.sub

    # The form sends back the masked key it received: keep the stored one.
    crm = payload.get("crm")
    if isinstance(crm, dict) and isinstance(crm.get("apiKey"), str) and _is_masked(crm["apiKey"]):
        crm["apiKey"] = ((existing or {}).get("crm") or {}).get("apiKey", "")

    if existing:
        saved = await settings_repo.update(user.sub, payload)
    else:
        saved = await settings_repo.create(payload, doc_id=user.sub)
    return mask_secrets(saved)


@router.post("/brand/preview")
async def preview_brand_guidelines(
    body: BrandPreviewRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Generate a short sample with the guidelines applied, and report what the
    automatic check found. Lets you verify RF-MKT-07 without generating a book.
    """
    brand = normalize_brand(body.brand.model_dump()) if body.brand else await load_brand(user.sub)
    if not brand:
        raise HTTPException(
            status_code=400,
            detail="Configura y activa al menos un lineamiento de marca antes de probar.",
        )

    await require_in_scope(body.prompt)            # a custom preview prompt is free text too
    prompt = (body.prompt or "").strip() or DEFAULT_PREVIEW_PROMPT
    with brand_context(brand):
        text = await gemini_service._generate_text(
            f"{prompt}\n\nOutput plain text only (about 120 words), no headings, no preamble."
        )
        events = get_enforcement_events()

    still = find_forbidden(text, brand.get("forbidden") or [])
    return {
        "text": text,
        "forbiddenFound": still,
        # Only what the corrective pass actually removed (never both "contains X"
        # and "X corrected" for the same word).
        "autoCorrected": sorted({w for e in events for w in e.get("found", [])} - set(still)),
        "appliedGuidelines": build_brand_instructions(brand),
    }
