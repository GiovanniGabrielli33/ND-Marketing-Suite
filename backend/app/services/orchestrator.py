"""Multi-agent orchestration (RF-MKT-03).

"Coordinar múltiples agentes especializados (investigación, redacción, revisión
SEO, diseño) que colaboren en una misma pieza de contenido, con traspaso claro
entre etapas."

Four agents work on one blog article, each one handing a visible deliverable to
the next:

  1. Investigador — reads only the sources it is given (the brief, a library
     book, up to 3 reference URLs) and writes a DOSSIER: angle, audience pains,
     key points, a suggested outline and facts, each with the source it comes
     from. A fact whose figures are not in its source is dropped.
  2. Redactor     — writes the article from the brief + dossier with the
     RF-MKT-01 article agent; figures not supported by the sources get the
     RF-MKT-08 corrective pass.
  3. Revisor SEO  — evaluates it with the RF-MKT-06 analyzer; below the target
     score it rewrites the text against the failed checks (at most 2 rounds,
     keeping a version only if it scores better and is not cut or shortened),
     then proposes the SEO title, meta description and slug.
  4. Diseñador    — turns the final article into an infographic and a visual
     brief (featured image, image placements with alt text).

The functions here are pure steps (inputs → outputs); the Celery task in
workers/tasks/orchestration_tasks.py chains them and records each hand-off.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from app.services import channel_adapter, content_agents, gemini_service, seo, seo_ai

logger = logging.getLogger(__name__)

STAGES = (
    ("research", "Investigación", "Investigador"),
    ("writing",  "Redacción",     "Redactor"),
    ("seo",      "Revisión SEO",  "Revisor SEO"),
    ("design",   "Diseño",        "Diseñador"),
)
STAGE_KEYS = tuple(k for k, _, _ in STAGES)
SEO_TARGET = 80
MAX_SEO_ROUNDS = 2
MAX_URLS = 3
# Checks the SEO agent can fix by rewriting the body (metadata is handled apart;
# links and images would need content it does not have).
TEXT_CHECKS = ("keyword_density", "keyword_in_intro", "keyword_in_headings", "length", "headings",
               "readability", "long_sentences", "long_paragraphs")


class AgentError(Exception):
    """A stage could not produce a usable result (shown to the user)."""


# ── Sources ───────────────────────────────────────────────────────────────────
def build_sources(brief: Dict[str, Any], book: Optional[Dict[str, str]] = None,
                  pages: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, Any]]:
    """Numbered sources the research agent may use: S1 = brief, then book, then URLs."""
    sources = [{"id": "S1", "kind": "brief", "title": "Brief del usuario",
                "text": content_agents.brief_context(brief)}]
    if book:
        sources.append({"id": f"S{len(sources) + 1}", "kind": "book", "title": book["title"], "text": book["text"]})
    for page in pages or []:
        if page.get("error"):
            continue
        sources.append({"id": f"S{len(sources) + 1}", "kind": "url", "title": page.get("title") or page["url"],
                        "url": page["url"], "text": page["text"]})
    return sources


def sources_text(sources: List[Dict[str, Any]]) -> str:
    return "\n\n".join(f"[{s['id']}] {s['title']}{' — ' + s['url'] if s.get('url') else ''}\n{s['text']}"
                       for s in sources)


async def _json_completion(prompt: str, attempts: int = 2) -> Dict[str, Any]:
    fix = ""
    for _ in range(attempts):
        raw = await gemini_service._chat_completion([{"role": "user", "content": prompt + fix}])
        try:
            data = gemini_service._safe_json(raw or "")
        except ValueError:
            data = None
        if isinstance(data, dict):
            return data
        fix = "\n\nYour previous answer was not valid JSON. Return ONLY the JSON object."
    raise AgentError("El modelo no devolvió una respuesta válida.")


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _strings(value: Any, limit: int, max_len: int = 300) -> List[str]:
    out = []
    for item in value if isinstance(value, list) else []:
        text = " ".join(str(item or "").split())[:max_len]
        if text and text not in out:
            out.append(text)
    return out[:limit]


# ── 1. Research ───────────────────────────────────────────────────────────────
async def research(brief: Dict[str, Any], sources: List[Dict[str, Any]], language: str) -> Dict[str, Any]:
    ids = [s["id"] for s in sources]
    prompt = f"""You are the RESEARCH agent of a B2B content team. Your dossier is the ONLY input the writer
will get, so it must be useful and strictly faithful to the SOURCES below. Do not use outside knowledge for
facts, figures, companies or people.

Write in {language}. Return ONLY JSON:
{{"focusKeyword": "main search phrase (2-4 words)",
  "secondaryKeywords": ["..."],
  "audience": "who exactly the article is for",
  "angle": "the specific angle / thesis of the article, one or two sentences",
  "audiencePains": ["problems of that audience the article must address"],
  "keyPoints": ["the ideas the article must cover"],
  "outline": ["4 to 6 section headings, in order"],
  "facts": [{{"fact": "a concrete fact, example or figure, as stated in the source", "source": "one of {', '.join(ids)}"}}]}}

Rules: every fact must come from the source it cites; copy figures exactly as they appear there. If the sources
have no figures, return facts without figures or an empty list — never invent statistics.

SOURCES:
{sources_text(sources)}"""
    data = await _json_completion(prompt)
    texts = {s["id"]: s["text"] for s in sources}
    facts, dropped = [], 0
    for item in data.get("facts") if isinstance(data.get("facts"), list) else []:
        if not isinstance(item, dict):
            continue
        fact = " ".join(str(item.get("fact") or "").split())[:400]
        src = str(item.get("source") or "").strip().strip("[]")
        if not fact or src not in texts:
            dropped += 1
            continue
        if channel_adapter.invented_figures(fact, texts[src]):       # figure not in that source
            dropped += 1
            continue
        facts.append({"fact": fact, "source": src})
    focus = " ".join((brief.get("focusKeyword") or data.get("focusKeyword") or "").split())[:100]
    dossier = {
        "focusKeyword":      focus,
        "secondaryKeywords": _strings(data.get("secondaryKeywords"), 6, 80),
        "audience":          " ".join(str(data.get("audience") or brief.get("audience") or "").split())[:300],
        "angle":             " ".join(str(data.get("angle") or "").split())[:600],
        "audiencePains":     _strings(data.get("audiencePains"), 6),
        "keyPoints":         _strings(data.get("keyPoints"), 8),
        "outline":           _strings(data.get("outline"), 7, 150),
        "facts":             facts[:10],
        "droppedFacts":      dropped,
        "sources":           [{k: s[k] for k in ("id", "kind", "title", "url") if s.get(k)} for s in sources],
    }
    if not dossier["angle"] or len(dossier["keyPoints"]) < 2 or len(dossier["outline"]) < 3:
        raise AgentError("El investigador no logró armar un dossier suficiente con estas fuentes.")
    return dossier


def research_summary(dossier: Dict[str, Any], failed_urls: List[Dict[str, str]]) -> str:
    n_src = len(dossier["sources"])
    text = (f"Dossier con {_plural(len(dossier['keyPoints']), 'punto clave', 'puntos clave')}, "
            f"{_plural(len(dossier['outline']), 'sección propuesta', 'secciones propuestas')} y "
            f"{_plural(len(dossier['facts']), 'dato', 'datos')} con fuente, a partir de "
            f"{_plural(n_src, 'fuente', 'fuentes')}. Palabra clave: «{dossier['focusKeyword'] or 'sin definir'}».")
    n = dossier["droppedFacts"]
    if n:
        text += (" Se descartó 1 dato que no estaba respaldado por su fuente." if n == 1
                 else f" Se descartaron {n} datos que no estaban respaldados por su fuente.")
    if failed_urls:
        text += " No se pudo leer: " + "; ".join(f"{p['url']} ({p['error']})" for p in failed_urls) + "."
    return text


def dossier_text(dossier: Dict[str, Any]) -> str:
    src = {s["id"]: s["title"] for s in dossier["sources"]}
    lines = ["RESEARCH DOSSIER (written by the research agent — follow it):",
             f"FOCUS KEYWORD: {dossier['focusKeyword']}"]
    if dossier["secondaryKeywords"]:
        lines.append("SECONDARY KEYWORDS: " + ", ".join(dossier["secondaryKeywords"]))
    if dossier["audience"]:
        lines.append(f"AUDIENCE: {dossier['audience']}")
    lines.append(f"ANGLE: {dossier['angle']}")
    for title, items in (("AUDIENCE PAINS", dossier["audiencePains"]), ("KEY POINTS", dossier["keyPoints"]),
                         ("SUGGESTED OUTLINE (section headings)", dossier["outline"])):
        if items:
            lines.append(title + ":\n" + "\n".join(f"- {i}" for i in items))
    if dossier["facts"]:
        lines.append("FACTS YOU MAY USE (the only figures allowed in the article):\n" + "\n".join(
            f"- {f['fact']} [source: {src.get(f['source'], f['source'])}]" for f in dossier["facts"]))
    else:
        lines.append("FACTS: none with figures — do not use statistics or percentages.")
    return "\n".join(lines)


# ── 2. Writing ────────────────────────────────────────────────────────────────
# The article agent writes 900–1300 words; RF-06 asks for a keyword density of
# 0.5–2.5 % (sentences that mention the key phrase per 100 words), i.e. roughly
# 6 to 30 mentions. Aim at the low-middle of that range so it reads naturally.
KEYWORD_MENTIONS = (8, 12)


def keyword_rule(keyword: str) -> str:
    if not keyword:
        return ""
    lo, hi = KEYWORD_MENTIONS
    return (f'SEO: the focus keyword is "{keyword}". Use it in the title (<h1>), in the first paragraph and in '
            f"at least one <h2>, and mention it in {lo} to {hi} different sentences spread across the sections "
            "(its words may be inflected or reordered so it reads naturally; never stuff it).")

async def write(brief: Dict[str, Any], dossier: Dict[str, Any], language: str, tone: str) -> Dict[str, Any]:
    source = content_agents.brief_context(brief) + "\n\n" + dossier_text(dossier) + "\n\n" + keyword_rule(dossier["focusKeyword"])
    doc = await content_agents.write_document("article", source, language, tone)
    allowed = source
    html = await channel_adapter.without_invented_figures(doc["html"], allowed, True, "orchestration")
    return {"title": doc["title"], "html": html,
            "words": len(seo.words(seo.plain_text(html, 10**9))),
            "unsupportedFigures": channel_adapter.invented_figures(html, allowed)}


def writing_summary(out: Dict[str, Any]) -> str:
    text = f"Borrador «{out['title']}» de {out['words']} palabras, escrito sobre el dossier."
    if out["unsupportedFigures"]:
        text += " Revisar cifras sin respaldo: " + ", ".join(out["unsupportedFigures"]) + "."
    return text


# ── 3. SEO review ─────────────────────────────────────────────────────────────
def _todo(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for c in report["checks"] if c["id"] in TEXT_CHECKS and c["status"] in ("fail", "warn")]


async def _seo_rewrite(html: str, keyword: str, todo: List[Dict[str, Any]], language: str) -> str:
    fixes = "\n".join(f"- {c['label']}: {c['message']} {c.get('suggestion') or ''}".strip() for c in todo)
    prompt = f"""You are the SEO editor of a B2B content team. Improve the article below for search WITHOUT
