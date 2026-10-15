"""
Buyer-segment helpers for content personalization (RF-MKT-02).

A segment is a plain dict with up to three dimensions — the ones the
requirement names explicitly:
  industry     — e.g. "Fintech", "Minería"
  companySize  — "small" | "medium" | "enterprise"
  role         — buyer persona's job title, e.g. "CFO"

Pure functions only (no I/O) so the router, the Celery task and the tests can
all share them.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

COMPANY_SIZES: Dict[str, Dict[str, str]] = {
    "small": {
        "label": "Pyme",
        "prompt": "small business (1–49 employees): tight budget and small team, "
                  "decision-makers wear many hats, value quick wins and simple implementation",
    },
    "medium": {
        "label": "Mediana empresa",
        "prompt": "mid-sized company (50–249 employees): growing teams that need scalable "
                  "processes, moderate budget with a formal approval step",
    },
    "enterprise": {
        "label": "Gran empresa",
        "prompt": "large enterprise (250+ employees): multi-stakeholder buying committees, "
                  "compliance, security and integration concerns, larger budgets and longer cycles",
    },
}


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def normalize_segment(segment: Mapping[str, Any]) -> Dict[str, Optional[str]]:
    """Trim whitespace, drop empty values and unknown company sizes."""
    size = _clean(segment.get("companySize"))
    return {
        "industry": _clean(segment.get("industry")),
        "companySize": size if size in COMPANY_SIZES else None,
        "role": _clean(segment.get("role")),
    }


def segment_label(segment: Mapping[str, Any]) -> str:
    """Human label shown in the UI, e.g. 'Fintech · Gran empresa · CFO'."""
    seg = normalize_segment(segment)
    parts = [
        seg["industry"],
        COMPANY_SIZES[seg["companySize"]]["label"] if seg["companySize"] else None,
        seg["role"],
    ]
    return " · ".join(p for p in parts if p)


def segment_key(segment: Mapping[str, Any]) -> str:
    """Case-insensitive identity of a segment: same key → same variant (replaced, not duplicated)."""
    seg = normalize_segment(segment)
    return "|".join((seg[k] or "").lower() for k in ("industry", "companySize", "role"))


def is_empty_segment(segment: Mapping[str, Any]) -> bool:
    return not any(normalize_segment(segment).values())


def segment_brief(segment: Mapping[str, Any]) -> str:
    """Bullet list describing the segment for the LLM prompt (only the dimensions that are set)."""
    seg = normalize_segment(segment)
    lines = []
    if seg["industry"]:
        lines.append(f"- Industry: {seg['industry']}")
    if seg["companySize"]:
        lines.append(f"- Company size: {COMPANY_SIZES[seg['companySize']]['prompt']}")
    if seg["role"]:
        lines.append(f"- Buyer persona (the reader's role): {seg['role']}")
    return "\n".join(lines)
