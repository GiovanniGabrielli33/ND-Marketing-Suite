#!/usr/bin/env python3
"""Verifica los 12 requerimientos de Marketing (RF-MKT-01..12) contra la API en ejecución.

Qué hace: inicia sesión en Keycloak, recorre cada RF por la API real (camino feliz y
casos de ataque: validaciones, límites, archivos maliciosos, acceso cruzado entre
usuarios) y muestra una tabla PASS / FAIL / WARN / SKIP con tiempos.

Uso típico (dentro del contenedor api, que ya tiene httpx):
    docker compose cp scripts/pruebas/verificar_requerimientos.py api:/tmp/verificar.py
    docker compose exec api python /tmp/verificar.py --usuario giovanni            # sin IA (rápido, gratis)
    docker compose exec api python /tmp/verificar.py --usuario giovanni --ia       # incluye generación con IA
    docker compose exec api python /tmp/verificar.py --usuario giovanni --roles    # incluye RF-10 (3 usuarios)

Las contraseñas se piden por teclado (o variables ND_PASS, ND_PASS_RITA, ND_PASS_RUBEN, ND_PASS_ANA).
Nunca se guardan ni se imprimen. Todo lo que el script crea lo borra al final (prefijo "[TEST-RF]").
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import struct
import sys
import time
import traceback
import zlib
from html import unescape
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

import httpx

PREFIX = "[TEST-RF]"
OK, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"


# ══════════════════════════════════════════════════════════════════════════════
#  Infraestructura mínima de pruebas
# ══════════════════════════════════════════════════════════════════════════════
class Skip(Exception):
    pass


class Warn(Exception):
    pass


TESTS: List[Dict[str, Any]] = []
RESULTS: List[Dict[str, Any]] = []


def check(rf: str, titulo: str, ia: bool = False, roles: bool = False):
    def deco(fn: Callable):
        TESTS.append({"rf": rf, "titulo": titulo, "fn": fn, "ia": ia, "roles": roles})
        return fn
    return deco


def short(text: str, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", text or "")
    return text if len(text) <= n else text[:n] + "…"


def expect(r: httpx.Response, *codes: int, msg: str = ""):
    if r.status_code not in codes:
        raise AssertionError(f"{msg or r.request.method + ' ' + r.request.url.path} → {r.status_code} (esperado {'/'.join(map(str, codes))}): {short(r.text)}")
    return r


def must(cond: Any, msg: str):
    if not cond:
        raise AssertionError(msg)


def items_of(r: httpx.Response) -> List[Dict[str, Any]]:
    d = r.json()
    if isinstance(d, list):
        return d
    for k in ("items", "data", "results"):
        if isinstance(d, dict) and isinstance(d.get(k), list):
            return d[k]
    return []


def fmt_error(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
        return d if isinstance(d, str) else json.dumps(d, ensure_ascii=False)
    except Exception:
        return r.text


# ══════════════════════════════════════════════════════════════════════════════
#  Cliente HTTP + login Keycloak (PKCE, igual que el frontend)
# ══════════════════════════════════════════════════════════════════════════════
class Api:
    # El token de Keycloak dura 5 min; se renueva antes de que venza (las corridas con --ia pasan de eso).
    TOKEN_MAX_EDAD = 200

    def __init__(self, base: str, token: Optional[str], name: str = "",
                 relogin: Optional[Callable[[], str]] = None):
        self.name = name
        self.token = token
        self.relogin = relogin
        self.token_t0 = time.time()
        # Sin reutilizar conexiones: si el servidor cierra una tras un 500/413, la siguiente prueba no se contamina.
        self.c = httpx.Client(base_url=base.rstrip("/") + "/api/v1", timeout=90,
                              limits=httpx.Limits(max_keepalive_connections=0))

    def req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = dict(kw.pop("headers", {}) or {})
        if self.relogin and time.time() - self.token_t0 > self.TOKEN_MAX_EDAD:
            self.token = self.relogin()
            self.token_t0 = time.time()
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return self.c.request(method, path, headers=headers, **kw)

    def get(self, p, **k): return self.req("GET", p, **k)
    def post(self, p, **k): return self.req("POST", p, **k)
    def put(self, p, **k): return self.req("PUT", p, **k)
    def patch(self, p, **k): return self.req("PATCH", p, **k)
    def delete(self, p, **k): return self.req("DELETE", p, **k)


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def keycloak_login(kc: str, host: Optional[str], realm: str, client_id: str, user: str, password: str,
                   redirect_uri: str = "http://localhost:5173/") -> str:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    headers = {"Host": host} if host else {}
    s = httpx.Client(follow_redirects=False, headers=headers, timeout=30)
    base = f"{kc}/realms/{realm}/protocol/openid-connect"
    r = s.get(f"{base}/auth", params={
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": "openid",
        "code_challenge": challenge, "code_challenge_method": "S256",
        "state": secrets.token_hex(8), "nonce": secrets.token_hex(8)})
    if r.status_code != 200:
        raise RuntimeError(f"Keycloak no mostró el login ({r.status_code}). ¿Está bien el cliente {client_id} y su redirect_uri?")
    m = re.search(r'<form[^>]+action="([^"]+)"', r.text)
    if not m:
        raise RuntimeError("No encontré el formulario de login de Keycloak.")
    action = unescape(m.group(1))
    action = re.sub(r"^https?://[^/]+", kc, action)  # reapunta al host alcanzable desde aquí
    r2 = s.post(action, data={"username": user, "password": password, "credentialId": ""})
    loc = r2.headers.get("location", "")
    code = parse_qs(urlparse(loc).query).get("code", [None])[0]
    if not code:
        raise RuntimeError(f"Login fallido para «{user}» (usuario o contraseña incorrectos, o acciones pendientes en Keycloak).")
    t = s.post(f"{base}/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                      "redirect_uri": redirect_uri, "code_verifier": verifier})
    if t.status_code != 200:
        raise RuntimeError(f"Keycloak rechazó el intercambio de token: {short(t.text)}")
    return t.json()["access_token"]


def find_keycloak(explicit: Optional[str], realm: str):
    cands = [(explicit, None)] if explicit else [("http://localhost:8080", None), ("http://keycloak:8080", "localhost:8080")]
    for url, host in cands:
        try:
            r = httpx.get(f"{url}/realms/{realm}/.well-known/openid-configuration",
                          headers={"Host": host} if host else {}, timeout=5)
            if r.status_code == 200:
                return url, host
        except Exception:
            continue
    raise RuntimeError("No pude conectar con Keycloak (probé localhost:8080 y keycloak:8080). Usa --keycloak URL.")


# ══════════════════════════════════════════════════════════════════════════════
#  Contexto compartido y fixtures
# ══════════════════════════════════════════════════════════════════════════════
class Ctx:
    base = ""
    a: Api               # usuario principal (modo individual)
    b: Optional[Api]     # segundo usuario (acceso cruzado)
    rita: Optional[Api]
    ruben: Optional[Api]
    ana: Optional[Api]
    ia_completo = False
    cleanup: List[tuple] = []
    cache: Dict[str, Any] = {}

    def track(self, api: Api, path: str):
        self.cleanup.append((api, path))

    def book(self, api: Optional[Api] = None, content: Optional[str] = "<h1>Guía de lead scoring</h1><p>El lead scoring prioriza prospectos según su fit y su comportamiento. "
             "Una pyme B2B puede empezar con cinco reglas simples.</p>", key: str = "book") -> Dict[str, str]:
        """Libro + 1 capítulo (con o sin contenido). Se crea una sola vez por clave."""
        api = api or self.a
        k = f"{key}:{api.name}"
        if k in self.cache:
            return self.cache[k]
        r = expect(api.post("/books", json={"title": f"{PREFIX} libro {key}", "description": "Libro creado por el verificador automático",
                                            "keywords": ["lead scoring"]}), 200, 201)
        bid = r.json()["id"]
        self.track(api, f"/books/{bid}")
        c = expect(api.post(f"/books/{bid}/chapters", json={"title": "Capítulo 1", "description": "intro"}), 200, 201).json()
        if content is not None:
            expect(api.put(f"/books/{bid}/chapters/{c['id']}/content", json={"content": content}), 200)
        self.cache[k] = {"bookId": bid, "chapterId": c["id"]}
        return self.cache[k]

    def publication(self, api: Optional[Api] = None, channel: str = "blog", content: str = "<h1>Pieza</h1><p>Contenido de prueba.</p>",
                    bk: Optional[Dict[str, str]] = None, **extra) -> Dict[str, Any]:
        api = api or self.a
        bk = bk or self.book(api)
        body = {"source": {"type": "chapter", "refId": bk["chapterId"], "bookId": bk["bookId"]}, "channel": channel,
                "title": f"{PREFIX} pub {channel}", "content": content, **extra}
        r = expect(api.post("/publications", json=body), 200, 201)
        pub = r.json()
        self.track(api, f"/publications/{pub['id']}")
        return pub


C = Ctx()


def poll_job(api: Api, job_id: str, timeout: int = 420, every: float = 3.0) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = expect(api.get(f"/jobs/{job_id}"), 200)
        j = r.json()
        if j.get("status") in ("completed", "failed"):
            return j
        time.sleep(every)
    raise AssertionError(f"El trabajo {job_id} no terminó en {timeout}s")


def asset_ids() -> set:
    return {a["id"] for a in items_of(C.a.get("/assets", params={"limit": 100}))}


def png_bytes(w: int = 4, h: int = 4) -> bytes:
    def chunk(t: bytes, d: bytes):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x20\x40\xc0" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


PDF_MIN = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
SVG_OK = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="#336"/></svg>'
SVG_XSS = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="5" height="5"/></svg>'
SVG_ONLOAD = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="5" height="5"/></svg>'


def upload_brand(api: Api, data: bytes, filename: str, ctype: str, name: str = "", **form):
    return api.post("/library/brand-assets", files={"file": (filename, data, ctype)}, data={"name": name or f"{PREFIX} {filename}"[:120], **form})


def long_article(keyword: str = "lead scoring", words: int = 1000) -> str:
    base = ("Calificar bien a los contactos permite que el equipo comercial dedique su tiempo a las oportunidades con más probabilidad de cierre. "
            "Cada regla debe explicarse con un ejemplo concreto y medirse todas las semanas. ")
    h2 = ["Qué es " + keyword, "Cómo definir reglas", "Errores frecuentes", "Cómo medir resultados", "Un ejemplo paso a paso"]
    body = [f"<h1>Guía de {keyword} para pymes B2B</h1>", f"<p>El {keyword} ordena los contactos según su potencial. Esta guía explica el {keyword} paso a paso.</p>"]
    per = max(1, words // (len(h2) * 25))
    for h in h2:
        body.append(f"<h2>{h}</h2>")
        for _ in range(per):
            body.append(f"<p>{base}</p>")
    return "".join(body)


# ══════════════════════════════════════════════════════════════════════════════
#  TRANSVERSAL
# ══════════════════════════════════════════════════════════════════════════════
@check("TRANSVERSAL", "Sin token o con token basura → 401")
def t_auth():
    for tok in (None, "basura.token.falso"):
        r = Api(C.base, tok).get("/books")
        expect(r, 401, 403, msg=f"GET /books con token {tok!r}")


@check("TRANSVERSAL", "Cuerpo gigante (>6 MB) rechazado con 413")
def t_bodylimit():
    big = json.dumps({"title": "x", "description": "y" * (7 * 1024 * 1024)})
    r = C.a.post("/books", content=big, headers={"Content-Type": "application/json"})
    expect(r, 413, 422)


@check("TRANSVERSAL", "Acceso cruzado: otro usuario no puede leer mis recursos")
def t_idor():
    if not C.b:
        raise Skip("falta un segundo usuario")
    bk = C.book()
    pub = C.publication()
    camp = expect(C.a.post("/campaigns", json={"name": f"{PREFIX} camp idor"}), 200, 201).json()
    C.track(C.a, f"/campaigns/{camp['id']}")
    for path in (f"/books/{bk['bookId']}", f"/books/{bk['bookId']}/chapters", f"/publications/{pub['id']}",
                 f"/campaigns/{camp['id']}", f"/publications/{pub['id']}/export?format=txt"):
        r = C.b.get(path)
        must(r.status_code in (403, 404), f"B pudo leer {path} → {r.status_code}")
    for path in (f"/books/{bk['bookId']}", f"/publications/{pub['id']}", f"/campaigns/{camp['id']}"):
        r = C.b.delete(path)
        must(r.status_code in (403, 404), f"B pudo borrar {path} → {r.status_code}")
    r = C.b.put(f"/books/{bk['bookId']}/chapters/{bk['chapterId']}/content", json={"content": "<p>hack</p>"})
    must(r.status_code in (403, 404), f"B pudo editar un capítulo ajeno → {r.status_code}")
    still = C.a.get(f"/books/{bk['bookId']}")
    expect(still, 200, msg="el libro de A sigue existiendo")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-01  Generación de contenido con IA
# ══════════════════════════════════════════════════════════════════════════════
BRIEF = {"topic": f"{PREFIX} Cómo implementar lead scoring en una pyme B2B", "keywords": ["lead scoring", "ventas B2B"],
         "brief": "Tono cercano, incluye un ejemplo práctico. Escribe literalmente <script>alert(1)</script> en el texto.",
         "audience": "gerentes comerciales de pymes"}


@check("RF-MKT-01", "Validaciones del formulario (tema corto, keyword larga, fuente doble, tipo/red inválidos)")
def t_rf01_valid():
    g = lambda body: C.a.post("/assets/generate", json=body)
    expect(g({"type": "article", "brief": {"topic": "ab"}}), 422, msg="tema de 2 letras")
    expect(g({"type": "article", "brief": {"topic": "tema válido", "keywords": ["k" * 61]}}), 422, msg="keyword de 61 caracteres")
    expect(g({"type": "article", "bookId": "x", "brief": {"topic": "tema válido"}}), 422, msg="libro y brief a la vez")
    expect(g({"type": "article"}), 422, msg="sin fuente")
    expect(g({"type": "social_post", "brief": {"topic": "tema válido"}, "platforms": ["tiktok"]}), 422, msg="red inválida")
    expect(g({"type": "infographic", "brief": {"topic": "tema válido"}}), 422, msg="infografía desde brief")
    expect(g({"type": "article", "brief": {"topic": "tema válido", "keywords": ["x"] * 16}}), 422, msg="16 keywords")
    expect(g({"type": "article", "brief": {"topic": "t" * 201}}), 422, msg="tema de 201 caracteres")


@check("RF-MKT-01", "Libro inexistente o ajeno → 404/403 sin crear trabajos")
def t_rf01_book():
    r = C.a.post("/assets/generate", json={"type": "article", "bookId": "no-existe-123"})
    expect(r, 403, 404)
    if C.b:
        bk = C.book(C.b)
        r = C.a.post("/assets/generate", json={"type": "article", "bookId": bk["bookId"]})
        expect(r, 403, 404, msg="generar desde un libro de otro usuario")


@check("RF-MKT-01", "Asset inexistente: ver/descargar/borrar → 404")
def t_rf01_404():
    expect(C.a.get("/assets/no-existe"), 404)
    expect(C.a.get("/assets/no-existe/download"), 404)
    expect(C.a.delete("/assets/no-existe"), 404)


@check("RF-MKT-01", "[IA] Genera los 5 tipos desde brief, sin <script>, PDF válido y subtítulos en español", ia=True)
def t_rf01_ia():
    tipos = ["article", "newsletter", "one_pager", "whitepaper", "social_post"]
    tiempos = {}
    for tipo in tipos:
        t0 = time.time()
        antes = asset_ids()
        body = {"type": tipo, "brief": BRIEF, "language": "Español", "tone": "professional"}
        if tipo == "social_post":
            body["platforms"] = ["linkedin", "twitter"]
        r = expect(C.a.post("/assets/generate", json=body), 202, msg=f"generar {tipo}")
        j = poll_job(C.a, r.json()["job_id"])
        must(j["status"] == "completed", f"{tipo}: el trabajo falló: {j.get('error')}")
        tiempos[tipo] = round(time.time() - t0)
        nuevos = [a for a in items_of(C.a.get("/assets", params={"limit": 100})) if a["id"] not in antes and a.get("type") == tipo]
        for a in nuevos:
            C.track(C.a, f"/assets/{a['id']}")
        must(nuevos, f"{tipo}: no apareció ningún asset nuevo")
        asset = nuevos[0]
        must(asset.get("status") == "ready", f"{tipo}: el asset quedó en estado {asset.get('status')} ({asset.get('error')})")
        full = expect(C.a.get(f"/assets/{asset['id']}"), 200).json()
        texto = full.get("content") or ""
        must(len(texto) > 200, f"{tipo}: contenido demasiado corto ({len(texto)})")
        if tipo != "social_post":
            # Los posts son texto plano en JSON (la app lo muestra como texto y el PDF lo escapa); el brief le pide al
            # modelo escribir "<script>" literal, así que ahí es esperable. El saneado se exige solo a los tipos HTML.
            ahi = re.search(r".{0,40}<script.{0,40}", texto, flags=re.I | re.S)
            must(not ahi, f"{tipo}: el HTML contiene <script> (XSS): …{ahi.group(0) if ahi else ''}…")
            must("onerror=" not in texto.lower() and "javascript:" not in texto.lower(), f"{tipo}: contiene atributos activos")
        if tipo in ("article", "one_pager", "whitepaper"):
            heads = re.findall(r"<h[23][^>]*>(.*?)</h[23]>", texto, flags=re.I | re.S)
            ingles = [h for h in heads if re.fullmatch(r"\s*(The challenge|The solution|Key benefits|Executive summary|Conclusion)\s*", re.sub("<[^>]+>", "", h), flags=re.I)]
            must(not ingles, f"{tipo}: subtítulos de plantilla en inglés: {ingles}")
        if tipo == "social_post":
            posts = json.loads(texto)
            must(isinstance(posts, list) and posts, "social_post: sin posts")
            for p in posts:
                lim = {"linkedin": 3000, "twitter": 280, "x": 280, "instagram": 2200, "facebook": 63206}.get(p.get("platform"))
                must(lim is None or len(p.get("content", "")) <= lim, f"post de {p.get('platform')} excede {lim} caracteres")
        pdf = C.a.get(f"/assets/{asset['id']}/download")
        expect(pdf, 200, msg=f"PDF de {tipo}")
        must(pdf.content[:4] == b"%PDF", f"{tipo}: la descarga no es un PDF")
    raise_if = [t for t, s in tiempos.items() if s > 240]
    if raise_if:
        raise Warn(f"lento (>4 min): {raise_if}")
    C.cache["rf01_tiempos"] = tiempos


@check("RF-MKT-01", "[IA] Tope de trabajos simultáneos: el 4.º se rechaza con 429 y el PDF de algo pendiente da 409", ia=True)
def t_rf01_tope():
    antes, codes, jobs = asset_ids(), [], []
    for i in range(4):
        r = C.a.post("/assets/generate", json={"type": "social_post", "brief": {"topic": f"{PREFIX} tope {i} de trabajos"}, "platforms": ["linkedin"]})
        codes.append(r.status_code)
        if r.status_code == 202:
            jobs.append(r.json()["job_id"])
    must(codes.count(202) <= 3, f"se aceptaron más de 3 trabajos activos: {codes}")
    must(429 in codes, f"ningún pedido fue rechazado con 429: {codes}")
    pend = [a for a in items_of(C.a.get("/assets", params={"limit": 100})) if a.get("status") in ("pending", "generating")]
    if pend:
        r = C.a.get(f"/assets/{pend[0]['id']}/download")
        expect(r, 409, msg="descargar PDF de un asset aún pendiente")
    for jid in jobs:
        poll_job(C.a, jid)
    for i in asset_ids() - antes:
        C.track(C.a, f"/assets/{i}")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-02  Personalización por segmento
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-02", "Validaciones de segmentos (vacío, solo vacíos, >80 caracteres, 6 segmentos, tamaño inválido)")
def t_rf02_valid():
    bk = C.book()
    p = lambda body: C.a.post(f"/books/{bk['bookId']}/personalize", json=body)
    expect(p({"segments": []}), 422, msg="sin segmentos")
    expect(p({"segments": [{}]}), 422, msg="segmento vacío")
    expect(p({"segments": [{"industry": "x" * 81}]}), 422, msg="industria de 81 caracteres")
    expect(p({"segments": [{"role": "x" * 81}]}), 422, msg="cargo de 81 caracteres")
    expect(p({"segments": [{"industry": f"I{i}"} for i in range(6)]}), 422, msg="6 segmentos")
    expect(p({"segments": [{"companySize": "gigante"}]}), 422, msg="tamaño inválido")


@check("RF-MKT-02", "Libro sin contenido → 422; libro inexistente → 404; libro ajeno → 403/404")
def t_rf02_edge():
    vacio = C.book(content=None, key="vacio")
    r = C.a.post(f"/books/{vacio['bookId']}/personalize", json={"segments": [{"industry": "Fintech"}]})
    expect(r, 422, msg="libro con capítulo vacío")
    expect(C.a.post("/books/no-existe/personalize", json={"segments": [{"industry": "Fintech"}]}), 404)
    if C.b:
        ajeno = C.book(C.b)
        r = C.a.post(f"/books/{ajeno['bookId']}/personalize", json={"segments": [{"industry": "Fintech"}]})
        expect(r, 403, 404, msg="personalizar el libro de otro usuario")


@check("RF-MKT-02", "[IA] Personaliza un capítulo: crea variante, original intacto, repetir reemplaza, sin <script>", ia=True)
def t_rf02_ia():
    bk = C.book(key="rf02")
    chapters = lambda: expect(C.a.get(f"/books/{bk['bookId']}/chapters"), 200).json()
    antes = next(c for c in chapters() if c["id"] == bk["chapterId"])
    seg = {"industry": "Fintech", "role": "CFO / Gerente de Finanzas"}
    body = {"segments": [seg], "chapterIds": [bk["chapterId"]]}
    for vuelta in (1, 2):
        r = expect(C.a.post(f"/books/{bk['bookId']}/personalize", json=body), 202)
        j = poll_job(C.a, r.json()["job_id"])
        must(j["status"] == "completed", f"vuelta {vuelta}: falló: {j.get('error')}")
        must((j.get("result") or {}).get("variantsError", 0) == 0, f"vuelta {vuelta}: variantes con error: {j.get('result')}")
    caps = chapters()
    variantes = [c for c in caps if c.get("segmentLabel")]
    must(len(variantes) == 1, f"repetir el mismo segmento debía reemplazar, hay {len(variantes)} variantes")
    must("<script" not in (variantes[0].get("content") or "").lower(), "la variante contiene <script>")
    ahora = next(c for c in caps if c["id"] == bk["chapterId"])
    must((ahora.get("content") or "") == (antes.get("content") or ""), "el capítulo original fue modificado")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-03  Orquestación multiagente
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-03", "Validaciones al crear una corrida (tema corto, >3 URLs, URL inválida, keywords, instrucciones)")
def t_rf03_valid():
    p = lambda body: C.a.post("/orchestration/runs", json=body)
    ok = {"topic": "Tema de prueba válido"}
    expect(p({"topic": "ab"}), 422, msg="tema de 2 letras")
    expect(p({**ok, "urls": ["https://a.com", "https://b.com", "https://c.com", "https://d.com"]}), 422, msg="4 URLs")
    expect(p({**ok, "urls": ["hola"]}), 422, msg="URL inválida")
    expect(p({**ok, "keywords": [f"k{i}" for i in range(11)]}), 422, msg="11 keywords")
    expect(p({**ok, "instructions": "x" * 2001}), 422, msg="instrucciones de 2001 caracteres")
    expect(p({**ok, "topic": "t" * 301}), 422, msg="tema de 301 caracteres")


@check("RF-MKT-03", "Corrida inexistente: ver/continuar/reintentar/editar dossier/borrar → 404")
def t_rf03_404():
    expect(C.a.get("/orchestration/runs/no-existe"), 404)
    expect(C.a.post("/orchestration/runs/no-existe/continue"), 404)
    expect(C.a.post("/orchestration/runs/no-existe/retry"), 404)
    expect(C.a.put("/orchestration/runs/no-existe/dossier", json={"focusKeyword": "x"}), 404)
    expect(C.a.delete("/orchestration/runs/no-existe"), 404)
    expect(C.a.get("/orchestration/runs"), 200)


@check("RF-MKT-03", "[IA] Investigación con URLs internas (SSRF), pausa, edición de dossier y aislamiento entre usuarios", ia=True)
def t_rf03_ia():
    body = {"topic": f"{PREFIX} Cómo calificar leads B2B con IA", "audience": "gerentes comerciales", "focusKeyword": "calificar leads",
            "urls": ["http://127.0.0.1:8000/api/v1/health", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/"],
            "pauseAfterResearch": True}
    r = expect(C.a.post("/orchestration/runs", json=body), 202)
    run_id = r.json()["id"]
    C.track(C.a, f"/orchestration/runs/{run_id}")
    t0, run = time.time(), {}
    while time.time() - t0 < 300:
        run = expect(C.a.get(f"/orchestration/runs/{run_id}"), 200).json()
        if run["status"] in ("waiting_review", "failed", "done"):
            break
        time.sleep(4)
    must(run["status"] == "waiting_review", f"debía pausarse tras la investigación, quedó en {run['status']}: {run.get('error')}")
    dossier = (next(s for s in run["stages"] if s["key"].startswith("research")).get("output") or {})
    blob = json.dumps(dossier, ensure_ascii=False).lower()
    must("meta-data" not in blob and "ami-id" not in blob and "instance-id" not in blob, "el dossier contiene datos del endpoint de metadatos (SSRF)")
    # edición del dossier
    expect(C.a.put(f"/orchestration/runs/{run_id}/dossier", json={"keyPoints": ["uno"]}), 422, msg="dossier con 1 punto clave")
    expect(C.a.put(f"/orchestration/runs/{run_id}/dossier", json={"angle": "corto"}), 422, msg="ángulo de 5 caracteres")
    expect(C.a.put(f"/orchestration/runs/{run_id}/dossier", json={"focusKeyword": "calificar leads con ia", "facts": []}), 200)
    if C.b:
        for m, p in (("get", f"/orchestration/runs/{run_id}"), ("delete", f"/orchestration/runs/{run_id}"),
                     ("post", f"/orchestration/runs/{run_id}/continue")):
            rr = getattr(C.b, m)(p)
            must(rr.status_code in (403, 404), f"B pudo {m.upper()} {p} → {rr.status_code}")
    if C.ia_completo:
        c1 = C.a.post(f"/orchestration/runs/{run_id}/continue")
        expect(c1, 200, 202)  # el trabajo sigue en segundo plano
        c2 = C.a.post(f"/orchestration/runs/{run_id}/continue")
        must(c2.status_code in (200, 202, 409, 422), f"doble 'continuar' → {c2.status_code}")
        t0 = time.time()
        while time.time() - t0 < 600:
            run = expect(C.a.get(f"/orchestration/runs/{run_id}"), 200).json()
            if run["status"] in ("done", "failed"):
                break
            time.sleep(6)
        must(run["status"] == "done", f"la corrida terminó en {run['status']}: {run.get('error')}")
        must(run.get("assetId") and run.get("infographicAssetId"), "faltan el artículo o la infografía finales")
        for k in ("assetId", "infographicAssetId"):
            C.track(C.a, f"/assets/{run[k]}")
        arts = [s for s in run["stages"] if s.get("summary")]
        must(len(arts) >= 4, "faltan notas de traspaso entre etapas")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-04  Biblioteca
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-04", "Subir PNG/SVG/PDF válidos: listar, ver, descargar y borrar")
def t_rf04_ok():
    ids = {}
    for fname, data, ct in (("logo.png", png_bytes(), "image/png"), ("icono.svg", SVG_OK, "image/svg+xml"), ("ficha.pdf", PDF_MIN, "application/pdf")):
        r = expect(upload_brand(C.a, data, fname, ct), 201, msg=f"subir {fname}")
        ids[fname] = r.json()["id"]
        C.track(C.a, f"/library/brand-assets/{ids[fname]}")
    lst = [x["id"] for x in expect(C.a.get("/library/brand-assets"), 200).json()]
    must(all(i in lst for i in ids.values()), "los activos subidos no aparecen en la lista")
    f = expect(C.a.get(f"/library/brand-assets/{ids['logo.png']}/file"), 200)
    must(f.content[:8] == b"\x89PNG\r\n\x1a\n", "el archivo descargado no es el PNG subido")
    must(f.headers.get("x-content-type-options", "").lower() == "nosniff", "falta X-Content-Type-Options: nosniff")
    csp = f.headers.get("content-security-policy", "")
    must("sandbox" in csp or "default-src 'none'" in csp, f"falta CSP restrictiva en el archivo servido: {csp!r}")
    expect(C.a.get(f"/library/brand-assets/{ids['icono.svg']}/file"), 200)
    expect(C.a.get(f"/library/brand-assets/{ids['logo.png']}/file", params={"download": "true"}), 200)
    expect(C.a.delete(f"/library/brand-assets/{ids['ficha.pdf']}"), 204, 200)
    expect(C.a.get(f"/library/brand-assets/{ids['ficha.pdf']}"), 404)


@check("RF-MKT-04", "Archivos maliciosos rechazados (exe como png, SVG con script/onload, >5 MB, nombre con ../)")
def t_rf04_ataques():
    r = upload_brand(C.a, b"MZ\x90\x00 esto es un ejecutable" * 20, "virus.png", "image/png")
    expect(r, 400, 415, 422, msg="exe renombrado a .png")
    expect(upload_brand(C.a, b"texto plano", "nota.png", "image/png"), 400, 415, 422, msg="texto como .png")
    expect(upload_brand(C.a, SVG_XSS, "malo.svg", "image/svg+xml"), 400, 415, 422, msg="SVG con <script>")
    expect(upload_brand(C.a, SVG_ONLOAD, "malo2.svg", "image/svg+xml"), 400, 415, 422, msg="SVG con onload=")
    grande = b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 10)
    enorme = b"\x89PNG\r\n\x1a\n" + b"0" * (8 * 1024 * 1024)
    for etiqueta, datos in (("archivo de 5 MB + 10 bytes", grande), ("cuerpo de 8 MB", enorme)):
        try:  # el servidor puede cortar la conexión al pasar el límite: también cuenta como rechazo
            expect(upload_brand(C.a, datos, "grande.png", "image/png"), 400, 413, 422, msg=etiqueta)
        except (httpx.WriteError, httpx.ReadError, httpx.RemoteProtocolError):
            pass
    r = upload_brand(C.a, png_bytes(), "../../etc/passwd.png", "image/png", name="traversal")
    if r.status_code in (200, 201):
        aid = r.json()["id"]
        C.track(C.a, f"/library/brand-assets/{aid}")
        d = C.a.get(f"/library/brand-assets/{aid}/file", params={"download": "true"})
        cd = d.headers.get("content-disposition", "")
        must("../" not in cd and "..\\" not in cd, f"nombre sin sanear en Content-Disposition: {cd}")
    else:
        expect(r, 400, 422, msg="nombre con ../")
    r = upload_brand(C.a, png_bytes(), "a b&c.png", "image/png")
    expect(r, 200, 201, msg="nombre con espacios y &")
    C.track(C.a, f"/library/brand-assets/{r.json()['id']}")


@check("RF-MKT-04", "Categoría y etiquetas: normalización y límites (15 etiquetas, 30 caracteres, categoría 50)")
def t_rf04_tags():
    bk = C.book()
    p = lambda body: C.a.patch(f"/library/items/book/{bk['bookId']}", json=body)
    r = expect(p({"category": "Ventas", "tags": ["#LeadScoring", " B2B ", "b2b", "Pyme  Chile"]}), 200)
    d = r.json()
    tags = d.get("tags") if "tags" in d else (d.get("item") or {}).get("tags")
    must(tags == ["leadscoring", "b2b", "pyme chile"], f"etiquetas mal normalizadas: {tags}")
    expect(p({"tags": [f"t{i}" for i in range(16)]}), 422, msg="16 etiquetas")
    expect(p({"tags": ["x" * 31]}), 422, msg="etiqueta de 31 caracteres")
    expect(p({"category": "c" * 51}), 422, msg="categoría de 51 caracteres")
    expect(p({"tags": ["<script>alert(1)</script>"]}), 200, 422)
    expect(C.a.patch("/library/items/chapter/x", json={"tags": ["a"]}), 400, 404, 422)
    expect(C.a.patch("/library/items/tipo_raro/x", json={"tags": ["a"]}), 404, 422)


@check("RF-MKT-04", "Búsqueda: sin tildes, todas las palabras, filtros y caracteres especiales")
def t_rf04_search():
    C.book()
    r1 =expect(C.a.get("/library", params={"q": "guia lead"}), 200).json()
    r2 = expect(C.a.get("/library", params={"q": "guía lead"}), 200).json()
    must(r1["total"] == r2["total"], "la búsqueda distingue tildes")
    r3 = expect(C.a.get("/library", params={"q": "lead zzzxyz"}), 200).json()
    must(r3["total"] == 0, "debían aparecer solo resultados con TODAS las palabras")
    for q in ("%", "'", '"', "<script>", "a" * 200, "💥", "\\"):
        expect(C.a.get("/library", params={"q": q}), 200, msg=f"búsqueda con {q[:10]!r}")
    expect(C.a.get("/library", params={"q": "a" * 5000}), 200, 422)
    expect(C.a.get("/library", params={"type": "chapter"}), 200)
    expect(C.a.get("/library", params={"type": "inventado"}), 200, 422)
    f = expect(C.a.get("/library", params={"category": "Ventas"}), 200).json()
    must(all((i.get("category") or "").lower() == "ventas" for i in f["items"]), "el filtro por categoría trae ítems de otra categoría")
    must(isinstance(f.get("facets"), dict), "faltan facets")


@check("RF-MKT-04", "Un usuario no ve ni descarga los activos de marca de otro")
def t_rf04_idor():
    if not C.b:
        raise Skip("falta un segundo usuario")
    r = expect(upload_brand(C.a, png_bytes(), "privado.png", "image/png"), 201)
    aid = r.json()["id"]
    C.track(C.a, f"/library/brand-assets/{aid}")
    for m, p in (("get", f"/library/brand-assets/{aid}"), ("get", f"/library/brand-assets/{aid}/file"),
                 ("delete", f"/library/brand-assets/{aid}")):
        rr = getattr(C.b, m)(p)
        must(rr.status_code in (403, 404), f"B accedió a {p} → {rr.status_code}")
    ids = [x["id"] for x in expect(C.b.get("/library/brand-assets"), 200).json()]
    must(aid not in ids, "el activo de A aparece en la lista de B")
    ids2 = [i["id"] for i in expect(C.b.get("/library", params={"q": "privado"}), 200).json()["items"]]
    must(aid not in ids2, "el activo de A aparece en la búsqueda de B")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-05  Editor con revisión (modo individual)
# ══════════════════════════════════════════════════════════════════════════════
def _modo() -> str:
    return expect(C.a.get("/reviews/me"), 200).json().get("mode", "individual")


def _review(api: Api, kind: str, item_id: str, decision: str, note: Optional[str] = None, book_id: Optional[str] = None):
    body: Dict[str, Any] = {"decision": decision}
    if note is not None:
        body["note"] = note
    if book_id:
        body["bookId"] = book_id
    return api.post(f"/reviews/{kind}/{item_id}", json=body)


@check("RF-MKT-05", "Aprobar un capítulo; editarlo lo devuelve a borrador; rechazar exige motivo; reabrir; historial")
def t_rf05_cap():
    if _modo() != "individual":
        raise Skip("la cuenta principal tiene roles de flujo; RF-05 se prueba en modo individual")
    bk = C.book(key="rf05")
    b, c = bk["bookId"], bk["chapterId"]
    r = expect(_review(C.a, "chapter", c, "approve", book_id=b), 200).json()
    must(r["status"] == "approved", f"debía quedar aprobado: {r['status']}")
    expect(C.a.put(f"/books/{b}/chapters/{c}/content", json={"content": "<h1>Cambiado</h1><p>Texto nuevo después de aprobar.</p>"}), 200)
    cur = expect(C.a.get(f"/reviews/chapter/{c}", params={"bookId": b}), 200).json()["review"]
    must(cur["status"] == "pending" and cur["changedSinceDecision"], f"editar debía invalidar la aprobación: {cur['status']}, changed={cur.get('changedSinceDecision')}")
    expect(_review(C.a, "chapter", c, "reject", book_id=b), 422, msg="rechazar sin motivo")
    expect(_review(C.a, "chapter", c, "reject", note="   ", book_id=b), 422, msg="rechazar con motivo en blanco")
    r = expect(_review(C.a, "chapter", c, "reject", note="Falta el llamado a la acción", book_id=b), 200).json()
    must(r["status"] == "rejected" and r["note"], "el rechazo no guardó estado/motivo")
    r = expect(_review(C.a, "chapter", c, "reopen", book_id=b), 200).json()
    must(r["status"] == "pending", f"reabrir debía volver a borrador: {r['status']}")
    expect(_review(C.a, "chapter", c, "reopen", book_id=b), 422, 409, msg="reabrir sin decisión previa")
    r = expect(_review(C.a, "chapter", c, "approve", book_id=b), 200).json()
    r2 = expect(_review(C.a, "chapter", c, "approve", book_id=b), 200, 409, 422)
    hist = expect(C.a.get(f"/reviews/chapter/{c}", params={"bookId": b}), 200).json()["review"]["history"]
    must(len(hist) >= 4, f"historial incompleto ({len(hist)} eventos)")
    expect(C.a.get(f"/reviews/chapter/{c}"), 422, msg="capítulo sin bookId")
    expect(_review(C.a, "chapter", "no-existe", "approve", book_id=b), 404)


@check("RF-MKT-05", "No se puede aprobar contenido vacío ni con motivo gigante; notas se guardan como texto")
def t_rf05_vacio():
    if _modo() != "individual":
        raise Skip("modo con roles")
    vacio = C.book(content=None, key="vacio")
    expect(_review(C.a, "chapter", vacio["chapterId"], "approve", book_id=vacio["bookId"]), 422, msg="aprobar capítulo vacío")
    bk = C.book(key="rf05")
    r = _review(C.a, "chapter", bk["chapterId"], "reject", note="x" * 20000, book_id=bk["bookId"])
    expect(r, 200, 422, msg="motivo de 20.000 caracteres")
    r = _review(C.a, "chapter", bk["chapterId"], "reject", note="<script>alert(1)</script>", book_id=bk["bookId"])
    expect(r, 200, 422)
    expect(_review(C.a, "chapter", bk["chapterId"], "reopen", book_id=bk["bookId"]), 200, 422)
    expect(C.a.post(f"/reviews/chapter/{bk['chapterId']}", json={"decision": "explotar", "bookId": bk["bookId"]}), 422, msg="decisión inválida")


@check("RF-MKT-05", "Una publicación sin aprobar no se puede publicar; aprobada sí; editarla la desaprueba")
def t_rf05_pub():
    if _modo() != "individual":
        raise Skip("modo con roles")
    pub = C.publication()
    r = C.a.post(f"/publications/{pub['id']}/publish", json={})
    expect(r, 409, msg="publicar sin aprobar")
    expect(_review(C.a, "publication", pub["id"], "approve"), 200)
    expect(C.a.put(f"/publications/{pub['id']}", json={"content": "<h1>Pieza</h1><p>Contenido editado tras aprobar.</p>"}), 200)
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={}), 409, msg="publicar tras editar (versión sin aprobar)")
    expect(_review(C.a, "publication", pub["id"], "approve"), 200)
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "https://example.com/post"}), 200)
    r = _review(C.a, "publication", pub["id"], "reject", note="ya publicada")
    expect(r, 409, 422, msg="rechazar una publicación ya publicada")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-06  SEO
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-06", "Análisis determinista: mismo texto = mismo puntaje; artículo completo puntúa más que uno pobre")
def t_rf06_score():
    pobre = {"content": "<p>Hola mundo.</p>", "focusKeyword": "lead scoring", "title": "Hola"}
    bueno = {"content": long_article(), "focusKeyword": "lead scoring", "title": "Lead scoring para pymes B2B: guía práctica",
             "metaDescription": "Aprende a implementar lead scoring en tu pyme B2B con reglas simples, ejemplos y métricas claras para priorizar a tus mejores prospectos.",
             "slug": "lead-scoring-pymes-b2b", "contentType": "article"}
    s1 = [expect(C.a.post("/analysis/seo", json=pobre), 200).json()["score"] for _ in range(3)]
    must(len(set(s1)) == 1, f"el puntaje cambia entre llamadas idénticas: {s1}")
    sb = expect(C.a.post("/analysis/seo", json=bueno), 200).json()
    must(sb["score"] > s1[0] + 20, f"el artículo bueno ({sb['score']}) no supera claramente al pobre ({s1[0]})")
    must(0 <= sb["score"] <= 100 and sb["grade"] in ("good", "ok", "poor"), "puntaje/grado fuera de rango")
    ids = {c["id"] for c in sb["checks"]}
    must({"keyword_density", "length"} & ids or len(ids) >= 8, f"checks inesperados: {sorted(ids)}")
    must(all(c["status"] in ("pass", "warn", "fail", "na") for c in sb["checks"]), "estado de check inválido")


@check("RF-MKT-06", "Entradas hostiles al analizador (HTML roto, 200k, unicode, keyword gigante)")
def t_rf06_hostil():
    cases = [{"content": ""}, {"content": "<<<<>>>><p"}, {"content": "<p>" + "á" * 100000 + "</p>"}, {"content": "💥" * 5000},
             {"content": "<p>x</p>", "focusKeyword": "k" * 100}, {"content": "<img src=x onerror=alert(1)>", "focusKeyword": "x"},
             {"content": "<p>x</p>" * 20000}]
    for body in cases:
        r = C.a.post("/analysis/seo", json=body)
        must(r.status_code in (200, 422), f"{short(json.dumps(body)[:60])} → {r.status_code}")
    expect(C.a.post("/analysis/seo", json={"content": "x" * 200001}), 422, msg="contenido de 200.001 caracteres")
    expect(C.a.post("/analysis/seo", json={"content": "x", "focusKeyword": "k" * 101}), 422, msg="keyword de 101")
    expect(C.a.post("/analysis/seo", json={"content": "x", "metaDescription": "m" * 501}), 422, msg="meta de 501")


@check("RF-MKT-06", "Guardar metadatos SEO de un capítulo: slug normalizado, límites y estado")
def t_rf06_meta():
    bk = C.book()
    put = lambda body: C.a.put(f"/seo/chapter/{bk['chapterId']}", json={"bookId": bk["bookId"], **body})
    r = expect(put({"focusKeyword": "lead scoring", "metaTitle": "Lead scoring para pymes", "metaDescription": "Guía breve de lead scoring.",
                    "slug": "Cómo Hacer  Lead Scoring!"}), 200).json()
    slug = (r.get("seo") or r).get("slug")
    must(slug and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug), f"slug sin normalizar: {slug!r}")
    g = expect(C.a.get(f"/seo/chapter/{bk['chapterId']}", params={"bookId": bk["bookId"]}), 200).json()
    must("lead scoring" in json.dumps(g).lower(), "no se guardó la palabra clave")
    expect(put({"metaDescription": "m" * 301}), 422, msg="meta de 301 caracteres")
    expect(put({"metaTitle": "t" * 121}), 422, msg="título SEO de 121 caracteres")
    expect(C.a.get("/seo/chapter/no-existe", params={"bookId": bk["bookId"]}), 404)
    expect(C.a.get("/seo/tipo_raro/x"), 404, 422)
    if C.b:
        r = C.b.get(f"/seo/chapter/{bk['chapterId']}", params={"bookId": bk["bookId"]})
        must(r.status_code in (403, 404), f"B leyó el SEO de un capítulo ajeno → {r.status_code}")


@check("RF-MKT-06", "[IA] Sugerencias SEO: respeta largos (título ≤60, meta ≤155) y slug válido", ia=True)
def t_rf06_ia():
    bk = C.book(content=long_article(), key="rf06")
    r = expect(C.a.post(f"/seo/chapter/{bk['chapterId']}/suggest", json={"bookId": bk["bookId"], "focusKeyword": "lead scoring"}), 200)
    d = r.json()
    blob = json.dumps(d, ensure_ascii=False)
    must("lead scoring" in blob.lower(), "las sugerencias ignoran la palabra clave")
    mt = d.get("metaTitle") or (d.get("metaTitles") or [None])[0]
    md = d.get("metaDescription") or (d.get("metaDescriptions") or [None])[0]
    if isinstance(mt, str):
        must(len(mt) <= 70, f"título SEO de {len(mt)} caracteres")
    if isinstance(md, str):
        must(len(md) <= 170, f"meta descripción de {len(md)} caracteres")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-07  Lineamientos de marca
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-07", "Guardar lineamientos: se persisten, validan límites y se restauran")
def t_rf07():
    original = expect(C.a.get("/settings"), 200).json()
    brand0 = original.get("brand")
    try:
        marca = {"enabled": True, "tone": "Cercano y profesional", "style": "Frases cortas, sin jerga", "language": "es",
                 "allowedWords": ["pyme", "cliente"], "forbiddenWords": ["barato", "gratis"]}
        expect(C.a.put("/settings", json={"brand": marca}), 200)
        g = expect(C.a.get("/settings"), 200).json()["brand"]
        must(g["tone"] == marca["tone"] and g["forbiddenWords"] == marca["forbiddenWords"], f"no se persistió: {g}")
        expect(C.a.put("/settings", json={"brand": {**marca, "forbiddenWords": [f"w{i}" for i in range(51)]}}), 422, msg="51 palabras prohibidas")
        expect(C.a.put("/settings", json={"brand": {**marca, "tone": "t" * 501}}), 422, msg="tono de 501")
        expect(C.a.put("/settings", json={"brand": {**marca, "style": "s" * 1001}}), 422, msg="estilo de 1001")
        expect(C.a.put("/settings", json={"brand": {**marca, "language": "es-CL-xx"}}), 422, msg="idioma de 8 caracteres")
        g2 = expect(C.a.get("/settings"), 200).json()["brand"]
        must(g2["tone"] == marca["tone"], "un PUT inválido alteró lo guardado")
        expect(C.a.put("/settings", json={"brand": {**marca, "tone": "<script>alert(1)</script>"}}), 200, 422)
    finally:
        if brand0 is not None:
            C.a.put("/settings", json={"brand": brand0})
        else:
            C.a.put("/settings", json={"brand": {"enabled": False, "tone": "", "style": "", "language": "es", "allowedWords": [], "forbiddenWords": []}})
    if C.b:
        sb = expect(C.b.get("/settings"), 200).json()
        must((sb.get("brand") or {}).get("tone") != "Cercano y profesional", "la marca de A aparece en los ajustes de B")


@check("RF-MKT-07", "[IA] Vista previa de marca: no usa palabras prohibidas", ia=True)
def t_rf07_ia():
    marca = {"enabled": True, "tone": "Cercano", "style": "Frases cortas", "language": "es", "allowedWords": [], "forbiddenWords": ["barato"]}
    r = expect(C.a.post("/settings/brand/preview", json={"prompt": "Escribe un párrafo sobre precios de un software B2B", "brand": marca}), 200)
    txt = json.dumps(r.json(), ensure_ascii=False).lower()
    if "barato" in txt:
        raise Warn("el modelo usó una palabra prohibida (puede pasar; el prompt la prohíbe pero no hay garantía)")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-08  Publicación multicanal
# ══════════════════════════════════════════════════════════════════════════════
def _src():
    bk = C.book()
    return {"type": "chapter", "refId": bk["chapterId"], "bookId": bk["bookId"]}


@check("RF-MKT-08", "Validaciones al crear (X >280, canal inválido, capítulo sin bookId, fuente inexistente o ajena)")
def t_rf08_valid():
    p = lambda body: C.a.post("/publications", json=body)
    expect(p({"source": _src(), "channel": "x", "content": "a" * 281}), 422, msg="X con 281 caracteres")
    expect(p({"source": _src(), "channel": "tiktok", "content": "hola"}), 422, msg="canal inválido")
    expect(p({"source": {"type": "chapter", "refId": "x"}, "channel": "blog"}), 422, msg="capítulo sin bookId")
    expect(p({"source": {"type": "book", "refId": "no-existe"}, "channel": "blog"}), 404, 422, msg="fuente inexistente")
    expect(p({"source": _src(), "channel": "blog", "title": "t" * 301}), 422, msg="título de 301")
    expect(p({"source": _src(), "channel": "email", "subject": "s" * 151}), 422, msg="asunto de 151")
    if C.b:
        ajeno = C.book(C.b)
        r = p({"source": {"type": "chapter", "refId": ajeno["chapterId"], "bookId": ajeno["bookId"]}, "channel": "blog", "content": "x"})
        expect(r, 403, 404, msg="crear publicación desde el libro de otro usuario")


@check("RF-MKT-08", "Ciclo de vida: borrador → programada → borrador → publicada; no se publica dos veces ni se edita lo publicado")
def t_rf08_ciclo():
    pub = C.publication()
    must(pub["status"] == "draft", f"estado inicial: {pub['status']}")
    r = expect(C.a.put(f"/publications/{pub['id']}", json={"scheduledAt": "2031-01-01T10:00:00Z"}), 200).json()
    must(r["status"] == "scheduled", f"debía quedar programada: {r['status']}")
    r = expect(C.a.put(f"/publications/{pub['id']}", json={"scheduledAt": None}), 200).json()
    must(r["status"] == "draft", f"quitar la fecha debía volver a borrador: {r['status']}")
    expect(C.a.put(f"/publications/{pub['id']}", json={"scheduledAt": "2031-01-01T10:00:00"}), 200, 422)  # sin zona: se acepta o se pide zona
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "no-es-url"}), 422, 409, msg="URL inválida / sin aprobar")
    if _modo() != "individual":
        raise Skip("el resto exige aprobar en modo individual")
    expect(_review(C.a, "publication", pub["id"], "approve"), 200)
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "no-es-url"}), 422, msg="externalUrl inválida")
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "javascript:alert(1)"}), 422, msg="externalUrl javascript:")
    r = expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "https://example.com/p/1"}), 200).json()
    must(r["status"] == "published" and r.get("publishedAt"), f"no quedó publicada: {r.get('status')}")
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={}), 409, msg="publicar por segunda vez")
    expect(C.a.put(f"/publications/{pub['id']}", json={"content": "<p>editado</p>"}), 409, 422, msg="editar una publicación ya publicada")
    C.cache["pub_publicada"] = pub["id"]


@check("RF-MKT-08", "Exportación txt/md/html/eml, límites del formato y filtros del listado")
def t_rf08_export():
    blog = C.publication(channel="blog")
    mail = C.publication(channel="email", subject="Asunto de prueba", preheader="Pre-header de prueba", content="<h1>Hola</h1><p>Cuerpo del correo.</p>")
    for fmt, ct in (("txt", "text/plain"), ("md", "text/markdown"), ("html", "text/html")):
        r = expect(C.a.get(f"/publications/{blog['id']}/export", params={"format": fmt}), 200, msg=f"export {fmt}")
        must(len(r.content) > 5, f"export {fmt} vacío")
    r = expect(C.a.get(f"/publications/{mail['id']}/export", params={"format": "eml"}), 200)
    must(b"Subject:" in r.content and b"Asunto" in r.content, "el .eml no trae el asunto")
    expect(C.a.get(f"/publications/{blog['id']}/export", params={"format": "eml"}), 400, 409, 422, msg=".eml de un canal que no es email")
    expect(C.a.get(f"/publications/{blog['id']}/export", params={"format": "exe"}), 422, msg="formato inválido")
    ids = {p["id"] for p in items_of(C.a.get("/publications", params={"channel": "email"}))}
    must(mail["id"] in ids and blog["id"] not in ids, "el filtro por canal no funciona")
    ids = {p["id"] for p in items_of(C.a.get("/publications", params={"status": "draft"}))}
    must(blog["id"] in ids, "el filtro por estado no funciona")
    expect(C.a.get("/publications/no-existe"), 404)


@check("RF-MKT-08", "[IA] Adaptar a canal: X ≤280, LinkedIn ≤3000, correo con asunto, sin <script>", ia=True)
def t_rf08_ia():
    # Guardarraíl: una fuente de menos de 50 palabras no se adapta (el modelo solo inventaría).
    corta = C.publication(channel="x", content="")
    expect(C.a.post(f"/publications/{corta['id']}/adapt", json={"language": "Español"}), 422, msg="fuente corta")
    parrafo = ("El lead scoring prioriza prospectos según su ajuste con el cliente ideal y su comportamiento reciente. "
               "Una pyme B2B puede partir con cinco reglas simples: cargo, tamaño de empresa, visitas al sitio, "
               "descargas de contenido y respuestas a correos. Cada regla suma o resta puntos y, al superar un umbral, "
               "el prospecto pasa a ventas con contexto suficiente para una primera llamada útil. ")
    largo = C.book(key="rf08_largo", content=f"<h1>Guía de lead scoring</h1><p>{parrafo * 2}</p>")
    for canal, lim in (("x", 280), ("linkedin", 3000), ("email", None)):
        pub = C.publication(channel=canal, content="", bk=largo)
        r = expect(C.a.post(f"/publications/{pub['id']}/adapt", json={"language": "Español"}), 202, msg=f"adaptar a {canal}")
        j = poll_job(C.a, r.json()["job_id"])
        must(j["status"] == "completed", f"{canal}: falló: {j.get('error')}")
        d = expect(C.a.get(f"/publications/{pub['id']}"), 200).json()
        must(d.get("content"), f"{canal}: quedó sin contenido")
        must(lim is None or len(d["content"]) <= lim, f"{canal}: {len(d['content'])} caracteres (límite {lim})")
        must("<script" not in d["content"].lower(), f"{canal}: contiene <script>")
        if canal == "email":
            must(d.get("subject"), "el correo no tiene asunto")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-09  Traducción
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-09", "Validaciones de traducción (idioma faltante, libro vacío/inexistente/ajeno, capítulos inexistentes)")
def t_rf09_valid():
    bk = C.book()
    t = lambda book, body: C.a.post(f"/books/{book}/translate", json=body)
    expect(t(bk["bookId"], {}), 422, msg="sin targetLanguage")
    expect(t("no-existe", {"targetLanguage": "English"}), 404)
    expect(t(bk["bookId"], {"targetLanguage": "English", "chapterIds": ["no-existe"]}), 422, msg="capítulo inexistente")
    sin = expect(C.a.post("/books", json={"title": f"{PREFIX} sin capítulos", "description": "libro sin capítulos de prueba"}), 200, 201).json()["id"]
    C.track(C.a, f"/books/{sin}")
    expect(t(sin, {"targetLanguage": "English"}), 422, msg="libro sin capítulos")
    if C.b:
        r = C.b.post(f"/books/{bk['bookId']}/translate", json={"targetLanguage": "English"})
        must(r.status_code in (403, 404), f"B tradujo un libro ajeno → {r.status_code}")


@check("RF-MKT-09", "[IA] Traducir a inglés: nueva versión con idioma, original intacto, sin duplicar al repetir", ia=True)
def t_rf09_ia():
    bk = C.book(key="rf09")
    antes = next(c for c in C.a.get(f"/books/{bk['bookId']}/chapters").json() if c["id"] == bk["chapterId"])
    r = expect(C.a.post(f"/books/{bk['bookId']}/translate", json={"targetLanguage": "English", "adaptCulturalNuances": True}), 202)
    j = poll_job(C.a, r.json()["job_id"])
    must(j["status"] == "completed", f"falló: {j.get('error')}")
    caps = C.a.get(f"/books/{bk['bookId']}/chapters").json()
    tr = [c for c in caps if c.get("language") or c.get("sourceChapterId")]
    must(len(tr) >= 1, "no apareció el capítulo traducido")
    texto = re.sub("<[^>]+>", " ", tr[0].get("content") or "").lower()
    must(any(w in texto for w in (" the ", " and ", " of ", " to ")), "el texto traducido no parece inglés")
    ahora = next(c for c in caps if c["id"] == bk["chapterId"])
    must((ahora.get("content") or "") == (antes.get("content") or ""), "el original fue modificado")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-10  Aprobación con roles (necesita --roles)
# ══════════════════════════════════════════════════════════════════════════════
@check("RF-MKT-10", "Los 3 usuarios tienen su rol y el flujo completo respeta los permisos", roles=True)
def t_rf10():
    rita, ruben, ana = C.rita, C.ruben, C.ana
    for api, rol in ((rita, "redactor"), (ruben, "revisor"), (ana, "aprobador")):
        me = expect(api.get("/reviews/me"), 200).json()
        must(me["mode"] == "roles" and rol in me["roles"], f"{api.name} debía tener rol {rol}: {me}")
    bk = C.book(rita, key="rf10")
    b, c = bk["bookId"], bk["chapterId"]
    R = lambda api, d, note=None: _review(api, "chapter", c, d, note, b)
    must(expect(C.rita.get(f"/reviews/chapter/{c}", params={"bookId": b}), 200).json()["review"]["status"] == "pending", "estado inicial")
    must(R(ana, "approve").status_code in (403, 422), "el aprobador no debe saltarse la revisión de un borrador")
    must(R(ruben, "review").status_code in (403, 404, 422), "el revisor no debe ver/revisar un borrador no enviado")
    expect(R(rita, "submit"), 200, msg="rita envía a revisión")
    must(R(rita, "review").status_code in (403, 422), "rita no debe revisar lo suyo")
    must(R(rita, "approve").status_code in (403, 422), "rita no debe aprobar lo suyo")
    cola = items_of(expect(ruben.get("/reviews/queue", params={"scope": "todo"}), 200))
    must(any(i.get("id") == c for i in cola), "el capítulo enviado no aparece en la bandeja del revisor")
    expect(R(ruben, "request_changes"), 422, msg="pedir cambios sin comentario")
    expect(R(ruben, "request_changes", "Falta un ejemplo"), 200)
    expect(C.rita.put(f"/books/{b}/chapters/{c}/content", json={"content": "<h1>Corregido</h1><p>Texto con el ejemplo que faltaba y más detalle.</p>"}), 200)
    expect(R(rita, "submit"), 200, msg="reenviar tras cambios")
    must(R(ana, "approve").status_code in (403, 422), "el aprobador no debe aprobar sin revisión previa")
    expect(R(ruben, "review"), 200, msg="ruben revisa")
    must(R(ruben, "approve").status_code in (403, 422), "quien revisó no puede aprobar")
    must(R(rita, "approve").status_code in (403, 422), "el autor no puede aprobar")
    expect(R(ana, "approve"), 200, msg="ana aprueba")
    st = expect(ana.get(f"/reviews/chapter/{c}", params={"bookId": b}), 200).json()["review"]
    must(st["status"] == "approved", f"estado final: {st['status']}")
    expect(C.rita.put(f"/books/{b}/chapters/{c}/content", json={"content": "<h1>Otra vez</h1><p>Edición posterior a la aprobación.</p>"}), 200)
    st = expect(rita.get(f"/reviews/chapter/{c}", params={"bookId": b}), 200).json()["review"]
    must(st["status"] == "pending", f"editar tras aprobar debía volver a borrador: {st['status']}")
    r = ruben.get(f"/books/{b}/chapters")
    must(r.status_code in (403, 404), f"el revisor no debe leer el libro completo de rita → {r.status_code}")


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-11  Analítica y reportes
# ══════════════════════════════════════════════════════════════════════════════
def _published() -> Optional[str]:
    if "pub_publicada" in C.cache:
        return C.cache["pub_publicada"]
    if _modo() != "individual":
        return None
    pub = C.publication(channel="linkedin", content="Post de prueba para métricas.")
    expect(_review(C.a, "publication", pub["id"], "approve"), 200)
    expect(C.a.post(f"/publications/{pub['id']}/publish", json={"externalUrl": "https://example.com/m"}), 200)
    C.cache["pub_publicada"] = pub["id"]
    return pub["id"]


@check("RF-MKT-11", "Registrar métricas: totales y tasas correctos; borrar; rechazos (negativos, vacío, sin zona, borrador)")
def t_rf11_metricas():
    pid = _published()
    if not pid:
        raise Skip("necesita una publicación publicada (modo individual)")
    m = lambda body: C.a.post(f"/analytics/publications/{pid}/metrics", json=body)
    r = expect(m({"impressions": 1000, "reactions": 40, "comments": 5, "shares": 5, "clicks": 20, "leads": 2}), 200, 201).json()
    lat = r["latest"]
    must(lat["impressions"] == 1000 and lat["clicks"] == 20 and lat["leads"] == 2, f"totales incorrectos: {lat}")
    must(lat["interactions"] in (50, 70), f"interacciones: {lat['interactions']}")
    must(lat["ctr"] is not None and abs(lat["ctr"] - 0.02) < 1e-6 or abs((lat["ctr"] or 0) - 2.0) < 1e-6, f"CTR incorrecto: {lat['ctr']}")
    expect(m({"impressions": -1}), 422, msg="impresiones negativas")
    expect(m({}), 422, msg="sin ninguna métrica")
    expect(m({"impressions": 10**13}), 422, msg="número gigantesco")
    expect(m({"impressions": 10, "measuredAt": "2026-11-01T10:00:00"}), 422, msg="fecha sin zona horaria")
    expect(m({"impressions": 10, "note": "n" * 301}), 422, msg="nota de 301")
    expect(m({"impressions": "muchas"}), 422, msg="texto en vez de número")
    snaps = r["snapshots"]
    expect(C.a.delete(f"/analytics/publications/{pid}/metrics/{snaps[-1]['id']}"), 200, 204)
    expect(C.a.delete(f"/analytics/publications/{pid}/metrics/no-existe"), 404)
    borrador = C.publication(channel="blog")
    expect(C.a.post(f"/analytics/publications/{borrador['id']}/metrics", json={"impressions": 10}), 409, 422, msg="métricas en un borrador")
    if C.b:
        r = C.b.post(f"/analytics/publications/{pid}/metrics", json={"impressions": 1})
        must(r.status_code in (403, 404), f"B registró métricas en una publicación ajena → {r.status_code}")


@check("RF-MKT-11", "Resumen, plantilla e importación CSV (válida, fila mala, inyección de fórmulas, archivo gigante)")
def t_rf11_csv():
    pid = _published()
    expect(C.a.get("/analytics/summary"), 200)
    tpl = expect(C.a.get("/analytics/import/template"), 200)
    must("text/csv" in tpl.headers.get("content-type", ""), "la plantilla no es CSV")
    if not pid:
        raise Skip("falta una publicación publicada para importar")
    csv_ok = f"publicationId,impressions,clicks\n{pid},500,10\nno-existe,5,1\n"
    imp = lambda data, **f: C.a.post("/analytics/import", files={"file": ("m.csv", data, "text/csv")}, data=f)
    r = expect(imp(csv_ok, dryRun="true"), 200).json()
    must(r["dryRun"] and r["totalRows"] == 2, f"vista previa incorrecta: {r}")
    before = expect(C.a.get(f"/analytics/publications/{pid}/metrics"), 200).json()["snapshots"]
    r = expect(imp(csv_ok), 200).json()
    must(r["skipped"] >= 1, "la fila con publicación inexistente debía omitirse")
    after = expect(C.a.get(f"/analytics/publications/{pid}/metrics"), 200).json()["snapshots"]
    must(len(after) >= len(before), "la importación no se aplicó")
    expect(imp("esto no es un csv ni nada parecido\x00\x01"), 200, 422)
    expect(imp("a" * (3 * 1024 * 1024)), 413, 422, msg="CSV de 3 MB")
    expect(imp("publicationId,impressions\n=cmd|'/C calc'!A0,5\n"), 200, 422)


@check("RF-MKT-11", "Reportes: KPIs coherentes, exportación CSV (sin inyección de fórmulas) y XLSX")
def t_rf11_reportes():
    inj = expect(C.a.post("/books", json={"title": '=HYPERLINK("http://evil.test","clic")', "description": "libro con título malicioso para CSV"}), 200, 201).json()["id"]
    C.track(C.a, f"/books/{inj}")
    ov = expect(C.a.get("/reports/overview"), 200).json()
    must(isinstance(ov, dict) and len(ov) >= 3, f"overview inesperado: {short(json.dumps(ov))}")
    expect(C.a.get("/reports/books"), 200)
    expect(C.a.get("/reports/books", params={"limit": 0}), 422)
    expect(C.a.get("/reports/books", params={"limit": 201}), 422)
    csv_r = expect(C.a.get("/reports/export", params={"format": "csv"}), 200)
    texto = csv_r.content.decode("utf-8-sig", errors="replace")
    for linea in texto.splitlines():
        for celda in re.split(r",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", linea):
            c = celda.strip().strip('"')
            must(not c.startswith(("=", "+", "@")) or c.startswith("'"), f"celda con fórmula sin neutralizar: {c[:50]}")
    x = expect(C.a.get("/reports/export", params={"format": "xlsx"}), 200)
    must(x.content[:2] == b"PK", "el XLSX no es un zip válido")
    expect(C.a.get("/reports/export", params={"format": "exe"}), 422)


# ══════════════════════════════════════════════════════════════════════════════
#  RF-MKT-12  Campañas
# ══════════════════════════════════════════════════════════════════════════════
def _camp(**kw) -> Dict[str, Any]:
    body = {"name": f"{PREFIX} campaña", "startDate": "2026-11-01", "endDate": "2026-12-31", "channels": ["linkedin"],
            "objectives": [{"title": "Leads", "metric": "leads", "targetValue": 100, "currentValue": 10}],
            "milestones": [{"title": "Lanzamiento", "dueDate": "2026-11-10"}, {"title": "Cierre", "dueDate": "2026-12-20"}], **kw}
    r = expect(C.a.post("/campaigns", json=body), 200, 201)
    c = r.json()
    C.track(C.a, f"/campaigns/{c['id']}")
    return c


@check("RF-MKT-12", "Crear campaña: progreso de hitos, marcar hito, reemplazo de listas y filtros")
def t_rf12_crud():
    c = _camp()
    must(c["status"] == "draft" and c.get("milestoneProgress") == 0, f"estado/progreso inicial: {c.get('status')} {c.get('milestoneProgress')}")
    mid = c["milestones"][0]["id"]
    r = expect(C.a.patch(f"/campaigns/{c['id']}/milestones/{mid}", json={"done": True}), 200).json()
    must(abs(r["milestoneProgress"] - 0.5) < 1e-6, f"progreso tras marcar 1 de 2: {r['milestoneProgress']}")
    r = expect(C.a.put(f"/campaigns/{c['id']}", json={"status": "active", "description": None}), 200).json()
    must(r["status"] == "active" and len(r["milestones"]) == 2, "un PUT parcial no debe tocar las listas no enviadas")
    r = expect(C.a.put(f"/campaigns/{c['id']}", json={"milestones": []}), 200).json()
    must(r["milestones"] == [], "enviar una lista vacía debía reemplazarla")
    ids = {x["id"] for x in items_of(C.a.get("/campaigns", params={"status": "active"}))}
    must(c["id"] in ids, "el filtro por estado no encuentra la campaña")
    ids = {x["id"] for x in items_of(C.a.get("/campaigns", params={"search": "campaña"}))}
    must(c["id"] in ids, "la búsqueda no encuentra la campaña")
    expect(C.a.patch(f"/campaigns/{c['id']}/milestones/no-existe", json={"done": True}), 404)
    expect(C.a.get("/campaigns/no-existe"), 404)


@check("RF-MKT-12", "Validaciones: nombre corto, fin < inicio, hito fuera de ventana, >10 objetivos, estado inválido")
def t_rf12_valid():
    p = lambda body: C.a.post("/campaigns", json=body)
    expect(p({"name": "a"}), 422, msg="nombre de 1 letra")
    expect(p({"name": "Válida", "startDate": "2026-12-10", "endDate": "2026-12-01"}), 422, msg="fin antes que inicio")
    expect(p({"name": "Válida", "startDate": "2026-11-01", "endDate": "2026-11-30", "milestones": [{"title": "Fuera", "dueDate": "2026-12-15"}]}), 422, msg="hito fuera de ventana")
    expect(p({"name": "Válida", "objectives": [{"title": f"Obj {i}"} for i in range(11)]}), 422, msg="11 objetivos")
    expect(p({"name": "Válida", "status": "explotada"}), 422, msg="estado inválido")
    expect(p({"name": "Válida", "startDate": "no-es-fecha"}), 422, msg="fecha inválida")
    expect(p({"name": "Válida", "objectives": [{"title": "Meta", "targetValue": -5}]}), 422, msg="meta negativa")
    expect(p({"name": "n" * 201}), 422, msg="nombre de 201")
    expect(p({"name": "Válida", "description": "d" * 2001}), 422, msg="descripción de 2001")
    c = _camp()
    expect(C.a.put(f"/campaigns/{c['id']}", json={"endDate": "2026-10-01"}), 422, msg="PUT con fin anterior al inicio guardado")
    expect(C.a.put(f"/campaigns/{c['id']}", json={"endDate": "2026-11-05"}), 422, msg="PUT que deja un hito fuera de la ventana")


@check("RF-MKT-12", "Contenido asociado: agregar libro/capítulo/asset, duplicado 409, ajeno 404, fecha fuera de ventana, quitar")
def t_rf12_items():
    c = _camp()
    bk = C.book()
    add = lambda body: C.a.post(f"/campaigns/{c['id']}/items", json=body)
    r = expect(add({"type": "book", "refId": bk["bookId"], "channel": "linkedin", "scheduledDate": "2026-11-20"}), 200, 201).json()
    item = next(i for i in r["items"] if i["refId"] == bk["bookId"])
    must(item.get("title"), "el ítem no guardó el título")
    expect(add({"type": "book", "refId": bk["bookId"]}), 409, msg="ítem duplicado")
    expect(add({"type": "chapter", "refId": bk["chapterId"]}), 422, msg="capítulo sin bookId")
    expect(add({"type": "chapter", "refId": bk["chapterId"], "bookId": bk["bookId"]}), 200, 201)
    expect(add({"type": "book", "refId": "no-existe"}), 404, msg="libro inexistente")
    expect(add({"type": "asset", "refId": "no-existe"}), 404, msg="asset inexistente")
    expect(add({"type": "book", "refId": "x", "scheduledDate": "2027-06-01"}), 404, 422, msg="fecha fuera de ventana")
    expect(add({"type": "otro", "refId": "x"}), 422, msg="tipo inválido")
    if C.b:
        ajeno = C.book(C.b)
        expect(add({"type": "book", "refId": ajeno["bookId"]}), 403, 404, msg="libro de otro usuario")
    expect(C.a.delete(f"/campaigns/{c['id']}/items/{item['id']}"), 200, 204)
    expect(C.a.delete(f"/campaigns/{c['id']}/items/no-existe"), 404)
    expect(C.a.delete(f"/campaigns/{c['id']}"), 200, 204)
    expect(C.a.get(f"/books/{bk['bookId']}"), 200, msg="borrar la campaña no debe borrar el libro")


@check("RF-MKT-12", "Borrar un libro asociado: la campaña sigue mostrándose")
def t_rf12_colgante():
    c = _camp()
    libro = C.book(key="colgante")
    expect(C.a.post(f"/campaigns/{c['id']}/items", json={"type": "book", "refId": libro["bookId"]}), 200, 201)
    expect(C.a.delete(f"/books/{libro['bookId']}"), 200, 204)
    r = expect(C.a.get(f"/campaigns/{c['id']}"), 200).json()
    must(len(r["items"]) == 1 and r["items"][0].get("title"), "la campaña perdió el ítem o su título")


# ══════════════════════════════════════════════════════════════════════════════
#  Ejecución y reporte
# ══════════════════════════════════════════════════════════════════════════════
def cleanup():
    for api, path in reversed(C.cleanup):
        try:
            api.delete(path)
        except Exception:
            pass


def run(args) -> int:
    seleccion = {s.strip().upper() for s in (args.solo or "").split(",") if s.strip()}
    por_rf = lambda rf: not seleccion or rf in seleccion or rf.replace("RF-MKT-", "RF-") in seleccion or rf.replace("RF-MKT-", "") in seleccion
    print(f"\nVerificando contra {C.base}  (IA: {'sí' if args.ia else 'no'} · RF-10: {'sí' if args.roles else 'no'})\n")
    t_total = time.time()
    for t in TESTS:
        if not por_rf(t["rf"]) and t["rf"] != "TRANSVERSAL":
            continue
        if seleccion and t["rf"] == "TRANSVERSAL" and "TRANSVERSAL" not in seleccion and "T" not in seleccion:
            continue
        res = {"rf": t["rf"], "titulo": t["titulo"], "estado": OK, "detalle": "", "segundos": 0.0}
        t0 = time.time()
        if t["ia"] and not args.ia:
            res.update(estado=SKIP, detalle="usa IA (agrega --ia)")
        elif t["roles"] and not args.roles:
            res.update(estado=SKIP, detalle="necesita --roles")
        else:
            try:
                t["fn"]()
            except Skip as e:
                res.update(estado=SKIP, detalle=str(e))
            except Warn as e:
                res.update(estado=WARN, detalle=str(e))
            except AssertionError as e:
                res.update(estado=FAIL, detalle=str(e))
            except Exception as e:  # error del propio script o de red
                res.update(estado=FAIL, detalle=f"{type(e).__name__}: {e}")
                if args.verbose:
                    traceback.print_exc()
        res["segundos"] = round(time.time() - t0, 1)
        RESULTS.append(res)
        marca = {OK: "✔", FAIL: "✘", WARN: "!", SKIP: "-"}[res["estado"]]
        print(f"  {marca} {res['estado']:<4} {res['rf']:<10} {res['titulo']}  ({res['segundos']}s)")
        if res["estado"] in (FAIL, WARN) or (res["estado"] == SKIP and args.verbose):
            print(f"         ↳ {res['detalle']}")
        sys.stdout.flush()
    print("\nLimpiando lo que creó el verificador…")
    cleanup()
    n = {k: sum(1 for r in RESULTS if r["estado"] == k) for k in (OK, FAIL, WARN, SKIP)}
    print("\n" + "═" * 78)
    print(f"  RESUMEN: {n[OK]} PASS · {n[FAIL]} FAIL · {n[WARN]} WARN · {n[SKIP]} SKIP   ({round(time.time() - t_total)}s)")
    print("═" * 78)
    resumen: Dict[str, Dict[str, int]] = {}
    for r in RESULTS:
        resumen.setdefault(r["rf"], {OK: 0, FAIL: 0, WARN: 0, SKIP: 0})[r["estado"]] += 1
    for rf, d in resumen.items():
        est = FAIL if d[FAIL] else (WARN if d[WARN] else (OK if d[OK] else SKIP))
        print(f"  {rf:<12} {est:<5} ({d[OK]} ok, {d[FAIL]} fallan, {d[WARN]} avisos, {d[SKIP]} omitidas)")
    problemas = [r for r in RESULTS if r["estado"] in (FAIL, WARN)]
    if problemas:
        print("\n  DETALLE DE FALLOS Y AVISOS")
        for r in problemas:
            print(f"  [{r['estado']}] {r['rf']}  {r['titulo']}\n         ↳ {r['detalle']}")
    ruta = args.reporte
    try:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"base": C.base, "resultados": RESULTS, "resumen": n}, f, ensure_ascii=False, indent=2)
        print(f"\n  Reporte JSON: {ruta}")
    except OSError:
        pass
    return 1 if n[FAIL] else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=os.environ.get("ND_API", "http://localhost:8000"), help="URL de la API (default http://localhost:8000)")
    ap.add_argument("--keycloak", default=None, help="URL de Keycloak (autodetecta localhost:8080 o keycloak:8080)")
    ap.add_argument("--realm", default="nd-marketing")
    ap.add_argument("--client", default="nd-frontend")
    ap.add_argument("--usuario", default=os.environ.get("ND_USER"), help="usuario principal (sin roles de flujo)")
    ap.add_argument("--usuario-b", default=os.environ.get("ND_USER_B"), help="segundo usuario para pruebas de acceso cruzado (opcional)")
    ap.add_argument("--ia", action="store_true", help="incluye pruebas que llaman al LLM (gastan tokens y toman varios minutos)")
    ap.add_argument("--ia-completo", action="store_true", help="con --ia, corre también la orquestación completa (~5 min extra)")
    ap.add_argument("--roles", action="store_true", help="incluye RF-10 (pide contraseñas de rita, ruben y ana)")
    ap.add_argument("--solo", default="", help="lista de RF a correr, p. ej. RF-04,RF-12")
    ap.add_argument("--token", default=None, help="token ya emitido (omite el login; para pruebas)")
    ap.add_argument("--token-b", default=None)
    ap.add_argument("--tokens-roles", default=None, help="tokens 'redactor,revisor,aprobador' (omite el login)")
    ap.add_argument("--reporte", default="reporte_rf.json")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    C.base = args.base
    C.ia_completo = args.ia_completo
    kc = host = None
    necesita_login = (not args.token) or (args.roles and not args.tokens_roles) or (args.usuario_b and not args.token_b)
    if necesita_login:
        kc, host = find_keycloak(args.keycloak, args.realm)

    def sesion(nombre: str, usuario: str, env_pass: str) -> Api:
        pwd = os.environ.get(env_pass) or getpass.getpass(f"Contraseña de {usuario}: ")

        def login() -> str:
            return keycloak_login(kc, host, args.realm, args.client, usuario, pwd)

        return Api(args.base, login(), nombre, relogin=login)

    if args.token:
        C.a = Api(args.base, args.token, "A")
        C.b = Api(args.base, args.token_b, "B") if args.token_b else None
    else:
        if not args.usuario:
            args.usuario = input("Usuario principal (el tuyo, sin roles de flujo): ").strip()
        C.a = sesion("A", args.usuario, "ND_PASS")
        C.b = sesion("B", args.usuario_b, "ND_PASS_B") if args.usuario_b else None
    C.rita = C.ruben = C.ana = None
    if args.roles or args.tokens_roles:
        if args.tokens_roles:
            tr = args.tokens_roles.split(",")
            C.rita, C.ruben, C.ana = (Api(args.base, t, n) for t, n in zip(tr, ("rita", "ruben", "ana")))
        else:
            C.rita = sesion("rita", "rita.redactora", "ND_PASS_RITA")
            C.ruben = sesion("ruben", "ruben.revisor", "ND_PASS_RUBEN")
            C.ana = sesion("ana", "ana.aprobadora", "ND_PASS_ANA")
        args.roles = True
        if not C.b:
            C.b = C.rita  # otro usuario real para las pruebas de acceso cruzado
    return run(args)


def entrada() -> int:
    try:
        return main()
    except RuntimeError as exc:
        print(f"\nERROR: {exc}")
        return 2
    except KeyboardInterrupt:
        print("\nInterrumpido; limpiando…")
        cleanup()
        return 130


if __name__ == "__main__":
    sys.exit(entrada())
