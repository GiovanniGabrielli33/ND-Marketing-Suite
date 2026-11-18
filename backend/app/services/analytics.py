"""Content analytics (RF-MKT-11).

Pure functions, no Firestore access, so the rules are testable on their own:

  - snapshots: one measurement per publication per day (a second one that day
    merges into it, so re-importing the same file is idempotent)
  - totals:    current value of each metric and the derived rates
  - summary:   KPIs of a period vs the previous one, by channel, trend and top
  - CSV:       parse the template or the export of each network and plan the
               import (match rows to publications, validate, merge)

Snapshots live inside the publication document (`metrics`, capped like
`history`), so reading a publication's analytics needs a single document.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from app.schemas.analytics import MAX_COUNT, METRIC_FIELDS

MAX_SNAPSHOTS = 200
MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
MAX_REPORT_ROWS = 200
TOP_N = 5
CLOCK_SKEW = timedelta(minutes=5)
PUBLISHED = "published"


class ImportFileError(ValueError):
    """The file as a whole cannot be imported (encoding, size, no header…)."""


# ── Dates ─────────────────────────────────────────────────────────────────────
def as_utc(value: Any) -> Optional[datetime]:
    """Stored timestamps may come back as datetime (Firestore) or ISO strings."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def utc(value: Any) -> datetime:
    """as_utc() for values that must be there (a stored measurement date)."""
    when = as_utc(value)
    if when is None:
        raise ValueError("missing timestamp")
    return when


def local_date(value: Any, tz: tzinfo) -> Optional[date]:
    when = as_utc(value)
    return when.astimezone(tz).date() if when else None


