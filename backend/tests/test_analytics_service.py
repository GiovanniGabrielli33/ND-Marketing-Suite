"""Unit tests for app/services/analytics.py (RF-MKT-11): rules without Firestore."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services import analytics as an

SCL = ZoneInfo("America/Santiago")
NOW = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)


def pub(pid="p1", channel="linkedin", published="2026-11-10T13:00:00+00:00", status="published",
        metrics=None, url=None, campaign=None, title="Post"):
    return {"id": pid, "userId": "u", "channel": channel, "status": status, "publishedAt": published,
            "metrics": metrics or [], "externalUrl": url, "campaignId": campaign, "title": title}


def snap(day, **values):
    return {"id": f"s-{day}", "measuredAt": datetime.fromisoformat(f"{day}T12:00:00+00:00"),
            "source": "manual", **values}


# ── totals / snapshots ────────────────────────────────────────────────────────
def test_totals_rates():
    t = an.totals({"impressions": 1000, "reactions": 30, "comments": 5, "shares": 5, "clicks": 20, "leads": 2})
    assert t["interactions"] == 60
    assert t["engagementRate"] == 0.06
    assert t["ctr"] == 0.02
    assert t["leadRate"] == 0.1


def test_totals_without_denominators_are_none():
    t = an.totals({"leads": 3})
    assert t["impressions"] == 0 and t["engagementRate"] is None and t["ctr"] is None and t["leadRate"] is None
    assert an.totals(None)["interactions"] == 0


def test_latest_values_takes_latest_reported_value_per_metric():
    snaps = [snap("2026-11-12", impressions=500, clicks=10),
             snap("2026-11-11", impressions=200, leads=1),
             snap("2026-11-13", leads=3)]
    assert an.latest_values(snaps) == {"impressions": 500, "reactions": None, "comments": None,
                                       "shares": None, "clicks": 10, "leads": 3}
    assert an.latest_values([]) is None
    assert an.latest_values([snap("2026-11-12")]) is None


def test_merge_same_day_merges_and_other_day_appends():
    first, merged = an.merge_snapshot([], {"impressions": 100}, datetime(2026, 11, 12, 9, tzinfo=timezone.utc), "manual")
    assert not merged and len(first) == 1
    same, merged = an.merge_snapshot(first, {"clicks": 7}, datetime(2026, 11, 12, 18, tzinfo=timezone.utc), "csv", "nota")
    assert merged and len(same) == 1
    assert same[0]["impressions"] == 100 and same[0]["clicks"] == 7
    assert same[0]["source"] == "csv" and same[0]["note"] == "nota"
    assert same[0]["measuredAt"].hour == 18
    other, merged = an.merge_snapshot(same, {"clicks": 9}, datetime(2026, 11, 13, 9, tzinfo=timezone.utc), "manual")
    assert not merged and [s["clicks"] for s in other] == [7, 9]


def test_merge_keeps_the_most_recent_snapshots_only():
    snaps = [snap((date(2026, 1, 1) + timedelta(days=i)).isoformat(), impressions=i) for i in range(an.MAX_SNAPSHOTS)]
    out, _ = an.merge_snapshot(snaps, {"impressions": 999}, datetime(2027, 1, 1, tzinfo=timezone.utc), "manual")
    assert len(out) == an.MAX_SNAPSHOTS and out[-1]["impressions"] == 999 and out[0]["impressions"] == 1


def test_check_measured_at():
    p = pub()
    assert an.check_measured_at(p, NOW, NOW) is None
    assert "futura" in an.check_measured_at(p, NOW + timedelta(hours=1), NOW)
    assert "anterior" in an.check_measured_at(p, datetime(2026, 11, 9, tzinfo=timezone.utc), NOW)
    assert an.check_measured_at(p, datetime(2026, 11, 10, 1, tzinfo=timezone.utc), NOW) is None


def test_publication_metrics_shape():
    p = pub(metrics=[snap("2026-11-12", impressions=100, clicks=5)])
    out = an.publication_metrics(p)
    assert out["latest"]["ctr"] == 0.05 and len(out["snapshots"]) == 1
    assert out["snapshots"][0]["reactions"] is None
    assert an.publication_metrics(pub())["latest"] is None


def test_title_falls_back_to_source():
    assert an.title_of({"title": None, "source": {"title": " Guía "}}) == "Guía"


# ── summary ───────────────────────────────────────────────────────────────────
def _pubs():
    return [
        pub("a", "linkedin", "2026-11-10T13:00:00+00:00",
            metrics=[snap("2026-11-12", impressions=1000, reactions=40, clicks=20, leads=2)]),
        pub("b", "x", "2026-11-11T13:00:00+00:00",
            metrics=[snap("2026-11-12", impressions=300, reactions=10, comments=2)]),
        pub("c", "linkedin", "2026-11-12T13:00:00+00:00"),                        # no metrics yet
        pub("d", "linkedin", "2026-11-05T13:00:00+00:00", campaign="camp-1",
            metrics=[snap("2026-11-06", impressions=50, clicks=1)]),              # previous period
        pub("e", "blog", "2026-11-11T13:00:00+00:00", status="draft",
            metrics=[snap("2026-11-12", impressions=9999)]),                      # not published
    ]


def test_summarize_period_kpis_and_previous():
    s = an.summarize(_pubs(), date(2026, 11, 9), date(2026, 11, 15), SCL)
    assert s["published"] == 3 and s["withMetrics"] == 2
    assert s["kpis"]["impressions"] == 1300 and s["kpis"]["interactions"] == 72
    assert s["previous"]["impressions"] == 50          # 2026-11-02 … 2026-11-08
    assert s["granularity"] == "day" and len(s["trend"]) == 7
    assert [t["publications"] for t in s["trend"]][1:4] == [1, 1, 1]


def test_summarize_by_channel_and_top():
    s = an.summarize(_pubs(), date(2026, 11, 9), date(2026, 11, 15), SCL)
    assert [c["channel"] for c in s["byChannel"]] == ["linkedin", "x"]
    linkedin = s["byChannel"][0]
    assert linkedin["publications"] == 2 and linkedin["impressions"] == 1000
    assert [t["publicationId"] for t in s["top"]] == ["a", "b"]
    assert s["top"][0]["engagementRate"] == 0.06


def test_summarize_filters():
    s = an.summarize(_pubs(), date(2026, 11, 9), date(2026, 11, 15), SCL, channel="x")
    assert s["published"] == 1 and s["kpis"]["impressions"] == 300
    c = an.summarize(_pubs(), date(2026, 11, 1), date(2026, 11, 15), SCL, campaign_id="camp-1")
    assert c["published"] == 1 and c["kpis"]["clicks"] == 1


def test_summarize_weekly_buckets_start_on_monday():
    s = an.summarize(_pubs(), date(2026, 9, 1), date(2026, 11, 15), SCL)
    assert s["granularity"] == "week"
    assert all(t["period"].weekday() == 0 for t in s["trend"])
    assert sum(t["publications"] for t in s["trend"]) == 4


def test_summarize_uses_local_date():
    # 02:00 UTC on Nov 1 is still Oct 31 in Santiago (UTC-3).
    p = [pub("late", published="2026-11-01T02:00:00+00:00", metrics=[snap("2026-11-02", impressions=10)])]
    assert an.summarize(p, date(2026, 10, 31), date(2026, 10, 31), SCL)["published"] == 1
    assert an.summarize(p, date(2026, 11, 1), date(2026, 11, 1), SCL)["published"] == 0


# ── CSV parsing ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw,expected", [
    ("1.234", 1234), ("1,234", 1234), ("12.500.000", 12500000), ("42", 42), ("1.2k", 1200),
    ("3M", 3000000), ("", None), ("-", None), (" 7 ", 7), ("1.5", 2), (None, None),
])
def test_parse_count(raw, expected):
    assert an.parse_count(raw) == expected


@pytest.mark.parametrize("raw", ["abc", "-5", "4,5%", "1e9999", "2000000000"])
def test_parse_count_rejects(raw):
    with pytest.raises(ValueError):
        an.parse_count(raw)


def test_parse_day():
    assert an.parse_day("2026-11-12") == date(2026, 11, 12)
    assert an.parse_day("12/11/2026") == date(2026, 11, 12)
    assert an.parse_day("12-11-2026") == date(2026, 11, 12)
    assert an.parse_day("") is None
    with pytest.raises(ValueError):
        an.parse_day("mañana")


def test_normalize_url():
    assert an.normalize_url("https://www.LinkedIn.com/posts/abc/?utm=1#x") == "linkedin.com/posts/abc"
    assert an.normalize_url("linkedin.com/posts/abc") == "linkedin.com/posts/abc"
    assert an.normalize_url("") is None and an.normalize_url(None) is None


def test_parse_template_semicolon_with_bom():
    data = ("﻿publicationId;url;canal;titulo;fecha_medicion;impresiones;reacciones;comentarios;"
            "compartidos;clics;leads\r\np1;;linkedin;Post;12-11-2026;1.200;30;4;2;15;1\r\n;;;;;;;;;;\r\n").encode()
    fmt, rows = an.parse_csv(data)
    assert fmt == "generic" and len(rows) == 1
    r = rows[0]
    assert r.publicationId == "p1" and r.measured == date(2026, 11, 12) and r.line == 2
    assert r.values == {"impressions": 1200, "reactions": 30, "comments": 4, "shares": 2, "clicks": 15, "leads": 1}


def test_parse_linkedin_export_with_preamble():
    data = ("Post analytics,,,,\r\n"
            "Post link,Impressions,Clicks,Reactions,Comments,Reposts\r\n"
            "https://www.linkedin.com/feed/update/urn:li:activity:1/,2500,40,85,6,3\r\n").encode()
    fmt, rows = an.parse_csv(data)
    assert fmt == "linkedin" and rows[0].line == 3
    assert rows[0].url.startswith("https://www.linkedin.com") and rows[0].values["shares"] == 3


def test_parse_x_and_meta_exports():
    fmt, rows = an.parse_csv(b"Tweet id,Tweet permalink,impressions,likes,replies,retweets,url clicks\n"
                             b"99,https://x.com/nd/status/99,800,12,1,4,9\n")
    assert fmt == "x" and rows[0].publicationId is None and rows[0].values["clicks"] == 9
    fmt, rows = an.parse_csv(b"Permalink,Reach,Impressions,Reactions,Comments,Shares\n"
                             b"https://facebook.com/nd/posts/1,700,900,20,3,1\n")
    assert fmt == "meta" and rows[0].values["impressions"] == 900     # impressions preferred over reach


def test_parse_email_export_and_cp1252():
    fmt, rows = an.parse_csv("publicationId,Aperturas,Clics,Conversiones\nem-1,350,40,5\n".encode("cp1252"))
    assert fmt == "email" and rows[0].values["impressions"] == 350 and rows[0].values["leads"] == 5
    _, rows = an.parse_csv("publicationId;Impresiones;Reacciones;Notas\np1;10;2;campaña ñandú\n".encode("cp1252"))
    assert rows[0].values["reactions"] == 2


def test_parse_row_errors():
    _, rows = an.parse_csv(b"publicationId,impressions,clicks,fecha_medicion\n"
                           b"p1,abc,3,\np2,,,\np3,10,1,ayer\n")
    assert "Impressions".lower() in rows[0].error.lower()
    assert rows[1].error == "la fila no trae métricas"
    assert "fecha" in rows[2].error


@pytest.mark.parametrize("data,msg", [
    (b"", "vac"), (b"nombre,apellido\nana,perez\n", "encabezado"),
    (b"x" * (an.MAX_IMPORT_BYTES + 1), "2 MB"),
], ids=["vacio", "sin-encabezado", "mas-de-2mb"])   # explicit ids: the 2 MB value must not end up in the test name
def test_parse_file_errors(data, msg):
    with pytest.raises(an.ImportFileError, match=msg):
        an.parse_csv(data)


def test_parse_too_many_rows():
    data = "publicationId,impressions\n" + "p1,1\n" * (an.MAX_IMPORT_ROWS + 1)
    with pytest.raises(an.ImportFileError, match="filas"):
        an.parse_csv(data.encode())


# ── Import plan ───────────────────────────────────────────────────────────────
def _plan(csv_text, pubs, forced=None):
    _, rows = an.parse_csv(csv_text.encode())
    return an.plan_import(rows, pubs, NOW, SCL, forced_publication_id=forced)


def test_plan_matches_by_id_and_url_and_falls_back_from_platform_id():
    pubs = [pub("p1"), pub("p2", url="https://www.linkedin.com/posts/nd-2/")]
    plan = _plan("id,url,impressions\np1,,10\nX-999,linkedin.com/posts/nd-2,20\n", pubs)
    assert [r["status"] for r in plan.results] == ["imported", "imported"]
    assert plan.updates["p2"][0]["impressions"] == 20
    assert plan.updates["p1"][0]["source"] == "csv"
    assert plan.results[0]["title"] == "Post"


def test_plan_skips_with_reasons():
    pubs = [pub("p1"), pub("draft", status="draft")]
    plan = _plan("publicationId,url,impressions,fecha_medicion\n"
                 "nope,,1,\n,https://x.com/none,1,\n,,1,\ndraft,,1,\np1,,1,2026-11-01\np1,,1,2026-12-01\n", pubs)
    reasons = [r["reason"] for r in plan.results]
    assert reasons[0] == "publicación no encontrada"
    assert reasons[1] == "no hay una publicación con esa URL"
    assert reasons[2].startswith("no se pudo identificar")
    assert reasons[3] == "la publicación aún no está publicada"
    assert "anterior" in reasons[4] and "futura" in reasons[5]
    assert plan.updates == {}


def test_plan_same_day_rows_merge_and_reimport_is_idempotent():
    pubs = [pub("p1")]
    plan = _plan("publicationId,impressions,clicks\np1,100,\np1,,5\n", pubs)
    assert [r["status"] for r in plan.results] == ["imported", "updated"]
    assert len(plan.updates["p1"]) == 1 and plan.updates["p1"][0]["clicks"] == 5
    again = _plan("publicationId,impressions\np1,120\n", [pub("p1", metrics=plan.updates["p1"])])
    assert again.results[0]["status"] == "updated" and len(again.updates["p1"]) == 1


def test_plan_forced_publication_takes_every_row():
    plan = _plan("fecha_medicion,impressions\n2026-11-11,100\n2026-11-12,180\n", [pub("p1")], forced="p1")
    assert [s["impressions"] for s in plan.updates["p1"]] == [100, 180]
    assert plan.updates["p1"][0]["measuredAt"] == datetime(2026, 11, 11, 15, tzinfo=timezone.utc)


def test_plan_today_before_local_noon_is_not_future():
    early = datetime(2026, 11, 20, 3, 30, tzinfo=timezone.utc)          # 00:30 en Santiago
    _, rows = an.parse_csv(b"fecha_medicion,impressions\n2026-11-20,50\n2026-11-21,60\n")
    plan = an.plan_import(rows, [pub("p1")], early, SCL, forced_publication_id="p1")
    assert plan.results[0]["status"] == "imported" and plan.updates["p1"][0]["measuredAt"] == early
    assert "futura" in plan.results[1]["reason"]


def test_template_lists_only_published_pieces():
    text = an.template_csv([pub("p1", url="https://x.com/1", title="Hola; mundo"), pub("p2", status="draft")])
    assert text.startswith("﻿publicationId;url;canal;titulo;fecha_medicion")
    lines = text.lstrip("﻿").strip().split("\r\n")
    assert len(lines) == 2 and lines[1].startswith('p1;https://x.com/1;linkedin;"Hola; mundo"')
    _, rows = an.parse_csv(text.encode())        # the template itself parses (rows without metrics)
    assert rows[0].error == "la fila no trae métricas"


def test_parse_csv_rejects_binary_content_with_a_clear_error():
    """A NUL byte used to escape as csv.Error → HTTP 500 on /analytics/import."""
    with pytest.raises(an.ImportFileError):
        an.parse_csv(b"publicationId,impressions\n\x00\x01x,5\n")