changing its meaning, facts or figures, and without adding new figures, companies or people.
Focus keyword: "{keyword}" (write it naturally; its words may appear in any order).
Fix exactly these issues:
{fixes}

Edit existing sentences rather than deleting them: keep every section and paragraph, so the result is at least as
long as the original. Keep the same language ({language}), structure style and call to action. Output the COMPLETE article as clean
HTML (<h1>, <h2>, <h3>, <p>, <ul>, <ol>, <li>, <strong>, <em>, <blockquote>) and nothing else.

ARTICLE:
{html}"""
    return content_agents.clean_html(await gemini_service._chat_completion([{"role": "user", "content": prompt}]))


async def seo_review(html: str, title: str, keyword: str, language: str, allowed: str) -> Dict[str, Any]:
    def analyze(text: str, meta: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        meta = meta or {}
        return seo.analyze(text, title=meta.get("metaTitle") or title, keyword=keyword,
                           meta_description=meta.get("metaDescription", ""), slug=meta.get("slug", ""),
                           language=language, content_type="article")

    first = analyze(html)
    best, best_report, rounds, discarded = html, first, 0, []
    while best_report["score"] < SEO_TARGET and rounds < MAX_SEO_ROUNDS and _todo(best_report):
        rounds += 1
        candidate = await _seo_rewrite(best, keyword, _todo(best_report), language)
        if (content_agents.looks_truncated(candidate)
                or len(seo.plain_text(candidate, 10**9)) < 0.9 * len(seo.plain_text(best, 10**9))):
            logger.info("orchestration SEO round %d: rewrite cut or shortened — discarded", rounds)
            discarded.append("acortaba o cortaba el texto")
            continue
        candidate = await channel_adapter.without_invented_figures(candidate, allowed, True, "orchestration-seo")
        if channel_adapter.invented_figures(candidate, allowed):
            logger.info("orchestration SEO round %d: rewrite added figures — discarded", rounds)
            discarded.append("agregaba cifras sin fuente")
            continue
        report = analyze(candidate)
        if report["score"] > best_report["score"]:
            best, best_report = candidate, report
        else:
            discarded.append("no subía el puntaje")

    meta, meta_error = {}, None
    try:
        s = await seo_ai.suggest(best, title=title, keyword=keyword,
                                 language_name=content_agents.language_name(language), content_type="article")
        meta = {"metaTitle": s["metaTitle"], "metaDescription": s["metaDescription"], "slug": s["slug"]}
    except seo_ai.SuggestionError as exc:
        meta_error = str(exc)
    final = analyze(best, meta)
    return {
        "html": best, "rounds": rounds, "rewritten": best is not html, "discarded": discarded,
        "scoreBefore": first["score"], "scoreText": best_report["score"],
        "scoreAfter": final["score"], "grade": final["grade"],
        "pending": [c["label"] for c in final["checks"] if c["status"] in ("fail", "warn")],
        "seo": {"focusKeyword": keyword, **meta, "lastScore": final["score"]},
        "metaError": meta_error,
    }


def seo_summary(out: Dict[str, Any]) -> str:
    text = f"Puntaje SEO {out['scoreBefore']} → {out['scoreAfter']}."
    if out["rewritten"]:
        text += f" El texto se corrigió ({out['scoreBefore']} → {out['scoreText']} solo por el texto)."
    elif out["rounds"] == 0:
        text += " El texto no necesitó corrección."
    else:
        why = "; ".join(sorted(set(out.get("discarded") or [])))
        text += (f" Se probaron {_plural(out['rounds'], 'reescritura', 'reescrituras')} y se descartaron"
                 + (f" ({why})" if why else "") + ": se mantuvo el texto del redactor.")
    text += " Título SEO, meta descripción y slug listos." if not out["metaError"] else f" Sin metadatos: {out['metaError']}"
    return text


# ── 4. Design ─────────────────────────────────────────────────────────────────
async def design(title: str, html: str, language: str, allowed: str) -> Dict[str, Any]:
    headings = [t for lvl, t in seo.extract(html).headings if lvl == 2]
    prompt = f"""You are the DESIGN agent of a B2B content team. From the final article below, prepare its visuals.
