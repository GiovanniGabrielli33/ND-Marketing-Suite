"""
NoonDalton AI Marketing Suite — FastAPI application entry point.
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.middleware.body_limit import BodySizeLimitMiddleware
from app.services.firestore_service import AIQuotaExceeded
from app.services.pdf_render import RenderBusy
from app.routers import (
    health, books, jobs, proposals, customers,
    settings as settings_router, chat, reports,
    assets, templates, analysis, publishing, personalization, campaigns, publications,
    book_export, dashboard, library, reviews, analytics, seo, orchestration,
)

# ── App instance ──────────────────────────────────────────────────────────────
app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Backend API for the NoonDalton AI Marketing Suite.",
    docs_url="/docs" if settings.app_debug else None,
    redoc_url="/redoc" if settings.app_debug else None,
    openapi_url="/openapi.json" if settings.app_debug else None,
)

# Middleware order: the LAST one added is the OUTERMOST. CORS goes last so that every
# response, including the 413 from the size limit, carries its headers (otherwise the
# browser reports a CORS error instead of "too large").
# ── Request size: the largest legit body is a library upload (+1 MB of form
# overhead); anything bigger is rejected before it is read.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=(settings.library_max_upload_mb + 1) * 1024 * 1024)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Too many AI jobs running for the user → 429 (raised by JobsRepo.create_job)
@app.exception_handler(AIQuotaExceeded)
async def _ai_quota_exceeded(_request: Request, exc: AIQuotaExceeded) -> JSONResponse:
    return JSONResponse(status_code=429, content={"detail": str(exc)})


# ── Every PDF render slot busy (see services/pdf_render.py) → 503
@app.exception_handler(RenderBusy)
async def _render_busy(_request: Request, _exc: RenderBusy) -> JSONResponse:
    return JSONResponse(status_code=503, headers={"Retry-After": "30"},
                        content={"detail": "Hay varias exportaciones a PDF en curso. Intenta de nuevo en unos segundos."})


# ── Routers ───────────────────────────────────────────────────────────────────
API_PREFIX = "/api/v1"

# Health (no prefix — used by Cloud Run health checks)
app.include_router(health.router)

# Core feature routers
app.include_router(books.router,             prefix=API_PREFIX)
app.include_router(jobs.router,              prefix=API_PREFIX)
app.include_router(proposals.router,         prefix=API_PREFIX)
app.include_router(customers.router,         prefix=API_PREFIX)
app.include_router(settings_router.router,   prefix=API_PREFIX)
app.include_router(chat.router,              prefix=API_PREFIX)
app.include_router(reports.router,           prefix=API_PREFIX)
app.include_router(assets.router,            prefix=API_PREFIX)
app.include_router(templates.router,         prefix=API_PREFIX)
app.include_router(analysis.router,          prefix=API_PREFIX)
app.include_router(publishing.router,        prefix=API_PREFIX)
app.include_router(personalization.router,   prefix=API_PREFIX)
app.include_router(campaigns.router,         prefix=API_PREFIX)
app.include_router(publications.router,      prefix=API_PREFIX)
app.include_router(book_export.router,       prefix=API_PREFIX)
app.include_router(dashboard.router,         prefix=API_PREFIX)
app.include_router(library.router,           prefix=API_PREFIX)
app.include_router(reviews.router,           prefix=API_PREFIX)
app.include_router(analytics.router,         prefix=API_PREFIX)
app.include_router(seo.router,               prefix=API_PREFIX)
app.include_router(orchestration.router,     prefix=API_PREFIX)
