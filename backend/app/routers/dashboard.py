"""
Dashboard router — one call with everything the Marketing home page shows.

  GET /dashboard/summary

Books (with chapters, translations and segment variants), AI content by type,
campaigns (status, milestone progress, upcoming / overdue milestones), brand
guidelines status and a merged "recent activity" feed. Everything is scoped to
the current user. Queries use equality filters only (no composite indexes) and
sorting happens in Python; collections are capped so the page stays fast.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends

from app.dependencies.auth import CurrentUser, get_current_user
from app.services.brand_service import load_brand
from app.services.firestore_service import assets_repo, books_repo, campaigns_repo

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

MAX_DOCS = 200            # per collection
MAX_BOOKS_WITH_CHAPTERS = 50
UPCOMING_DAYS = 14
TZ = ZoneInfo("America/Santiago")

ASSET_LABEL = {
    "article": "Artículo", "newsletter": "Newsletter", "one_pager": "One-Pager",
    "whitepaper": "Whitepaper", "social_post": "Social Posts", "infographic": "Infografía",
}


def _ts(value: Any) -> datetime:
    """Firestore timestamp / ISO string / None → aware datetime (for sorting)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.min.replace(tzinfo=timezone.utc)


def _iso(value: Any) -> Optional[str]:
    dt = _ts(value)
    return None if dt.year == 1 else dt.isoformat()


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


async def _chapters_by_book(books: List[dict]) -> Dict[str, List[dict]]:
    recent = sorted(books, key=lambda b: _ts(b.get("updatedAt")), reverse=True)[:MAX_BOOKS_WITH_CHAPTERS]
    results = await asyncio.gather(
        *(books_repo.get_chapters(b["id"]) for b in recent), return_exceptions=True
    )
    return {b["id"]: (r if isinstance(r, list) else []) for b, r in zip(recent, results)}


def _book_stats(books: List[dict], chapters: Dict[str, List[dict]]) -> dict:
    by_status: Dict[str, int] = {}
    originals = translations = variants = 0
    languages, segments = set(), set()
    for b in books:
        by_status[b.get("status") or "draft"] = by_status.get(b.get("status") or "draft", 0) + 1
        for ch in chapters.get(b["id"], []):
            if ch.get("segmentLabel"):
                variants += 1
                segments.add(ch["segmentLabel"])
            elif ch.get("sourceChapterId") and ch.get("language"):
                translations += 1
                languages.add(ch["language"])
            else:
                originals += 1
    return {
        "total": len(books),
        "byStatus": by_status,
        "chapters": originals,
        "translatedChapters": translations,
        "segmentVariants": variants,
        "languages": sorted(languages),
        "segments": len(segments),
    }


def _asset_stats(assets: List[dict]) -> dict:
    by_type: Dict[str, int] = {}
    for a in assets:
        by_type[a.get("type") or "other"] = by_type.get(a.get("type") or "other", 0) + 1
    return {
        "total": len(assets),
        "ready": sum(1 for a in assets if a.get("status") == "ready"),
        "inProgress": sum(1 for a in assets if a.get("status") in ("pending", "generating")),
        "failed": sum(1 for a in assets if a.get("status") == "error"),
        "byType": [{"type": k, "label": ASSET_LABEL.get(k, k), "count": v}
                   for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])],
    }


def _campaign_stats(campaigns: List[dict], today: date) -> dict:
    by_status: Dict[str, int] = {}
    done = total = 0
    upcoming, overdue = [], []
    horizon = today + timedelta(days=UPCOMING_DAYS)
    for c in campaigns:
        status = c.get("status") or "draft"
        by_status[status] = by_status.get(status, 0) + 1
        for m in c.get("milestones") or []:
            total += 1
            if m.get("done"):
                done += 1
                continue
            due = _as_date(m.get("dueDate"))
            if not due or status in ("completed", "cancelled"):
                continue
            entry = {"campaignId": c.get("id"), "campaign": c.get("name"),
                     "milestone": m.get("title"), "dueDate": due.isoformat(),
                     "daysLeft": (due - today).days}
            if due < today:
                overdue.append(entry)
            elif due <= horizon:
                upcoming.append(entry)
    return {
        "total": len(campaigns),
        "active": by_status.get("active", 0),
        "byStatus": by_status,
        "milestonesDone": done,
        "milestonesTotal": total,
        "upcomingMilestones": sorted(upcoming, key=lambda e: e["dueDate"])[:8],
        "overdueMilestones": sorted(overdue, key=lambda e: e["dueDate"])[:8],
        "items": sum(len(c.get("items") or []) for c in campaigns),
    }


def _activity(books: List[dict], assets: List[dict], campaigns: List[dict]) -> List[dict]:
    feed = (
        [{"kind": "book", "title": b.get("title"), "status": b.get("status"),
          "at": b.get("updatedAt"), "link": f"/books/{b['id']}/editor"} for b in books]
        + [{"kind": "asset", "subtype": a.get("type"), "label": ASSET_LABEL.get(a.get("type") or "", "Contenido"),
            "title": a.get("title"), "status": a.get("status"),
            "at": a.get("updatedAt") or a.get("createdAt"), "link": f"/assets?open={a['id']}"} for a in assets]
        + [{"kind": "campaign", "title": c.get("name"), "status": c.get("status"),
            "at": c.get("updatedAt"), "link": f"/campaigns/{c['id']}"} for c in campaigns]
    )
    feed = [e for e in feed if e.get("title")]
    feed.sort(key=lambda e: _ts(e["at"]), reverse=True)
    return [{**e, "at": _iso(e["at"])} for e in feed[:8]]


@router.get("/summary")
async def dashboard_summary(user: CurrentUser = Depends(get_current_user)):
    owner = [("userId", "==", user.sub)]
    books, assets, campaigns, brand = await asyncio.gather(
        books_repo.list(filters=owner, limit=MAX_DOCS),
        assets_repo.list(filters=owner, limit=MAX_DOCS),
        campaigns_repo.list(filters=owner, limit=MAX_DOCS),
        load_brand(user.sub),
    )
    books = [b for b in books if b.get("id")]
    assets = [a for a in assets if a.get("id")]
    campaigns = [c for c in campaigns if c.get("id")]
    chapters = await _chapters_by_book(books)
    today = datetime.now(TZ).date()

    return {
        "books": _book_stats(books, chapters),
        "content": _asset_stats(assets),
        "campaigns": _campaign_stats(campaigns, today),
        "brand": {
            "active": bool(brand),
            "forbiddenCount": len((brand or {}).get("forbidden") or []),
            "allowedCount": len((brand or {}).get("allowed") or []),
        },
        "recentActivity": _activity(books, assets, campaigns),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }
