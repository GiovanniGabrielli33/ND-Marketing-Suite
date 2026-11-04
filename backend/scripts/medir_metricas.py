"""Medición de métricas de calidad y de IA para ND Marketing Suite.

Dos modos, cada uno deja un JSON y una tabla Markdown en metricas_resultados/:

  calidad  Corre las pruebas automáticas con cobertura (las mismas que la CI).
           No llama a ningún servicio externo: Firestore, el LLM y Keycloak
           están simulados en tests/conftest.py.

  ia       Hace llamadas REALES al LLM configurado en .env (LLM_PROVIDER) con
           las mismas funciones que usa la aplicación, N veces, y mide:
             - latencia de un capítulo (generate_chapter_content)
             - largo del capítulo frente al pedido del prompt (800–1500 palabras)
             - latencia de un post de LinkedIn (channel_adapter._write_post)
             - posts con cifras sin respaldo antes y después de la corrección
             - personalización por segmento: % de oraciones adaptadas
               (gemini_service._changed_ratio, umbral MIN_CHANGED_RATIO del código)

Uso (con el stack de docker compose levantado, desde la raíz del repo):

  docker compose exec api python scripts/medir_metricas.py calidad
  docker compose exec api python scripts/medir_metricas.py ia --n 10

El modo ia consume cuota de la API key: cada repetición hace entre 3 y 7
llamadas al modelo (unos 1–2 minutos con Gemini 3.8 Flash).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
OUT_DIR = BACKEND / "metricas_resultados"
sys.path.insert(0, str(BACKEND))


# ── Utilidades ────────────────────────────────────────────────────────────────
def percentile(values, p):
    """Percentil con interpolación lineal (mismo criterio que numpy por defecto)."""
    if not values:
        return None
    xs = sorted(values)
    k = (len(xs) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def resumen(values):
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "promedio": round(statistics.mean(values), 2),
        "p50": round(percentile(values, 50), 2),
        "p95": round(percentile(values, 95), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
    }


def guardar(nombre, datos, tabla_md):
    OUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    jpath = OUT_DIR / f"{nombre}_{stamp}.json"
    mpath = OUT_DIR / f"{nombre}_{stamp}.md"
    jpath.write_text(json.dumps(datos, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    mpath.write_text(tabla_md, encoding="utf-8")
    print(tabla_md)
    print(f"\nResultados guardados en:\n  {jpath}\n  {mpath}")


def contexto():
    commit = "desconocido"
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=BACKEND, capture_output=True,
                                text=True, timeout=10).stdout.strip() or commit
    except Exception:
        pass
    return {
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": commit,
        "python": platform.python_version(),
        "maquina": platform.platform(),
    }


# ── Modo calidad ──────────────────────────────────────────────────────────────
def modo_calidad():
    try:
        import pytest_cov  # noqa: F401
    except ImportError:
        sys.exit("Falta pytest-cov. Instálalo con:  pip install pytest-cov   (la CI lo instala igual)")

    OUT_DIR.mkdir(exist_ok=True)
    cov_json = OUT_DIR / "_coverage.json"
    junit = OUT_DIR / "_junit.xml"
    # Mismas variables que .github/workflows/ci.yml: valores de prueba, nada real.
    env = {**os.environ, "APP_ENV": "test", "GEMINI_API_KEY": "test", "NVIDIA_API_KEY": "test",
           "KEYCLOAK_URL": "http://localhost:8080", "KEYCLOAK_REALM": "nd-marketing", "KEYCLOAK_CLIENT_ID": "test",
           "GOOGLE_CLOUD_PROJECT": "test", "SUPABASE_URL": "http://localhost:54321", "SUPABASE_SERVICE_KEY": "test"}
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-q", "-p", "no:cacheprovider",
         "--cov=app", "--cov-branch", f"--cov-report=json:{cov_json}", f"--junitxml={junit}"],
        cwd=BACKEND, env=env, capture_output=True, text=True)
    dur = time.perf_counter() - t0

    import xml.etree.ElementTree as ET
    suite = ET.parse(junit).getroot()
    suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
    total = int(suite.get("tests", 0))
    fallas = int(suite.get("failures", 0)) + int(suite.get("errors", 0))
    omitidas = int(suite.get("skipped", 0))
    cov = json.loads(cov_json.read_text())["totals"]
    lineas = 100 * cov["covered_lines"] / max(cov["num_statements"], 1)
    ramas = 100 * cov.get("covered_branches", 0) / max(cov.get("num_branches", 0), 1)
    total_cov = cov["percent_covered"]

    datos = {
        "contexto": contexto(),
        "pruebas": {"total": total, "aprobadas": total - fallas - omitidas, "fallidas": fallas,
                    "omitidas": omitidas, "duracion_s": round(dur, 1)},
        "cobertura": {"lineas_pct": round(lineas, 1), "ramas_pct": round(ramas, 1), "total_pct": round(total_cov, 1),
                      "lineas_cubiertas": cov["covered_lines"], "lineas_totales": cov["num_statements"]},
    }
    ok_cov = "Cumple" if lineas >= 80 else "No cumple"
    md = f"""# Métricas de calidad — {datos['contexto']['fecha']} (commit {datos['contexto']['commit']})

