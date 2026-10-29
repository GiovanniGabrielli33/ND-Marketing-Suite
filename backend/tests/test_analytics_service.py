"""Unit tests for app/services/analytics.py (RF-MKT-11): pure rules, no app needed."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.schemas.analytics import MAX_SNAPSHOTS
from app.services import analytics as an

T0 = datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc)


def _snap(i, at, **values):
    return an.make_snapshot(values, at, "manual", f"s{i}")


def _pub(pid, channel="linkedin", published=T0, campaign=None, status="published", **metrics):
    return {
        "id": pid, "title": f"Pub {pid}", "channel": channel, "status": status,
        "publishedAt": published, "campaignId": campaign,
        "metrics": _snap(pid, T0, **metrics) if metrics else None,
    }


# ── Snapshots ─────────────────────────────────────────────────────────────────
def test_current_snapshot_is_the_latest_measured_not_the_last_added():
    history, current = an.add_snapshot([], _snap(1, T0 + timedelta(days=2), impressions=900))
    history, current = an.add_snapshot(history, _snap(2, T0, impressions=100))   # older, imported later
    assert [s["id"] for s in history] == ["s2", "s1"]
    assert current["id"] == "s1" and current["impressions"] == 900


def test_history_is_capped_keeping_the_newest():
    history = []
    for i in range(MAX_SNAPSHOTS + 5):
        history, current = an.add_snapshot(history, _snap(i, T0 + timedelta(hours=i), clicks=i))
    assert len(history) == MAX_SNAPSHOTS
    assert history[0]["id"] == "s5" and current["id"] == f"s{MAX_SNAPSHOTS + 4}"


def test_remove_snapshot_recomputes_current():
    history, _ = an.add_snapshot([], _snap(1, T0, clicks=1))
    history, _ = an.add_snapshot(history, _snap(2, T0 + timedelta(days=1), clicks=5))
    history, current, found = an.remove_snapshot(history, "s2")
    assert found and current["id"] == "s1"
    _, current, found = an.remove_snapshot(history, "nope")
    assert not found
    _, current, _ = an.remove_snapshot(history, "s1")
    assert current is None


def test_metrics_view_rates_and_newest_first():
    pub = {"id": "p1", "metricsHistory": [
        _snap(1, T0, impressions=1000, clicks=20, likes=30, comments=5, shares=5, leads=4),
        _snap(0, T0 - timedelta(days=1), impressions=10),
    ]}
    view = an.metrics_view(pub)
    assert view["current"]["id"] == "s1"
    assert [s["id"] for s in view["history"]] == ["s1", "s0"]
    assert view["interactions"] == 60
    assert view["engagementRate"] == 0.06
    assert view["clickThroughRate"] == 0.02
    assert view["leadRate"] == 0.2


def test_rates_are_none_without_denominator():
    assert an.rates({"clicks": 3}) == {"engagementRate": None, "clickThroughRate": None, "leadRate": 0.0}
    assert an.metrics_view({"id": "p"})["current"] is None


# ── Aggregation ───────────────────────────────────────────────────────────────
def test_totals_count_published_and_measured_pieces():
    pubs = [_pub("a", impressions=1000, clicks=10, leads=2), _pub("b", impressions=500, likes=40), _pub("c")]
    t = an.totals(pubs)
    assert (t["publications"], t["measured"]) == (3, 2)
    assert (t["impressions"], t["clicks"], t["likes"], t["leads"], t["interactions"]) == (1500, 10, 40, 2, 50)
    assert t["engagementRate"] == round(50 / 1500, 4)


def test_filter_only_published_and_by_local_date_channel_campaign():
    late_night = datetime(2026, 11, 3, 2, 0, tzinfo=timezone.utc)      # 2-nov 23:00 in Santiago
    pubs = [
        _pub("a", published=late_night, campaign="c1"),
        _pub("b", channel="x", published=T0 + timedelta(days=10)),
        _pub("draft", status="draft"),
    ]
    assert [p["id"] for p in an.filter_publications(pubs)] == ["a", "b"]
    assert [p["id"] for p in an.filter_publications(pubs, date_to=date(2026, 11, 2))] == ["a"]
    assert [p["id"] for p in an.filter_publications(pubs, date_from=date(2026, 11, 3))] == ["b"]
    assert [p["id"] for p in an.filter_publications(pubs, channel="x")] == ["b"]
    assert [p["id"] for p in an.filter_publications(pubs, campaign_id="c1")] == ["a"]


def test_group_by_channel_sorted_by_impressions():
    pubs = [_pub("a", impressions=10), _pub("b", channel="blog", impressions=300), _pub("c", impressions=5)]
    rows = an.group(pubs, lambda p: p["channel"], lambda k: an.CHANNEL_LABEL[k])
    assert [(r["key"], r["label"], r["impressions"], r["publications"]) for r in rows] == [
        ("blog", "Blog", 300, 1), ("linkedin", "LinkedIn", 15, 2)]


def test_timeline_by_week_fills_gaps():
    pubs = [_pub("a", impressions=10), _pub("b", published=T0 + timedelta(days=15), impressions=7)]
    points = an.timeline(pubs, "week")
    assert [p["period"] for p in points] == ["2026-11-02", "2026-11-09", "2026-11-16"]
    assert [p["impressions"] for p in points] == [10, 0, 7]
    assert points[0]["label"] == "Sem. 2 nov"


def test_timeline_by_month_crosses_year():
    pubs = [_pub("a", published=datetime(2026, 12, 15, 15, tzinfo=timezone.utc)),
            _pub("b", published=datetime(2027, 1, 20, 15, tzinfo=timezone.utc))]
    assert [p["label"] for p in an.timeline(pubs, "month")] == ["dic 2026", "ene 2027"]
    assert an.timeline([], "day") == []


def test_top_publications_ignores_unmeasured_and_sorts():
    pubs = [_pub("a", impressions=100, leads=1), _pub("b", impressions=50, leads=9), _pub("c")]
    assert [r["id"] for r in an.top_publications(pubs, "leads")] == ["b", "a"]
    assert [r["id"] for r in an.top_publications(pubs, "impressions", limit=1)] == ["a"]


# ── Campaign objectives ───────────────────────────────────────────────────────
@pytest.mark.parametrize("metric, key", [
    ("Leads calificados", "leads"), ("Prospectos", "leads"), ("Alcance de leads", "leads"),
    ("Impresiones en LinkedIn", "impressions"), ("Alcance", "reach"), ("Clics al sitio", "clicks"),
    ("Interacciones", "interactions"), ("Me gusta", "likes"), ("Comentarios", "comments"),
    ("Veces compartido", "shares"),
    ("Tasa de interacción", None), ("CTR", None), ("Conversión %", None), ("Ventas", None), (None, None),
])
def test_objective_metric_mapping(metric, key):
    assert an.objective_metric(metric) == key


def test_track_objectives_only_when_measured():
    objectives = [{"id": "o1", "title": "Generar demanda", "metric": "Leads", "targetValue": 50, "currentValue": 3},
                  {"id": "o2", "title": "Engagement", "metric": "Tasa de interacción", "currentValue": 2.5}]
    totals = an.totals([_pub("a", leads=12), _pub("b", leads=8)])
    tracked = an.track_objectives(objectives, totals)
    assert tracked[0]["currentValue"] == 20 and tracked[0]["autoTracked"] is True
    assert tracked[1]["currentValue"] == 2.5 and tracked[1]["autoTracked"] is False

    untouched = an.track_objectives(objectives, an.totals([_pub("c")]))     # nothing measured yet
    assert untouched[0]["currentValue"] == 3 and untouched[0]["autoTracked"] is False
    assert untouched[0]["trackedMetric"] == "leads"
    assert an.track_objectives(objectives, None)[0]["currentValue"] == 3


# ── CSV helpers ───────────────────────────────────────────────────────────────
def test_map_columns_spanish_and_english_headers():
    cols = an.map_columns(["URL", "Impresiones", "Clics", "Reacciones", "Comentarios", "Veces compartido",
                           "Fecha", "Leads", "Algo raro", None, "Impressions"])
    assert cols == {"URL": "url", "Impresiones": "impressions", "Clics": "clicks", "Reacciones": "likes",
                    "Comentarios": "comments", "Veces compartido": "shares", "Fecha": "measuredAt",
                    "Leads": "leads"}


@pytest.mark.parametrize("raw, value", [("1234", 1234), ("1.234", 1234), ("1,234", 1234), ("12 345", 12345),
                                        ("1.234.567", 1234567), ("", None), ("-", None), (" 7 ", 7)])
def test_parse_count(raw, value):
    assert an.parse_count(raw) == value


@pytest.mark.parametrize("raw", ["12,5", "1.2K", "-3", "abc", "1.23"])
def test_parse_count_rejects_non_integers(raw):
    with pytest.raises(ValueError):
        an.parse_count(raw)


def test_parse_date_formats_and_noon_in_santiago():
    assert an.parse_date("2026-11-02") == datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc)
    assert an.parse_date("02/11/2026") == datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc)
    assert an.parse_date("2026-11-02T10:30:00Z") == datetime(2026, 11, 2, 10, 30, tzinfo=timezone.utc)
    assert an.parse_date("") is None
    with pytest.raises(ValueError):
        an.parse_date("2 de noviembre")


def test_normalize_url_ignores_scheme_www_query_and_slash():
    a = an.normalize_url("https://www.linkedin.com/feed/update/urn:li:activity:1/?utm_source=share#x")
    assert a == an.normalize_url("http://linkedin.com/feed/update/urn:li:activity:1")
    assert an.normalize_url("  ") is None and an.normalize_url(None) is None


def test_parse_row_collects_all_problems():
    cols = {"url": "url", "Clics": "clicks", "Fecha": "measuredAt", "Leads": "leads"}
    ok = an.parse_row({"url": "x.com/a", "Clics": "1.200", "Fecha": "", "Leads": ""}, cols)
    assert ok["values"] == {"clicks": 1200} and ok["measuredAt"] is None and ok["url"] == "x.com/a"
    with pytest.raises(ValueError) as exc:
        an.parse_row({"url": "x", "Clics": "1,5", "Fecha": "ayer", "Leads": "2"}, cols)
    assert "clics" in str(exc.value) and "fecha" in str(exc.value)
