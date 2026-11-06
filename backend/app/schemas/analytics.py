"""Pydantic schemas for content analytics (RF-MKT-11).

Publishing is manual today (copy / export, RF-MKT-08), so the platforms do not
send metrics back. Metrics are recorded per published publication, by hand or
by importing the CSV each network exports, as dated *snapshots*:

  impressions   reach of the piece (views; opens for email)
  reactions     likes / reactions
  comments      comments / replies
  shares        shares / reposts / forwards
  clicks        clicks on the link
  leads         leads attributed to the piece

Values are cumulative "as of" `measuredAt`. A snapshot may carry only some of
them (e.g. leads entered later); the current value of each metric is the most
recent snapshot that reports it. Derived rates:

  interactions    = reactions + comments + shares + clicks
  engagementRate  = interactions / impressions
  ctr             = clicks / impressions
  leadRate        = leads / clicks
"""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_COUNT = 1_000_000_000
METRIC_FIELDS = ("impressions", "reactions", "comments", "shares", "clicks", "leads")


class MetricSource(str, Enum):
    manual = "manual"
    csv    = "csv"


class MetricValues(BaseModel):
    impressions: Optional[int] = Field(None, ge=0, le=MAX_COUNT)
    reactions:   Optional[int] = Field(None, ge=0, le=MAX_COUNT)
    comments:    Optional[int] = Field(None, ge=0, le=MAX_COUNT)
    shares:      Optional[int] = Field(None, ge=0, le=MAX_COUNT)
    clicks:      Optional[int] = Field(None, ge=0, le=MAX_COUNT)
    leads:       Optional[int] = Field(None, ge=0, le=MAX_COUNT)


class MetricSnapshotIn(MetricValues):
    """One measurement entered by hand. `measuredAt` defaults to now."""
    measuredAt: Optional[datetime] = None
    note:       Optional[str] = Field(None, max_length=300)

    @field_validator("measuredAt")
    @classmethod
    def _tz(cls, v):
        if v is not None and v.tzinfo is None:
            raise ValueError("measuredAt must include a timezone (e.g. 2026-11-10T09:00:00-03:00).")
        return v

    @model_validator(mode="after")
    def _something(self):
        if all(getattr(self, f) is None for f in METRIC_FIELDS):
            raise ValueError("Ingresa al menos una métrica.")
        return self


class MetricSnapshotOut(MetricValues):
    id:         str
    measuredAt: datetime
    source:     MetricSource = MetricSource.manual
    note:       Optional[str] = None


class MetricTotals(BaseModel):
    impressions:    int = 0
    reactions:      int = 0
    comments:       int = 0
    shares:         int = 0
    clicks:         int = 0
    leads:          int = 0
    interactions:   int = 0
    engagementRate: Optional[float] = None
    ctr:            Optional[float] = None
    leadRate:       Optional[float] = None


class PublicationMetricsOut(BaseModel):
    publicationId: str
    channel:       str
    title:         Optional[str] = None
    publishedAt:   Optional[datetime] = None
    externalUrl:   Optional[str] = None
    latest:        Optional[MetricTotals] = None      # None until something is recorded
    snapshots:     List[MetricSnapshotOut] = []       # oldest first


class Granularity(str, Enum):
    day  = "day"
    week = "week"


class ChannelBreakdown(MetricTotals):
    channel:      str
    publications: int = 0


class TrendPoint(MetricTotals):
    period:       date           # first day of the day / ISO week
    publications: int = 0


class TopPublication(MetricTotals):
    publicationId: str
    title:         Optional[str] = None
    channel:       str
    publishedAt:   Optional[datetime] = None
    campaignId:    Optional[str] = None


class AnalyticsSummary(BaseModel):
    dateFrom:     date
    dateTo:       date
    timezone:     str
    granularity:  Granularity
    channel:      Optional[str] = None
    campaignId:   Optional[str] = None
    published:    int = 0          # publications published in the period
    withMetrics:  int = 0          # of those, how many have at least one metric
    kpis:         MetricTotals
    previous:     MetricTotals     # same-length period right before, for comparison
    byChannel:    List[ChannelBreakdown] = []
    trend:        List[TrendPoint] = []
    top:          List[TopPublication] = []


class ImportRowStatus(str, Enum):
    imported = "imported"
    updated  = "updated"
    skipped  = "skipped"


class ImportRowResult(BaseModel):
    row:           int                 # 1-based line number in the file
    status:        ImportRowStatus
    publicationId: Optional[str] = None
    title:         Optional[str] = None
    reason:        Optional[str] = None


class ImportReport(BaseModel):
    dryRun:    bool
    format:    str                     # detected layout: generic / linkedin / x / meta / email
    totalRows: int
    imported:  int = 0
    updated:   int = 0
    skipped:   int = 0
    rows:      List[ImportRowResult] = []   # capped; skipped rows always listed first