| Métrica | Medido | Meta | Fuente de la meta | Estado |
|---|---|---|---|---|
| Pruebas aprobadas | {datos['pruebas']['aprobadas']} / {total} | 100 % | CI del repo (no se integra un PR en rojo) | {'Cumple' if fallas == 0 else 'No cumple'} |
| Cobertura de líneas | {lineas:.1f} % | ≥ 80 % | Quality gate «Sonar way» de SonarQube | {ok_cov} |
| Cobertura de ramas | {ramas:.1f} % | referencia | — | — |
| Cobertura total (líneas + ramas) | {total_cov:.1f} % | referencia | Equivale a la "Coverage" de SonarQube | — |

Duración de la suite: {dur:.1f} s. Archivos crudos: `_junit.xml` y `_coverage.json`.
"""
    if proc.returncode not in (0, 1):
        md += f"\n> Atención: pytest terminó con código {proc.returncode}.\n```\n{proc.stdout[-2000:]}\n{proc.stderr[-1500:]}\n```\n"
    guardar("calidad", datos, md)


# ── Modo IA ───────────────────────────────────────────────────────────────────
LIBRO = {
    "title": "Guía de ventas B2B con inteligencia artificial",
    "description": "Libro para equipos comerciales de empresas B2B en Chile que quieren usar IA para "
                   "prospectar, priorizar oportunidades y acortar el ciclo de venta.",
    "outline": ["Por qué la IA cambia la venta B2B", "Prospección asistida por IA",
                "Priorizar oportunidades con datos", "Medición y mejora continua"],
}
CAPITULO = ("Prospección asistida por IA",
            "Cómo usar IA para encontrar y calificar prospectos, con un proceso paso a paso y errores comunes.")
SEGMENTO = {"industry": "Salud", "companySize": "medium", "role": "Gerente comercial"}
_TAG_RE = re.compile(r"<[^>]+>")


def palabras(html):
    return len(_TAG_RE.sub(" ", html or "").split())


async def una_repeticion(i, gs, ca):
    r = {"rep": i}
    # 1) Capítulo
    t0 = time.perf_counter()
    try:
        cap = await gs.generate_chapter_content(LIBRO["title"], LIBRO["description"], CAPITULO[0], CAPITULO[1],
                                                content_type="long", outline=LIBRO["outline"], position=2)
        r["capitulo_s"] = time.perf_counter() - t0
        r["capitulo_palabras"] = palabras(cap)
    except Exception as e:  # registrar y seguir: una falla también es un dato
        r["capitulo_error"] = f"{type(e).__name__}: {e}"[:300]
        return r

    # 2) Post de LinkedIn desde ese capítulo + control de cifras
    fuente = ca.chapter_source({"title": LIBRO["title"]}, {"title": CAPITULO[0], "content": cap})
    t0 = time.perf_counter()
    try:
        post = (await ca._write_post("linkedin", fuente, "Español", "professional", ""))["content"]
        r["post_s"] = time.perf_counter() - t0
        antes = ca.invented_figures(post, fuente)
        r["post_cifras_antes"] = antes
        if antes:
            corregido = await ca._without_invented_figures(post, fuente, False, "linkedin")
            r["post_cifras_despues"] = ca.invented_figures(corregido, fuente)
        else:
            r["post_cifras_despues"] = []
        r["post_caracteres"] = len(post)
    except Exception as e:
        r["post_error"] = f"{type(e).__name__}: {e}"[:300]

    # 3) Personalización del capítulo a un segmento
    t0 = time.perf_counter()
    try:
        variante = await gs.personalize_content(cap, SEGMENTO)
        r["personalizacion_s"] = time.perf_counter() - t0
        r["personalizacion_cambio"] = gs._changed_ratio(cap, variante)
    except Exception as e:
        r["personalizacion_error"] = f"{type(e).__name__}: {e}"[:300]
    return r


async def modo_ia(n):
    from app.services import channel_adapter as ca
    from app.services import gemini_service as gs

    llm = gs.active_llm()
    if not llm.api_key or llm.api_key.startswith(("your-", "test")):
        sys.exit(f"No hay API key real para {llm.provider} en .env: el modo ia necesita llamar al modelo.")
    print(f"Proveedor: {llm.provider} · modelo: {llm.model} · repeticiones: {n}\n")

    reps = []
    for i in range(1, n + 1):
        t0 = time.perf_counter()
        r = await una_repeticion(i, gs, ca)
        reps.append(r)
        errores = [k for k in r if k.endswith("_error")]
        print(f"  rep {i}/{n}: {time.perf_counter() - t0:.0f} s" + (f"  (errores: {', '.join(errores)})" if errores else ""))

    cap_s = [r["capitulo_s"] for r in reps if "capitulo_s" in r]
    cap_w = [r["capitulo_palabras"] for r in reps if "capitulo_palabras" in r]
    post_s = [r["post_s"] for r in reps if "post_s" in r]
    pers_s = [r["personalizacion_s"] for r in reps if "personalizacion_s" in r]
    pers_c = [100 * r["personalizacion_cambio"] for r in reps if "personalizacion_cambio" in r]
    posts = [r for r in reps if "post_cifras_antes" in r]
    con_cifras = sum(1 for r in posts if r["post_cifras_antes"])
    con_cifras_final = sum(1 for r in posts if r["post_cifras_despues"])
    en_rango = sum(1 for w in cap_w if 800 <= w <= 1500)
    umbral = 100 * gs.MIN_CHANGED_RATIO
    sobre_umbral = sum(1 for c in pers_c if c >= umbral)
    timeout = llm.timeout
    fallos_cap = sum(1 for r in reps if "capitulo_error" in r)
    fallos_pers = sum(1 for r in reps if "personalizacion_error" in r)

    datos = {
        "contexto": {**contexto(), "proveedor": llm.provider, "modelo": llm.model, "repeticiones": n,
                     "timeout_s": timeout, "reintentos": llm.retries},
        "capitulo_latencia_s": resumen(cap_s), "capitulo_palabras": resumen(cap_w),
        "capitulos_en_rango_800_1500": f"{en_rango}/{len(cap_w)}", "capitulos_fallidos": fallos_cap,
        "post_latencia_s": resumen(post_s),
        "posts_con_cifras_sin_respaldo": {"antes_correccion": f"{con_cifras}/{len(posts)}",
                                          "despues_correccion": f"{con_cifras_final}/{len(posts)}"},
        "personalizacion_latencia_s": resumen(pers_s), "personalizacion_cambio_pct": resumen(pers_c),
        "personalizacion_sobre_umbral": f"{sobre_umbral}/{len(pers_c)}", "personalizaciones_fallidas": fallos_pers,
        "repeticiones": reps,
    }

    def fila(nombre, med, meta, fuente, ok):
        return f"| {nombre} | {med} | {meta} | {fuente} | {'Cumple' if ok else 'No cumple'} |"

    cs, ps, pc = datos["capitulo_latencia_s"], datos["post_latencia_s"], datos["personalizacion_cambio_pct"]
    filas = []
    if cs.get("n"):
        filas.append(fila("Latencia capítulo (p95)", f"{cs['p95']} s (prom. {cs['promedio']} s, máx. {cs['max']} s)",
                          f"< {timeout:.0f} s", "Timeout configurado en app/config.py", cs["max"] < timeout))
        filas.append(fila("Disponibilidad de generación", f"{len(cap_s)}/{n} capítulos sin error", "100 %",
                          "Ningún capítulo debe quedar a medias (fix 21-oct)", fallos_cap == 0))
        filas.append(fila("Largo del capítulo", f"{en_rango}/{len(cap_w)} en rango (prom. {datos['capitulo_palabras']['promedio']:.0f} palabras)",
                          "800–1500 palabras", "Instrucción del prompt (CONTENT_LENGTH['long'])", en_rango == len(cap_w)))
    if ps.get("n"):
        filas.append(fila("Latencia post LinkedIn (p95)", f"{ps['p95']} s", f"< {timeout:.0f} s",
                          "Timeout configurado en app/config.py", ps["max"] < timeout))
        filas.append(fila("Posts con cifras sin respaldo", f"{con_cifras}/{len(posts)} antes → {con_cifras_final}/{len(posts)} después",
                          "0 después de corregir", "Regla del prompt: no inventar cifras (RF-MKT-08)", con_cifras_final == 0))
    if pc.get("n"):
        filas.append(fila("Oraciones adaptadas por segmento", f"{pc['promedio']:.0f} % prom. (mín. {pc['min']:.0f} %)",
                          f"≥ {umbral:.0f} %", "MIN_CHANGED_RATIO en gemini_service.py", pc["min"] >= umbral))
    if pc.get("n") or fallos_pers:
        intentos = len(pc_list := pers_c) + fallos_pers
        filas.append(fila("Variantes por segmento entregadas", f"{len(pc_list)}/{intentos} (rechazadas por validación: {fallos_pers})",
                          "100 %", "Validación de personalize_content (hasta 3 intentos)", fallos_pers == 0))

    md = f"""# Métricas de IA — {datos['contexto']['fecha']} (commit {datos['contexto']['commit']})

Proveedor **{llm.provider}**, modelo **{llm.model}**, **{n} repeticiones**, timeout {timeout:.0f} s, {llm.retries} reintentos.
Libro de prueba: "{LIBRO['title']}" · segmento: {SEGMENTO['industry']}, mediana empresa, {SEGMENTO['role']}.

| Métrica | Medido | Meta | Fuente de la meta | Estado |
|---|---|---|---|---|
""" + "\n".join(filas) + """

Notas: los lineamientos de marca no se aplican en esta medición (se activan dentro de los workers de Celery).
Las latencias incluyen los reintentos automáticos si hubo errores transitorios. Detalle por repetición en el JSON.
"""
    guardar("ia", datos, md)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("calidad", help="pruebas automáticas y cobertura (sin servicios externos)")
    p_ia = sub.add_parser("ia", help="latencia y calidad de la IA con llamadas reales al LLM")
    p_ia.add_argument("--n", type=int, default=10, help="repeticiones (por defecto 10)")
    args = ap.parse_args()
    if args.modo == "calidad":
        modo_calidad()
    else:
        asyncio.run(modo_ia(max(1, args.n)))


if __name__ == "__main__":
    main()