# ── Snapshots and totals ──────────────────────────────────────────────────────
def _ratio(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


def totals(values: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts (missing = 0) plus interactions and rates."""
    v = {f: int((values or {}).get(f) or 0) for f in METRIC_FIELDS}
    interactions = v["reactions"] + v["comments"] + v["shares"] + v["clicks"]
    return {
        **v,
        "interactions":   interactions,
        "engagementRate": _ratio(interactions, v["impressions"]),
        "ctr":            _ratio(v["clicks"], v["impressions"]),
        "leadRate":       _ratio(v["leads"], v["clicks"]),
    }


def sorted_snapshots(snapshots: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(snapshots, key=lambda s: as_utc(s.get("measuredAt")) or datetime.min.replace(tzinfo=timezone.utc))


def latest_values(snapshots: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Optional[int]]]:
    """Most recent reported value of each metric; None if nothing was ever recorded."""
    out: Dict[str, Optional[int]] = {f: None for f in METRIC_FIELDS}
    for snap in sorted_snapshots(snapshots or []):
        for f in METRIC_FIELDS:
            if snap.get(f) is not None:
                out[f] = int(snap[f])
    return out if any(v is not None for v in out.values()) else None


def merge_snapshot(
    snapshots: Iterable[Dict[str, Any]],
    values: Dict[str, Optional[int]],
    measured_at: datetime,
    source: str,
    note: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], bool]:
    """Add a measurement. Returns (snapshots, merged_into_existing_day)."""
    measured_at = utc(measured_at)
    snaps = [dict(s) for s in snapshots or []]
    for snap in snaps:
        if utc(snap.get("measuredAt")).date() == measured_at.date():
            for f in METRIC_FIELDS:
                value = values.get(f)
                if value is not None:
                    snap[f] = int(value)
            snap["measuredAt"] = max(utc(snap["measuredAt"]), measured_at)
            snap["source"] = source
            if note:
                snap["note"] = note
            return sorted_snapshots(snaps)[-MAX_SNAPSHOTS:], True

    snaps.append({
        "id":         uuid.uuid4().hex[:12],
        "measuredAt": measured_at,
        "source":     source,
        "note":       note,
        **{f: (int(v) if (v := values.get(f)) is not None else None) for f in METRIC_FIELDS},
    })
    return sorted_snapshots(snaps)[-MAX_SNAPSHOTS:], False


def check_measured_at(publication: Dict[str, Any], measured_at: datetime, now: datetime) -> Optional[str]:
    """Reason why a measurement date is not acceptable, or None."""
    if measured_at > now + CLOCK_SKEW:
        return "la fecha de medición no puede ser futura"
    published = as_utc(publication.get("publishedAt"))
    if published and measured_at.date() < published.date():
        return "la fecha de medición es anterior a la publicación"
    return None


def title_of(publication: Dict[str, Any]) -> str:
    return (publication.get("title") or (publication.get("source") or {}).get("title") or "").strip()


def publication_metrics(publication: Dict[str, Any]) -> Dict[str, Any]:
    snaps = sorted_snapshots(publication.get("metrics") or [])
    latest = latest_values(snaps)
    return {
        "publicationId": publication["id"],
        "channel":       publication.get("channel"),
        "title":         title_of(publication) or None,
        "publishedAt":   publication.get("publishedAt"),
        "externalUrl":   publication.get("externalUrl"),
        "latest":        totals(latest) if latest else None,
        "snapshots":     [{**{f: s.get(f) for f in METRIC_FIELDS},
                           "id": s["id"], "measuredAt": s["measuredAt"],
                           "source": s.get("source") or "manual", "note": s.get("note")}
                          for s in snaps],
    }


# ── Period summary ────────────────────────────────────────────────────────────
def granularity_for(start: date, end: date) -> str:
    return "day" if (end - start).days + 1 <= 31 else "week"


def _bucket(day: date, granularity: str) -> date:
    return day if granularity == "day" else day - timedelta(days=day.weekday())


def _buckets(start: date, end: date, granularity: str) -> List[date]:
    step = timedelta(days=1 if granularity == "day" else 7)
    out, cur = [], _bucket(start, granularity)
    while cur <= end:
        out.append(cur)
        cur += step
    return out


def _zero() -> Dict[str, int]:
    return {f: 0 for f in METRIC_FIELDS}


def _add(acc: Dict[str, int], values: Optional[Dict[str, Optional[int]]]) -> None:
    for f in METRIC_FIELDS:
        acc[f] += int((values or {}).get(f) or 0)


def summarize(
    publications: Iterable[Dict[str, Any]],
    start: date,
    end: date,
    tz: tzinfo,
    channel: Optional[str] = None,
    campaign_id: Optional[str] = None,
) -> Dict[str, Any]:
    """KPIs of the publications published between start and end (local dates, inclusive)."""
    pubs = list(publications)

    def in_scope(p: Dict[str, Any], s: date, e: date) -> bool:
        day = local_date(p.get("publishedAt"), tz)
        return (p.get("status") == PUBLISHED and day is not None and s <= day <= e
                and (channel is None or p.get("channel") == channel)
                and (campaign_id is None or p.get("campaignId") == campaign_id))

    length = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=length - 1)
    granularity = granularity_for(start, end)

    kpis, previous = _zero(), _zero()
    by_channel: Dict[str, Dict[str, Any]] = {}
    trend: Dict[date, Dict[str, Any]] = {b: {"acc": _zero(), "n": 0} for b in _buckets(start, end, granularity)}
    ranked: List[Dict[str, Any]] = []
    published = with_metrics = 0

    for p in pubs:
        if in_scope(p, prev_start, prev_end):
            _add(previous, latest_values(p.get("metrics") or []))
        if not in_scope(p, start, end):
            continue
        published += 1
        latest = latest_values(p.get("metrics") or [])
        _add(kpis, latest)
        ch = by_channel.setdefault(str(p.get("channel") or ""), {"acc": _zero(), "n": 0})
        ch["n"] += 1
        _add(ch["acc"], latest)
        day = local_date(p["publishedAt"], tz)
        if day is None:                                  # in_scope() already requires publishedAt
            continue
        point = trend[_bucket(day, granularity)]
        point["n"] += 1
        _add(point["acc"], latest)
        if latest:
            with_metrics += 1
            ranked.append({**totals(latest), "publicationId": p["id"], "title": title_of(p) or None,
                           "channel": p.get("channel"), "publishedAt": p.get("publishedAt"),
                           "campaignId": p.get("campaignId")})

    ranked.sort(key=lambda r: (r["interactions"], r["impressions"]), reverse=True)
    return {
        "dateFrom":    start,
        "dateTo":      end,
        "granularity": granularity,
        "channel":     channel,
        "campaignId":  campaign_id,
        "published":   published,
        "withMetrics": with_metrics,
        "kpis":        totals(kpis),
        "previous":    totals(previous),
        "byChannel":   sorted(({**totals(v["acc"]), "channel": k, "publications": v["n"]}
                               for k, v in by_channel.items()),
                              key=lambda c: (c["interactions"], c["publications"]), reverse=True),
        "trend":       [{**totals(v["acc"]), "period": k, "publications": v["n"]} for k, v in trend.items()],
        "top":         ranked[:TOP_N],
    }


# ── CSV import ────────────────────────────────────────────────────────────────
def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


# Order matters: when two columns map to the same metric, the earlier alias wins
# (a Meta export has both "Impressions" and "Reach").
_ALIASES: Dict[str, List[str]] = {
    "publicationId": ["publicationid", "publication id", "id publicacion", "id"],
    "url":           ["url", "post link", "post url", "tweet permalink", "permalink", "link",
                      "enlace", "enlace de la publicacion", "enlace permanente", "url de la publicacion"],
    "measuredAt":    ["fecha medicion", "fecha de medicion", "measured at", "measuredat", "date measured"],
    "impressions":   ["impresiones", "impressions", "impressions organic", "impresiones organicas",
                      "views", "visualizaciones", "vistas", "reach", "alcance",
                      "unique opens", "aperturas unicas", "opens", "aperturas"],
    "reactions":     ["reacciones", "reactions", "likes", "me gusta", "like"],
    "comments":      ["comentarios", "comments", "replies", "respuestas"],
    "shares":        ["compartidos", "shares", "veces compartido", "reposts", "retweets",
                      "republicaciones", "reenvios", "forwards"],
    "clicks":        ["clics", "clicks", "link clicks", "url clicks", "clics en el enlace",
                      "clics en enlaces", "unique clicks", "clics unicos"],
    "leads":         ["leads", "leads generados", "conversiones", "conversions", "registros"],
}
_ALIAS_RANK = {alias: (fld, i) for fld, aliases in _ALIASES.items() for i, alias in enumerate(aliases)}

TEMPLATE_HEADER = ["publicationId", "url", "canal", "titulo", "fecha_medicion",
                   "impresiones", "reacciones", "comentarios", "compartidos", "clics", "leads"]


@dataclass
class ParsedRow:
    line:          int
    values:        Dict[str, Optional[int]] = field(default_factory=dict)
    publicationId: Optional[str] = None
    url:           Optional[str] = None
    measured:      Optional[date] = None
    error:         Optional[str] = None


def parse_count(raw: Any) -> Optional[int]:
    """'1.234' / '1,234' / '1.2k' / '' → int or None; ValueError if not a count."""
    s = str(raw if raw is not None else "").strip().replace(" ", "").replace(" ", "")
    if s.lower() in ("", "-", "—", "n/a", "na"):
        return None
    mult = 1
    if len(s) > 1 and s[-1].lower() in ("k", "m"):
        mult = 1_000 if s[-1].lower() == "k" else 1_000_000
        s = s[:-1]
    if mult == 1 and re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        n = int(re.sub(r"[.,]", "", s))
    elif re.fullmatch(r"\d+([.,]\d+)?", s):
        n = round(float(s.replace(",", ".")) * mult)
    else:
        raise ValueError(raw)
    if n > MAX_COUNT:
        raise ValueError(raw)
    return int(n)


def parse_day(raw: Any) -> Optional[date]:
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    raise ValueError(raw)


def normalize_url(raw: Optional[str]) -> Optional[str]:
    s = (raw or "").strip()
    if not s:
        return None
    parts = urlsplit(s if "://" in s else f"https://{s}")
    host = parts.netloc.lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}".lower() if host else None


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _detect_format(headers: List[str]) -> str:
    h = set(headers)
    if "tweet permalink" in h:
        return "x"
    if "post link" in h or "reposts" in h:
        return "linkedin"
    if "permalink" in h and ("reach" in h or "alcance" in h):
        return "meta"
    if h & {"opens", "unique opens", "aperturas", "aperturas unicas"}:
        return "email"
    return "generic"


def _column_map(header: List[str]) -> Dict[str, int]:
    """field → column index, keeping the best-ranked alias per field."""
    best: Dict[str, Tuple[int, int]] = {}
    for idx, name in enumerate(header):
        hit = _ALIAS_RANK.get(_norm(name))
        if hit and (hit[0] not in best or hit[1] < best[hit[0]][1]):
            best[hit[0]] = (idx, hit[1])
    return {fld: idx for fld, (idx, _) in best.items()}


def parse_csv(data: bytes) -> Tuple[str, List[ParsedRow]]:
    """Return (detected format, rows). Raises ImportFileError for unusable files."""
    if not data:
        raise ImportFileError("El archivo está vacío.")
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportFileError("El archivo supera los 2 MB.")
    text = _decode(data)
    # A binary file renamed to .csv. Python < 3.11 makes csv.reader raise on NUL; newer versions don't,
    # so reject it explicitly instead of depending on the interpreter.
    if "\x00" in text:
        raise ImportFileError("El archivo no es un CSV válido (contiene caracteres no permitidos).")
    first = text.splitlines()[0] if text.splitlines() else ""
    delimiter = max((",", ";", "\t"), key=first.count)
    try:
        lines = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise ImportFileError("El archivo no es un CSV válido.") from exc

    # Some exports put a title or a description above the header.
    header_idx, columns = None, {}
    for i, header_row in enumerate(lines[:10]):
        cols = _column_map(header_row)
        metrics = [f for f in METRIC_FIELDS if f in cols]
        if metrics and (len(metrics) >= 2 or cols.keys() & {"publicationId", "url", "measuredAt"}):
            header_idx, columns = i, cols
            break
    if header_idx is None:
        raise ImportFileError("No se encontró una fila de encabezado con métricas reconocibles "
                              "(impresiones, reacciones, comentarios, compartidos, clics o leads).")

    fmt = _detect_format([_norm(h) for h in lines[header_idx]])
    body = [(header_idx + 2 + n, r) for n, r in enumerate(lines[header_idx + 1:]) if any(c.strip() for c in r)]
    if len(body) > MAX_IMPORT_ROWS:
        raise ImportFileError(f"El archivo tiene más de {MAX_IMPORT_ROWS} filas.")

    headers = lines[header_idx]
    rows: List[ParsedRow] = []
    for line_no, raw in body:
        row = ParsedRow(line=line_no)

        def cell(fld: str) -> str:
            idx = columns.get(fld)
            return raw[idx].strip() if idx is not None and idx < len(raw) else ""

        row.publicationId = cell("publicationId") or None
        row.url = cell("url") or None
        try:
            row.measured = parse_day(cell("measuredAt"))
        except ValueError:
            row.error = f"fecha de medición inválida: «{cell('measuredAt')}»"
        for f in METRIC_FIELDS:
            if row.error:
                break
            try:
                row.values[f] = parse_count(cell(f))
            except ValueError:
                row.error = f"valor inválido en «{headers[columns[f]].strip()}»: «{cell(f)}»"
        if not row.error and all(v is None for v in row.values.values()):
            row.error = "la fila no trae métricas"
        rows.append(row)
    return fmt, rows


@dataclass
class ImportPlan:
    updates: Dict[str, List[Dict[str, Any]]]     # publicationId → new snapshots
    results: List[Dict[str, Any]]


def _measured_at(day: Optional[date], now: datetime, tz: tzinfo) -> datetime:
    """A date-only measurement counts at local noon; today's never lands after `now`."""
    if day is None:
        return now
    noon = datetime.combine(day, time(12), tz).astimezone(timezone.utc)
    return min(noon, now) if day == now.astimezone(tz).date() else noon


def plan_import(
    rows: List[ParsedRow],
    publications: Iterable[Dict[str, Any]],
    now: datetime,
    tz: tzinfo,
    forced_publication_id: Optional[str] = None,
) -> ImportPlan:
    """Match each row to a publication of the user and merge it into its snapshots."""
    pubs = {p["id"]: p for p in publications}
    by_url = {normalize_url(p.get("externalUrl")): pid for pid, p in pubs.items() if p.get("externalUrl")}
    snaps: Dict[str, List[Dict[str, Any]]] = {}
    results: List[Dict[str, Any]] = []

    for row in rows:
        def skip(reason: str, pid: Optional[str] = None) -> None:
            results.append({"row": row.line, "status": "skipped", "publicationId": pid, "reason": reason})

        if row.error:
            skip(row.error)
            continue
        # A platform's own "ID" column may land in publicationId: fall back to the URL.
        pid = forced_publication_id
        if not pid and row.publicationId in pubs:
            pid = row.publicationId
        if not pid and row.url:
            pid = by_url.get(normalize_url(row.url))
        if not pid:
            if row.publicationId:
                skip("publicación no encontrada", row.publicationId)
            elif row.url:
                skip("no hay una publicación con esa URL")
            else:
                skip("no se pudo identificar la publicación (falta publicationId o URL publicada)")
            continue
        pub = pubs[pid]
        if pub.get("status") != PUBLISHED:
            skip("la publicación aún no está publicada", pid)
            continue
        measured_at = _measured_at(row.measured, now, tz)
        reason = check_measured_at(pub, measured_at, now)
        if reason:
            skip(reason, pid)
            continue
        current = snaps.get(pid, pub.get("metrics") or [])
        snaps[pid], merged = merge_snapshot(current, row.values, measured_at, "csv")
        results.append({"row": row.line, "status": "updated" if merged else "imported",
                        "publicationId": pid, "title": title_of(pub) or None})

    return ImportPlan(updates=snaps, results=results)


def template_csv(publications: Iterable[Dict[str, Any]]) -> str:
    """Template prefilled with the user's published pieces; ';' opens cleanly in Excel es-CL."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(TEMPLATE_HEADER)
    for p in publications:
        if p.get("status") == PUBLISHED:
            writer.writerow([p["id"], p.get("externalUrl") or "", p.get("channel") or "", title_of(p),
                             "", "", "", "", "", "", ""])
    return "﻿" + buf.getvalue()
