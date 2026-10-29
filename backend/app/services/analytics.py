"""Content analytics (RF-MKT-11): performance of published content.

Pure functions (no FastAPI, no Firestore) so the rules are easy to test:

  * snapshots   — add / remove a snapshot of a publication, pick the current one;
  * aggregation — totals, rates, groups by channel and campaign, timeline, ranking;
  * CSV import  — header aliases (es / en, as exported by LinkedIn, Meta, X or an
                  email tool), number and date parsing, matching rows by id or URL;
  * campaigns   — which campaign objectives (RF-MKT-12) can be tracked from the
                  analytics, e.g. an objective "Leads calificados" sums the leads.

Storage (in each publication document, see routers/analytics.py):

    metricsHistory: [snapshot, …]     oldest → newest by measuredAt, capped
    metrics:        snapshot | None   the newest one (copied for fast reads)

Definitions used everywhere:

    interactions     = clicks + likes + comments + shares
    engagementRate   = interactions / impressions
    clickThroughRate = clicks / impressions
    leadRate         = leads / clicks
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.schemas.analytics import INTERACTION_FIELDS, MAX_SNAPSHOTS, METRIC_FIELDS, METRIC_LABELS

TZ = ZoneInfo("America/Santiago")

CHANNEL_LABEL = {
    "linkedin": "LinkedIn", "x": "X (Twitter)", "facebook": "Facebook",
    "instagram": "Instagram", "blog": "Blog", "email": "Email",
}
_MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

# ── Dates ─────────────────────────────────────────────────────────────────────
def as_utc(value: Any) -> Optional[datetime]:
    """Firestore timestamp / ISO string / None → aware UTC datetime (or None)."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _local_date(value: Any) -> Optional[date]:
    dt = as_utc(value)
    return dt.astimezone(TZ).date() if dt else None


# ── Snapshots ─────────────────────────────────────────────────────────────────
def interactions(values: Dict[str, Any]) -> int:
    return sum(int(values.get(f) or 0) for f in INTERACTION_FIELDS)


def _ratio(num: float, den: float) -> Optional[float]:
    return round(num / den, 4) if den else None


def rates(values: Dict[str, Any]) -> Dict[str, Optional[float]]:
    impressions = int(values.get("impressions") or 0)
    clicks = int(values.get("clicks") or 0)
    inter = values["interactions"] if "interactions" in values else interactions(values)
    return {
        "engagementRate":   _ratio(inter, impressions),
        "clickThroughRate": _ratio(clicks, impressions),
        "leadRate":         _ratio(int(values.get("leads") or 0), clicks),
    }


