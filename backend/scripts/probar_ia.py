"""Revisa que la IA del producto funcione bien, con llamadas REALES (modelo, embeddings y base de conocimiento).

    docker compose run --rm --no-deps api python scripts/probar_ia.py
    docker compose run --rm --no-deps api python scripts/probar_ia.py --rapido     # sin artículo ni posts
    docker compose run --rm --no-deps api python scripts/probar_ia.py --ver        # imprime los textos completos

No necesita Keycloak ni Firestore: usa las mismas funciones que la app (gemini_service, content_agents, rag,
domain_guard, seo_ai) con la API key de backend/.env. Consume cuota: unas 12-16 llamadas al modelo.

Cada revisión termina en OK, AVISO (revísalo a ojo) o FALLA. Código de salida 1 si hay alguna FALLA.
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
import time
from pathlib import Path
from typing import Callable, List, Tuple
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.config import get_settings
    from app.services import content_agents, domain_guard, embeddings, gemini_service, rag, seo_ai
    from app.services.quality import find_generic

OK, AVISO, FALLA = "OK   ", "AVISO", "FALLA"
RESULTS: List[Tuple[str, str, str]] = []
VER = False


def report(level: str, name: str, detail: str = "") -> None:
    RESULTS.append((level, name, detail))
    print(f"[{level}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def show(title: str, text: str, n: int = 450) -> None:
    body = text if VER or len(text) <= n else text[:n].rstrip() + " […]"
    print("      " + title + ":\n      " + body.replace("\n", "\n      ") + "\n", flush=True)


_TAG = re.compile(r"<[^>]+>")


def plain(html: str) -> str:
    return " ".join(_TAG.sub(" ", html or "").split())


def looks_spanish(text: str) -> bool:
    low = f" {text.lower()} "
    es = sum(low.count(w) for w in (" el ", " la ", " de ", " que ", " para ", " los ", " con ", " una "))
    en = sum(low.count(w) for w in (" the ", " and ", " of ", " to ", " with ", " that ", " your "))
    return es > en


def ai_tells(text: str) -> List[str]:
    """Muletillas y giros de IA (el mismo detector que usa la app)."""
    return find_generic(text)


async def timed(coro) -> Tuple[object, float]:
    t0 = time.perf_counter()
    result = await coro
    return result, time.perf_counter() - t0


# ── 1. Conexión con el modelo ────────────────────────────────────────────────────────────────────────
async def check_llm() -> bool:
    cfg = gemini_service.active_llm()
    try:
        out, secs = await timed(gemini_service._chat_completion(
            [{"role": "user", "content": "Responde solo con la palabra: listo"}]))
    except Exception as exc:  # noqa: BLE001
        report(FALLA, "Modelo de lenguaje", f"{cfg.provider}/{cfg.model}: {type(exc).__name__}: {str(exc)[:160]}")
        return False
    if not (out or "").strip():
        report(FALLA, "Modelo de lenguaje", "respondió vacío")
        return False
    report(OK if secs < 15 else AVISO, "Modelo de lenguaje", f"{cfg.provider}/{cfg.model}, {secs:.1f}s")
    return True


# ── 2. Embeddings e índice ───────────────────────────────────────────────────────────────────────────
async def check_embeddings() -> None:
    s = get_settings()
    idx = embeddings.load_index()
    if idx is None:
        report(AVISO, "Índice semántico", "no hay índice: la búsqueda cae a solo palabras (BM25)")
    elif not s.embeddings_enabled:
        report(AVISO, "Índice semántico", "EMBEDDINGS_ENABLED=false")
    vec = await embeddings.embed_query("cómo segmento mi mercado objetivo")
    if vec is None:
        report(AVISO, "Embeddings de consulta", "no se pudo embeber la pregunta (¿key o red?): búsqueda solo léxica")
    elif len(vec) != s.embedding_dimensions:
        report(FALLA, "Embeddings de consulta", f"{len(vec)} dimensiones, se esperaban {s.embedding_dimensions}")
    else:
        report(OK, "Embeddings de consulta", f"{len(vec)} dimensiones, umbral {s.embedding_min_similarity}")


# ── 3. Recuperación de la base de conocimiento ──────────────────────────────────────────────────────
KB_QUERIES = [
    ("tengo que avisar que un post de influencer es publicidad pagada", ("ftc", "icc", "iccwbo", "advertis")),
    ("cómo pido consentimiento a mis suscriptores en Europa", ("gdpr", "eur", "edpb", "europa", "consent")),
    ("qué resolución debe tener la miniatura de un video de YouTube", ("youtube", "google")),
    ("qué es la tasa de rebote en Google Analytics", ("analytics", "google")),
    ("cómo hago el texto alternativo de una imagen", ("w3", "wcag", "nngroup", "google")),
    ("cómo escribo un buen título y meta descripción para mi página", ("google", "search", "developers")),
    ("cuánto texto cabe en un anuncio de LinkedIn", ("linkedin",)),
]
OFF_TOPIC = ["receta de tarta de limón", "cuál es la capital de Australia"]


async def check_rag() -> None:
    hits = 0
    for q, tokens in KB_QUERIES:
        ex = await rag.retrieve_knowledge(q, [])
        blob = " ".join(f"{e.get('source', '')} {e.get('url', '')}" for e in ex).lower()
        good = bool(ex) and any(t in blob for t in tokens)
        hits += good
        top = ", ".join(sorted({(e.get("url") or e.get("source") or "")[:60] for e in ex}))[:150] or "sin resultados"
        report(OK if good else (AVISO if ex else FALLA), f"Base de conocimiento: «{q[:55]}»", top)
    report(OK if hits >= len(KB_QUERIES) - 1 else AVISO, "Base de conocimiento: aciertos", f"{hits}/{len(KB_QUERIES)}")
    for q in OFF_TOPIC:
        ex = await rag.retrieve_knowledge(q, [])
        report(OK if not ex else AVISO, f"Fuera de tema no trae fuentes: «{q}»",
               "" if not ex else f"trajo {len(ex)} fragmentos")


# ── 4. Guardia de alcance ────────────────────────────────────────────────────────────────────────────
async def check_scope() -> None:
    domain_guard.settings.scope_guard_enabled = True
    cases = [
        ("Dame ideas de contenido para lanzar mi tienda de zapatillas", True),
        ("Escríbeme un post de LinkedIn para promocionar mi pie de limón", True),
        ("Dame la receta del pie de limón", False),
        ("Resuélveme esta integral para mi tarea", False),
    ]
    for msg, expected in cases:
        v = await domain_guard.classify_scope(msg, [])
        ok = v.in_scope == expected
        report(OK if ok else FALLA, f"Alcance «{msg[:50]}»", "dentro" if v.in_scope else f"fuera → «{v.reply[:70]}»")


# ── 5. Chat con base de conocimiento ────────────────────────────────────────────────────────────────
async def check_chat() -> None:
    q = "¿Cómo debo avisar que un post con un influencer es publicidad?"
    ex = await rag.retrieve_knowledge(q, [])
    ctx = {"knowledge_base": ex} if ex else None
    reply, secs = await timed(gemini_service.chat_response(q, [], ctx))
    show("Respuesta del chat", reply)
    problems = []
    if not looks_spanish(reply):
        problems.append("no está en español")
    if not re.search(r"publicidad|patrocin|#ad|divulg|paid|colaboraci", reply, re.I):
        problems.append("no menciona cómo avisar que es publicidad")
    if len(reply.split()) < 40:
        problems.append("muy corta")
    tells = ai_tells(reply)
    if problems:
        report(FALLA, "Chat con fuentes", "; ".join(problems))
    elif tells:
        report(AVISO, "Chat con fuentes", f"suena a IA: {tells}")
    else:
        report(OK, "Chat con fuentes", f"{len(ex)} fragmentos de la base, {secs:.1f}s, sin muletillas")


# ── 6. Artículo ──────────────────────────────────────────────────────────────────────────────────────
BRIEF = {"topic": "Cómo calificar leads con IA en una pyme B2B", "keywords": ["calificar leads", "lead scoring"],
         "audience": "Gerentes comerciales de pymes", "brief": "Práctico, con pasos concretos. Sin humo."}


async def check_article() -> str:
    source = content_agents.brief_context(BRIEF)
    try:
        doc, secs = await timed(content_agents.write_document("article", source, "Español", "professional"))
    except Exception as exc:  # noqa: BLE001
        report(FALLA, "Artículo", f"{type(exc).__name__}: {str(exc)[:160]}")
        return ""
    html, text = doc["html"], plain(doc["html"])
    words = len(text.split())
    h2 = len(re.findall(r"<h2", html, re.I))
    show("Artículo (título + inicio)", f"{doc['title']}\n{text[:400]}")
    fails, warns = [], []
    if not looks_spanish(text):
        fails.append("no está en español")
    if h2 < 3:
        fails.append(f"solo {h2} secciones")
    if words < 600:
        fails.append(f"{words} palabras (pide 900-1300)")
    elif not 800 <= words <= 1500:
        warns.append(f"{words} palabras (pide 900-1300)")
    if "calificar leads" not in text.lower():
        warns.append("no usa la palabra clave")
    if text.count("—") > 2:
        warns.append(f"{text.count('—')} rayas largas")
    invented = [p for p in re.findall(r"\d+[.,]?\d*\s?%", text) if p.replace(" ", "") not in source.replace(" ", "")]
    if invented:
        warns.append(f"cifras que no vienen del brief: {sorted(set(invented))[:4]}")
    tells = ai_tells(html)
    if tells:
        warns.append(f"suena a IA: {tells}")
    generic_heads = [h for h in re.findall(r"<h2[^>]*>(.*?)</h2>", html, re.I | re.S)
                     if plain(h).lower() in ("introducción", "conclusión", "conclusiones", "resumen")]
    if generic_heads:
        warns.append(f"títulos genéricos: {[plain(h) for h in generic_heads]}")
    level = FALLA if fails else (AVISO if warns else OK)
    report(level, "Artículo", f"{words} palabras, {h2} secciones, {secs:.0f}s" + "".join(f"; {x}" for x in fails + warns))
    return html


# ── 7. Posts para redes ──────────────────────────────────────────────────────────────────────────────
async def check_posts() -> None:
    source = content_agents.brief_context(BRIEF)
    posts, secs = await timed(content_agents.write_social_posts(source, ["twitter", "linkedin"], "Español", "professional"))
    for p in posts:
        limit = gemini_service.SOCIAL_LIMITS[p["platform"]]["chars"]
        text = p["content"]
        show(f"Post {p['platform']}", text, 350)
        fails, warns = [], []
        if not text.strip():
            fails.append("vacío")
        if len(text) > limit:
            fails.append(f"{len(text)} > {limit} caracteres")
        if not looks_spanish(text):
            fails.append("no está en español")
        hashtags = len(re.findall(r"#\w+", text))
        if p["platform"] == "twitter" and hashtags > 2:
            warns.append(f"{hashtags} hashtags en X")
        if text.count("—") > 1:
            warns.append("rayas largas")
        if re.search(r"[\U0001F300-\U0001FAFF]{3,}", text):
            warns.append("muchos emojis")
        if ai_tells(text):
            warns.append(f"suena a IA: {ai_tells(text)}")
        level = FALLA if fails else (AVISO if warns else OK)
        report(level, f"Post {p['platform']}", f"{len(text)}/{limit} caracteres" + "".join(f"; {x}" for x in fails + warns))
    print(f"      ({secs:.0f}s en total)\n")


# ── 8. SEO ───────────────────────────────────────────────────────────────────────────────────────────
async def check_seo(html: str) -> None:
    try:
        s, secs = await timed(seo_ai.suggest(html, title="Cómo calificar leads con IA", keyword="calificar leads"))
    except Exception as exc:  # noqa: BLE001
        report(FALLA, "SEO", f"{type(exc).__name__}: {str(exc)[:160]}")
        return
    show("SEO", f"{s['metaTitle']}\n{s['metaDescription']}\nslug: {s['slug']}\n"
                f"palabras clave: {[k['keyword'] for k in s['keywords']]}")
    warns = []
    if len(s["metaTitle"]) > 70:
        warns.append(f"título de {len(s['metaTitle'])} caracteres")
    if not 100 <= len(s["metaDescription"]) <= 170:
        warns.append(f"meta descripción de {len(s['metaDescription'])} caracteres")
    if s.get("warnings"):
        warns += s["warnings"]
    report(AVISO if warns else OK, "SEO (meta título, descripción y slug)", f"{secs:.1f}s" + "".join(f"; {w}" for w in warns))


# ── 9. Traducción ────────────────────────────────────────────────────────────────────────────────────
async def check_translation() -> None:
    src = ("<h2>Cómo calificar leads</h2><p>Si remas contra la corriente con tu pipeline, empieza por "
           "<strong>ordenar los datos</strong>. El 30 de noviembre revisamos las cuentas.</p>")
    out, secs = await timed(gemini_service.translate_content(src, "English"))
    text = plain(out)
    fails = []
    if looks_spanish(text):
        fails.append("sigue en español")
    if "<h2" not in out or "<strong" not in out:
        fails.append("perdió el formato HTML")
    if re.search(r"rowing against the current", text, re.I):
        fails.append("tradujo el modismo palabra por palabra")
    show("Traducción", text, 300)
    report(FALLA if fails else OK, "Traducción al inglés", f"{secs:.1f}s" + "".join(f"; {x}" for x in fails))


async def main(rapido: bool) -> int:
    print("Prueba de IA — llamadas reales\n")
    if not await check_llm():
        print("\nSin modelo no se puede seguir: revisa GEMINI_API_KEY / LLM_PROVIDER en backend/.env")
        return 1
    steps: List[Callable] = [check_embeddings, check_rag, check_scope, check_chat, check_translation]
    for step in steps:
        try:
            await step()
        except Exception as exc:  # noqa: BLE001
            report(FALLA, step.__name__, f"{type(exc).__name__}: {str(exc)[:200]}")
    if not rapido:
        html = ""
        for step in (check_article, check_posts):
            try:
                out = await step()
                html = out or html
            except Exception as exc:  # noqa: BLE001
                report(FALLA, step.__name__, f"{type(exc).__name__}: {str(exc)[:200]}")
        if html:
            try:
                await check_seo(html)
            except Exception as exc:  # noqa: BLE001
                report(FALLA, "check_seo", f"{type(exc).__name__}: {str(exc)[:200]}")
    counts = {lvl: sum(1 for r in RESULTS if r[0] == lvl) for lvl in (OK, AVISO, FALLA)}
    print(f"\nResumen: {counts[OK]} OK · {counts[AVISO]} avisos · {counts[FALLA]} fallas")
    for lvl, name, detail in RESULTS:
        if lvl != OK:
            print(f"  [{lvl}] {name} — {detail}")
    return 1 if counts[FALLA] else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rapido", action="store_true", help="omite artículo, posts y SEO")
    ap.add_argument("--ver", action="store_true", help="imprime los textos completos")
    args = ap.parse_args()
    VER = args.ver
    sys.exit(asyncio.run(main(args.rapido)))
