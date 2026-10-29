"""Schemas for content analytics (RF-MKT-11).

The app does not publish to the networks by itself (RF-MKT-08 records a
publication done by hand), so the performance of a published piece is entered
by the user: one *snapshot* at a time, typed in the publication page or
imported from the CSV that LinkedIn / Meta / X / the email tool export.

A snapshot holds the **cumulative** figures of one publication at a given date
(that is how every platform reports them). The latest snapshot (by
`measuredAt`) is the current performance of the publication; the older ones
show how it evolved.

Groups of the requirement ("alcance, interacción, generación de leads"):

    alcance      impressions, reach
    interacción  clicks, likes, comments, shares   (interactions = their sum)
    leads        leads
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

# Order matters: it is the order of the CSV template and of the UI form.
METRIC_FIELDS = ("impressions", "reach", "clicks", "likes", "comments", "shares", "leads")
INTERACTION_FIELDS = ("clicks", "likes", "comments", "shares")
METRIC_LABELS = {
    "impressions": "impresiones", "reach": "alcance", "clicks": "clics", "likes": "me gusta",
    "comments": "comentarios", "shares": "compartidos", "leads": "leads",
}

MAX_SNAPSHOTS = 100          # per publication, oldest dropped first
MAX_VALUE = 10**12           # sanity cap for a single counter
MAX_IMPORT_ROWS = 2000


class SnapshotSource(str, Enum):
    manual = "manual"
    csv    = "csv"


class MetricsIn(BaseModel):
    """One snapshot typed by the user. Unknown counters can be left empty."""
    impressions: Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    reach:       Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    clicks:      Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    likes:       Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    comments:    Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    shares:      Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    leads:       Optional[int] = Field(None, ge=0, le=MAX_VALUE)
    measuredAt:  Optional[datetime] = None        # defaults to now
    note:        Optional[str] = Field(None, max_length=300)

    @field_validator("measuredAt")
    @classmethod
    def _tz(cls, v):
        if v is not None and v.tzinfo is None:
            raise ValueError("measuredAt must include a timezone (e.g. 2026-11-02T18:00:00-03:00).")
        return v

    @model_validator(mode="after")
    def _coherent(self):
        if all(getattr(self, f) is None for f in METRIC_FIELDS):
            raise ValueError("Ingresa al menos una métrica.")
        if self.reach is not None and self.impressions is not None and self.reach > self.impressions:
            raise ValueError("El alcance (personas únicas) no puede superar las impresiones.")
        return self


class MetricsSnapshot(BaseModel):
    id:          str
    measuredAt:  datetime
    source:      SnapshotSource = SnapshotSource.manual
    note:        Optional[str] = None
    impressions: Optional[int] = None
    reach:       Optional[int] = None
    clicks:      Optional[int] = None
    likes:       Optional[int] = None
    comments:    Optional[int] = None
    shares:      Optional[int] = None
    leads:       Optional[int] = None


class Rates(BaseModel):
    """Derived ratios, None when the denominator is missing or zero."""
    engagementRate: Optional[float] = None    # interactions / impressions
    clickThroughRate: Optional[float] = None  # clicks / impressions
    leadRate: Optional[float] = None          # leads / clicks


class Totals(Rates):
    impressions:  int = 0
    reach:        int = 0
    clicks:       int = 0
    likes:        int = 0
    comments:     int = 0
    shares:       int = 0
    leads:        int = 0
    interactions: int = 0
    publications: int = 0       # published pieces in the group
    measured:     int = 0       # …of which have at least one snapshot


class PublicationMetricsOut(Rates):
    """Current performance of one publication (latest snapshot) + its history."""
    publicationId: str
    current:       Optional[MetricsSnapshot] = None
    interactions:  int = 0
    history:       List[MetricsSnapshot] = []      # newest first


# ── Overview ──────────────────────────────────────────────────────────────────
class GroupTotals(Totals):
    key:   str
    label: str


class TimelinePoint(Totals):
    period: str            # first day of the bucket, YYYY-MM-DD
    label:  str


class TopPublication(Rates):
    id:           str
    title:        str
    channel:      str
    publishedAt:  Optional[datetime] = None
    campaignId:   Optional[str] = None
    externalUrl:  Optional[str] = None
    impressions:  int = 0
    reach:        int = 0
    clicks:       int = 0
    interactions: int = 0
    leads:        int = 0
    measuredAt:   Optional[datetime] = None


class AnalyticsOverview(BaseModel):
    totals:         Totals
    byChannel:      List[GroupTotals]
    byCampaign:     List[GroupTotals]
    timeline:       List[TimelinePoint]
    topPublications: List[TopPublication]
    unmeasured:     List[TopPublication]       # published but without figures yet
    groupBy:        str
    generatedAt:    datetime


# ── CSV import ────────────────────────────────────────────────────────────────
class ImportRowResult(BaseModel):
    row:           int
    status:        str                         # imported | skipped | error
    publicationId: Optional[str] = None
    title:         Optional[str] = None
    message:       Optional[str] = None


class ImportResult(BaseModel):
    dryRun:   bool
    imported: int
    skipped:  int
    errors:   int
    rows:     List[ImportRowResult]
    columns:  Dict[str, str]                   # CSV header → metric it was read as