def make_snapshot(
    values: Dict[str, Any], measured_at: datetime, source: str, snapshot_id: str,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    snap: Dict[str, Any] = {
        "id": snapshot_id,
        "measuredAt": measured_at.astimezone(timezone.utc),
        "source": source,
        "note": (note or "").strip() or None,
    }
    for f in METRIC_FIELDS:
        v = values.get(f)
        snap[f] = int(v) if v is not None else None
    return snap


def _snap_time(snap: Dict[str, Any]) -> datetime:
    return as_utc(snap.get("measuredAt")) or datetime.min.replace(tzinfo=timezone.utc)


def sort_history(history: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Oldest → newest by measuredAt (ties keep insertion order)."""
    return sorted(list(history or []), key=_snap_time)


def add_snapshot(history: Iterable[Dict[str, Any]], snap: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Insert a snapshot; return (capped history, current snapshot)."""
    ordered = sort_history([*(history or []), snap])[-MAX_SNAPSHOTS:]
    return ordered, ordered[-1]


def remove_snapshot(history: Iterable[Dict[str, Any]], snapshot_id: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], bool]:
    """Drop one snapshot; return (history, new current or None, found)."""
    items = list(history or [])
    kept = [s for s in items if s.get("id") != snapshot_id]
    ordered = sort_history(kept)
    return ordered, (ordered[-1] if ordered else None), len(kept) != len(items)


def metrics_view(publication: Dict[str, Any]) -> Dict[str, Any]:
    """PublicationMetricsOut for one publication (history newest first)."""
    history = sort_history(publication.get("metricsHistory") or [])
    current = history[-1] if history else None
    values = current or {}
    inter = interactions(values)
    return {
        "publicationId": publication.get("id"),
        "current": current,
        "interactions": inter,
        **rates({**values, "interactions": inter}),
        "history": list(reversed(history)),
    }


# ── Aggregation ───────────────────────────────────────────────────────────────
def is_published(pub: Dict[str, Any]) -> bool:
    return pub.get("status") == "published"


def totals(publications: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {f: 0 for f in METRIC_FIELDS}
    out.update(interactions=0, publications=0, measured=0)
    for pub in publications:
        out["publications"] += 1
        current = pub.get("metrics")
        if not current:
            continue
        out["measured"] += 1
        for f in METRIC_FIELDS:
            out[f] += int(current.get(f) or 0)
    out["interactions"] = interactions(out)
    out.update(rates(out))
    return out


def group(
    publications: List[Dict[str, Any]],
    key_fn: Callable[[Dict[str, Any]], Optional[str]],
    label_fn: Callable[[str], str],
) -> List[Dict[str, Any]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for pub in publications:
        key = key_fn(pub)
        if key:
            buckets.setdefault(key, []).append(pub)
    rows = [{"key": k, "label": label_fn(k), **totals(v)} for k, v in buckets.items()]
    rows.sort(key=lambda r: (-r["impressions"], -r["interactions"], r["label"]))
    return rows


def _bucket_start(day: date, group_by: str) -> date:
    if group_by == "day":
        return day
    if group_by == "month":
        return day.replace(day=1)
    return day - timedelta(days=day.weekday())          # week: Monday


def _bucket_label(start: date, group_by: str) -> str:
    month = _MONTHS[start.month - 1]
    if group_by == "month":
        return f"{month} {start.year}"
    if group_by == "week":
        return f"Sem. {start.day} {month}"
    return f"{start.day} {month}"


def timeline(publications: List[Dict[str, Any]], group_by: str = "week") -> List[Dict[str, Any]]:
    """Totals by the date each piece was published (America/Santiago), oldest first.

    Every bucket between the first and the last one is returned (empty ones
    with zeros) so a chart shows the gaps.
    """
    buckets: Dict[date, List[Dict[str, Any]]] = {}
    for pub in publications:
        day = _local_date(pub.get("publishedAt"))
        if day:
            buckets.setdefault(_bucket_start(day, group_by), []).append(pub)
    if not buckets:
        return []

    first, last = min(buckets), max(buckets)
    points, cursor, guard = [], first, 0
    while cursor <= last and guard < 1000:
        points.append({
            "period": cursor.isoformat(), "label": _bucket_label(cursor, group_by),
            **totals(buckets.get(cursor, [])),
        })
        guard += 1
        if group_by == "day":
            cursor += timedelta(days=1)
        elif group_by == "month":
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            cursor += timedelta(days=7)
    return points


def publication_row(pub: Dict[str, Any]) -> Dict[str, Any]:
    current = pub.get("metrics") or {}
    inter = interactions(current)
    return {
        "id": pub.get("id"),
        "title": (pub.get("title") or (pub.get("source") or {}).get("title") or "").strip() or "(sin título)",
        "channel": pub.get("channel") or "",
        "publishedAt": pub.get("publishedAt"),
        "campaignId": pub.get("campaignId"),
        "externalUrl": pub.get("externalUrl"),
        "impressions": int(current.get("impressions") or 0),
        "reach": int(current.get("reach") or 0),
        "clicks": int(current.get("clicks") or 0),
        "interactions": inter,
        "leads": int(current.get("leads") or 0),
        "measuredAt": current.get("measuredAt"),
        **rates({**current, "interactions": inter}),
    }


SORT_KEYS = ("impressions", "interactions", "leads", "engagementRate")


def top_publications(publications: List[Dict[str, Any]], sort: str = "interactions", limit: int = 10) -> List[Dict[str, Any]]:
    rows = [publication_row(p) for p in publications if p.get("metrics")]
    key = sort if sort in SORT_KEYS else "interactions"
    rows.sort(key=lambda r: (r.get(key) or 0, r["impressions"]), reverse=True)
    return rows[:limit]


def filter_publications(
    publications: Iterable[Dict[str, Any]],
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    channel: Optional[str] = None,
    campaign_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Published pieces only, filtered by publish date (local), channel and campaign."""
    out = []
    for pub in publications:
        if not is_published(pub):
            continue
        if channel and pub.get("channel") != channel:
            continue
        if campaign_id and pub.get("campaignId") != campaign_id:
            continue
        day = _local_date(pub.get("publishedAt"))
        if (date_from or date_to) and not day:
            continue
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        out.append(pub)
    return out


# ── Campaign objectives (RF-MKT-12) ───────────────────────────────────────────
def normalize(text: str) -> str:
    """Lowercase, no accents, only letters/digits separated by single spaces."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", plain.lower()).strip()


# First match wins: "leads" before "alcance" so "Alcance de leads" counts leads.
_OBJECTIVE_KEYWORDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("leads",        ("lead", "prospecto", "contactos generados", "oportunidad")),
    ("impressions",  ("impresion", "impression", "visualizacion", "vistas", "views")),
    ("reach",        ("alcance", "reach", "personas alcanzadas")),
    ("clicks",       ("clic", "click")),
    ("interactions", ("interaccion", "engagement", "participacion")),
    ("likes",        ("me gusta", "like", "reaccion", "reaction")),
    ("comments",     ("comentario", "comment")),
    ("shares",       ("compartid", "share", "repost", "retweet")),
]
# Ratios are not sums of counters: "Tasa de interacción" must stay manual.
_RATE_WORDS = ("tasa", "rate", "ratio", "porcentaje", "ctr", "conversion", "promedio", "average")


def objective_metric(metric: Optional[str]) -> Optional[str]:
    """Which analytics total an objective's free-text metric refers to, if any."""
    text = normalize(metric or "")
    if not text or "%" in (metric or "") or any(w in text for w in _RATE_WORDS):
        return None
    for key, words in _OBJECTIVE_KEYWORDS:
        if any(w in text for w in words):
            return key
    return None


def track_objectives(objectives: List[Dict[str, Any]], campaign_totals: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fill `currentValue` of the objectives the analytics can measure.

    Only when the campaign has at least one measured publication; otherwise the
    value typed by hand is kept (a campaign without figures yet is not "0 leads").
    """
    out = []
    measured = bool(campaign_totals and campaign_totals.get("measured"))
    for obj in objectives or []:
        key = objective_metric(obj.get("metric"))
        if key and measured:
            out.append({**obj, "currentValue": float(campaign_totals[key]),
                        "autoTracked": True, "trackedMetric": key})
        else:
            out.append({**obj, "autoTracked": False, "trackedMetric": key})
    return out


# ── CSV import ────────────────────────────────────────────────────────────────
_HEADER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "publicationId": ("publicationid", "publication id", "id publicacion", "id", "publicacion id"),
    "url":           ("url", "link", "enlace", "post url", "post link", "permalink", "externalurl", "url publicacion"),
    "measuredAt":    ("measuredat", "fecha", "date", "fecha medicion", "fecha de medicion", "measured at"),
    "impressions":   ("impressions", "impresiones", "views", "visualizaciones", "vistas", "emails delivered", "entregados"),
    "reach":         ("reach", "alcance", "unique impressions", "impresiones unicas", "personas alcanzadas", "opens", "aperturas", "unique opens"),
    "clicks":        ("clicks", "clics", "clic", "link clicks", "clics en el enlace", "clics en enlace"),
    "likes":         ("likes", "me gusta", "reactions", "reacciones"),
    "comments":      ("comments", "comentarios", "replies", "respuestas"),
    "shares":        ("shares", "compartidos", "veces compartido", "reposts", "retweets", "reenvios"),
    "leads":         ("leads", "lead", "prospectos", "conversiones", "conversions", "formularios", "form submissions"),
    "note":          ("note", "nota", "notas", "comentario interno"),
}
_ALIAS_TO_FIELD = {alias: field for field, aliases in _HEADER_ALIASES.items() for alias in aliases}


def map_columns(fieldnames: Iterable[Optional[str]]) -> Dict[str, str]:
    """CSV header → field it is read as. Unknown columns are ignored; the first
    column wins when two map to the same field."""
    mapping: Dict[str, str] = {}
    used = set()
    for header in fieldnames or []:
        if not isinstance(header, str):
            continue
        field = _ALIAS_TO_FIELD.get(normalize(header))
        if field and field not in used:
            mapping[header] = field
            used.add(field)
    return mapping


_INT_RE = re.compile(r"\d+|\d{1,3}(?:[.,\s ']\d{3})+")


def parse_count(raw: Optional[str]) -> Optional[int]:
    """'1234', '1.234', '1,234', '1 234' → 1234. Empty → None. Decimals → ValueError."""
    text = (raw or "").strip()
    if text in ("", "-", "—", "n/a", "N/A"):
        return None
    if not _INT_RE.fullmatch(text):
        raise ValueError(f"'{raw}' no es un número entero")
    return int(re.sub(r"\D", "", text))


_DMY_RE = re.compile(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})")


def parse_date(raw: Optional[str]) -> Optional[datetime]:
    """ISO date/datetime, or dd/mm/yyyy | dd-mm-yyyy (Chilean order). A bare date
    is taken as noon in Santiago so it never shifts to the previous day."""
    text = (raw or "").strip()
    if not text:
        return None
    m = _DMY_RE.fullmatch(text)
    if m:
        d, mth, y = (int(g) for g in m.groups())
        return datetime.combine(date(y, mth, d), time(12, 0), TZ).astimezone(timezone.utc)
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time(12, 0), TZ).astimezone(timezone.utc)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"fecha '{raw}' no reconocida (usa AAAA-MM-DD o DD/MM/AAAA)") from exc
    return (dt if dt.tzinfo else dt.replace(tzinfo=TZ)).astimezone(timezone.utc)


def normalize_url(url: Optional[str]) -> Optional[str]:
    """Compare links ignoring scheme, 'www.', query (utm_…), fragment and trailing '/'."""
    if not url or not url.strip():
        return None
    parts = urlsplit(url.strip() if "://" in url else f"https://{url.strip()}")
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{host}{path}" if host else None


def parse_row(row: Dict[str, str], columns: Dict[str, str]) -> Dict[str, Any]:
    """One CSV row → {publicationId, url, measuredAt, note, values}. Raises ValueError."""
    by_field = {field: (row.get(header) or "").strip() for header, field in columns.items()}
    values: Dict[str, int] = {}
    problems = []
    for f in METRIC_FIELDS:
        try:
            v = parse_count(by_field.get(f))
        except ValueError as exc:
            problems.append(f"{METRIC_LABELS[f]}: {exc}")
            continue
        if v is not None:
            values[f] = v
    measured_at = None
    try:
        measured_at = parse_date(by_field.get("measuredAt"))
    except ValueError as exc:
        problems.append(str(exc))
    if problems:
        raise ValueError("; ".join(problems))
    return {
        "publicationId": by_field.get("publicationId") or None,
        "url": by_field.get("url") or None,
        "measuredAt": measured_at,
        "note": (by_field.get("note") or None),
        "values": values,
    }