Write every text in {language}. Use only ideas and figures that are in the article. Return ONLY JSON:
{{"infographic": {{"title": "...", "subtitle": "...",
   "sections": [{{"heading": "...", "stat": "a figure from the article or a 1-3 word highlight", "description": "..."}}],
   "keyPoints": ["..."], "callToAction": "..."}},
 "featuredImage": {{"concept": "what the cover image should show (style, subject, colours)", "alt": "alt text"}},
 "imageSuggestions": [{{"afterHeading": "exact text of one of these headings: {' | '.join(headings)}",
                        "description": "what the image or chart shows", "alt": "alt text"}}]}}
3 to 6 infographic sections, at most 3 image suggestions.

ARTICLE «{title}»:
{seo.plain_text(html, 9000)}"""
    data = await _json_completion(prompt)
    info = data.get("infographic") if isinstance(data.get("infographic"), dict) else {}
    sections = []
    for s in info.get("sections") if isinstance(info.get("sections"), list) else []:
        if not isinstance(s, dict) or not str(s.get("heading") or "").strip():
            continue
        stat = " ".join(str(s.get("stat") or "").split())[:40]
        if channel_adapter.invented_figures(stat, allowed + "\n" + html):
            stat = ""                                    # never print an unsupported figure big and bold
        sections.append({"heading": str(s["heading"]).strip()[:120], "stat": stat,
                         "description": " ".join(str(s.get("description") or "").split())[:300]})
    if len(sections) < 2:
        raise AgentError("El diseñador no logró armar la infografía.")
    featured = data.get("featuredImage") if isinstance(data.get("featuredImage"), dict) else {}
    images = []
    for s in data.get("imageSuggestions") if isinstance(data.get("imageSuggestions"), list) else []:
        if isinstance(s, dict) and s.get("afterHeading") in headings:
            images.append({"afterHeading": s["afterHeading"],
                           "description": " ".join(str(s.get("description") or "").split())[:300],
                           "alt": " ".join(str(s.get("alt") or "").split())[:125]})
    return {
        "infographic": {"title": str(info.get("title") or title)[:200], "subtitle": str(info.get("subtitle") or "")[:300],
                        "sections": sections[:6], "keyPoints": _strings(info.get("keyPoints"), 6),
                        "callToAction": str(info.get("callToAction") or "")[:200]},
        "featuredImage": {"concept": " ".join(str(featured.get("concept") or "").split())[:400],
                          "alt": " ".join(str(featured.get("alt") or "").split())[:125]},
        "imageSuggestions": images[:3],
    }


def design_summary(out: Dict[str, Any]) -> str:
    n = len(out["imageSuggestions"])
    return (f"Infografía de {len(out['infographic']['sections'])} secciones e imagen destacada definidas"
            + (f", más {_plural(n, 'imagen sugerida', 'imágenes sugeridas')} dentro del texto." if n else "."))


def infographic_json(out: Dict[str, Any]) -> str:
    return json.dumps(out["infographic"], ensure_ascii=False)
