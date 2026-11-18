# NoonDalton AI Marketing Suite

Full-stack AI-powered marketing content platform. Generates books, proposals, marketing assets, and social posts using Google Gemini (with NVIDIA NIM / Nemotron as fallback) — with a WYSIWYG editor, CRM-lite, analytics dashboard, and an AI chat assistant.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12 + FastAPI |
| Database | Google Cloud Firestore |
| Auth | Keycloak (JWT RS256 via JWKS) |
| LLM | Google Gemini 3.8 Flash · fallback NVIDIA NIM Nemotron 3.5 Lightning (both via OpenAI-compatible API) |
| File Storage | Supabase Storage |
| Async Jobs | Celery + Redis |
| Frontend | React 18 + Vite + Tailwind CSS + Zustand |
| Deploy | Google Cloud Run (API) + Docker (Frontend) |
| CI/CD | GitHub Actions |

---

## Project Structure

```
ND-Marketing-Suite/
├── backend/
│   ├── app/
│   │   ├── config.py              # Pydantic Settings (env vars)
│   │   ├── main.py                # FastAPI app + routers
│   │   ├── dependencies/
│   │   │   └── auth.py            # Keycloak JWT verification
│   │   ├── routers/               # One file per feature module
│   │   │   ├── books.py           # Books + Chapters CRUD + generation
│   │   │   ├── proposals.py       # Proposals CRUD + AI draft + export
│   │   │   ├── customers.py       # CRM-lite + CSV import
│   │   │   ├── assets.py          # Marketing assets generation
│   │   │   ├── templates.py       # Reusable content templates
│   │   │   ├── chat.py            # AI conversational assistant
│   │   │   ├── reports.py         # KPI reports + Excel export
│   │   │   ├── settings.py        # Org settings (CRM, LLM, social)
│   │   │   ├── analysis.py        # SEO / AI-detection / plagiarism
│   │   │   └── jobs.py            # Async job polling
│   │   ├── schemas/               # Pydantic request/response models
│   │   ├── services/
│   │   │   ├── firestore_service.py  # Async Firestore repos
│   │   │   ├── gemini_service.py     # All LLM calls (Gemini / NVIDIA NIM; legacy filename)
│   │   │   └── storage_service.py   # Supabase Storage wrapper
│   │   └── workers/
│   │       ├── celery_app.py         # Celery config (3 queues)
│   │       └── tasks/
│   │           ├── content_tasks.py  # Chapter / proposal generation
│   │           └── asset_tasks.py    # One-pager, whitepaper, social, infographic
│   ├── requirements.txt
│   ├── .env.example
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── api/axios.js           # Axios instance + typed API helpers
│   │   ├── store/authStore.js     # Zustand auth state
│   │   ├── hooks/
│   │   │   ├── useAuth.js         # Keycloak + Zustand combined hook
│   │   │   └── useJobPolling.js   # Long-running job poller (2s interval)
│   │   ├── components/
│   │   │   ├── layout/            # Sidebar + Layout shell
│   │   │   └── ui/                # Button, Badge, Card, Input, Modal, TagInput, Spinner
│   │   └── pages/
│   │       ├── Dashboard.jsx
│   │       ├── books/             # BookList, BookWorkflow (stepper), BookEditor (TipTap)
│   │       ├── proposals/         # ProposalList
│   │       ├── customers/         # CustomerList + CSV import
│   │       ├── assets/            # AssetList + generate modal
│   │       ├── templates/         # TemplateList + variable substitution
│   │       ├── reports/           # KPI cards + Recharts
│   │       ├── settings/          # LLM model, CRM, social connections
│   │       └── chat/              # AI conversational assistant
│   ├── package.json
│   ├── vite.config.js
│   ├── tailwind.config.js
│   └── Dockerfile.dev
├── docker-compose.yml             # Local dev stack (API + worker + Flower + Redis + Keycloak + Frontend)
└── .github/workflows/
    ├── ci.yml                     # Lint + test on PR
    └── deploy.yml                 # Auto-deploy to Cloud Run on develop push
```

---

## Quick Start (Local Development)

### Prerequisites
- Docker + Docker Compose
- Node 20+
- Python 3.12+
- A Google Cloud project with Firestore enabled
- Google Gemini API key (company key) — or an NVIDIA NIM API key (build.nvidia.com) as fallback
- Supabase project (for storage)

### 1. Clone and configure environment

```bash
cp backend/.env.example backend/.env
# Fill in all values in backend/.env
```

Required environment variables:

```env
# App
APP_NAME=NoonDalton AI Marketing Suite
APP_ENV=development
APP_DEBUG=true
APP_SECRET_KEY=your-secret-key

# Keycloak
KEYCLOAK_URL=http://localhost:8080
KEYCLOAK_REALM=nd-marketing
KEYCLOAK_CLIENT_ID=nd-backend

# Google Cloud / Firestore
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_APPLICATION_CREDENTIALS=/path/to/service-account.json
FIRESTORE_DATABASE=(default)

# LLM: gemini (default) | nvidia
LLM_PROVIDER=gemini
GEMINI_API_KEY=your-gemini-api-key
GEMINI_DEFAULT_MODEL=gemini-3.8-flash
NVIDIA_API_KEY=your-nvidia-api-key
NVIDIA_DEFAULT_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b

# Supabase Storage
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_KEY=your-service-role-key
SUPABASE_STORAGE_BUCKET=nd-assets

# Redis / Celery
REDIS_URL=redis://localhost:6379/0
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
```

### 2. Start with Docker Compose

```bash
docker compose up --build
```

Services started:
- **API**: http://localhost:8000 (FastAPI + Swagger at /docs)
- **Frontend**: http://localhost:5173 (Vite dev server)
- **Keycloak**: http://localhost:8080 (admin console; reachable only from this machine)
- **Flower** (Celery monitor): http://localhost:5555
- **Redis**: localhost:6379

### 3. Configure Keycloak

The realm is versioned in `keycloak/import/realm-nd-marketing.json` (settings, clients
`nd-frontend` / `nd-backend`, realm roles; **no users, no secrets**). On a fresh install
`docker compose up` imports it automatically (`start-dev --import-realm`); an existing realm
is never overwritten.

1. Open http://localhost:8080/admin (admin console, only on this machine) and create your user
   in the `nd-marketing` realm.
2. Approval workflow (RF-MKT-10), optional: `powershell -ExecutionPolicy Bypass -File scripts\keycloak\roles_aprobacion.ps1`
   creates one test user per role (`rita.redactora`, `ruben.revisor`, `ana.aprobadora`; the
   password is asked at runtime). A user without any of these roles works in individual mode.
3. Realm created before the security hardening: run
   `powershell -ExecutionPolicy Bypass -File scripts\keycloak\endurecer_realm.ps1` once
   (PKCE S256 required for `nd-frontend`, no password grant on the realm's `admin-cli`).
   Fresh installs already get these values from the versioned realm.
4. After changing the realm (new client, role, setting), refresh the backup with
   `scripts\keycloak\exportar_realm.ps1` and review the raw export before replacing the versioned file.

### 4. Run backend directly (without Docker)

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 5. Run Celery worker

```bash
cd backend
celery -A app.workers.celery_app worker --loglevel=info -Q default,llm,exports --concurrency=2
```

### 6. Run frontend

```bash
cd frontend
npm install
npm run dev
```

---

## API Reference

Full API documentation is available at `/docs` (Swagger UI) when running in development mode.

Key endpoint groups:

| Prefix | Description |
|---|---|
| `GET /health` | Health check (used by Cloud Run) |
| `/api/v1/books` | Book concepts + chapters + AI generation |
| `/api/v1/proposals` | Commercial proposals + AI draft + PDF/DOCX export |
| `/api/v1/customers` | CRM-lite CRUD + CSV bulk import |
| `/api/v1/assets` | One-pagers, whitepapers, social posts, infographics |
| `/api/v1/templates` | Reusable prompt/content templates |
| `/api/v1/chat` | AI conversational assistant (multi-turn, active LLM provider) |
| `/api/v1/reports` | KPI overview + per-book stats + Excel export |
| `/api/v1/settings` | Org-level config (LLM model, CRM, social) |
| `/api/v1/analysis` | SEO evaluation of any text (RF-MKT-06, deterministic score + checklist), AI-detection, originality check |
| `/api/v1/seo` | SEO of a stored piece (RF-MKT-06): focus keyword, SEO title, meta description, slug, evaluation and AI suggestions |
| `/api/v1/orchestration` | Multi-agent pipeline (RF-MKT-03): research → writing → SEO review → design, with the hand-off of each stage |
| `/api/v1/analytics` | Content analytics (RF-MKT-11): metrics per published piece, period summary, CSV import |
| `/api/v1/reviews` | Review and approval workflow (RF-MKT-05/10): submit → review → approve, shared review queue, roles from Keycloak |
| `/api/v1/jobs/{id}` | Poll async job status and progress |

### Authentication

All `/api/v1/*` endpoints require a valid Keycloak JWT in the `Authorization: Bearer <token>` header.

### Async pattern

Long-running operations (content generation, exports) use an async job pattern:

```
POST /api/v1/books/{id}/chapters/generate
→ 202 { "job_id": "abc123" }

GET /api/v1/jobs/abc123
→ { "status": "processing", "progress": 45 }
→ { "status": "completed", "progress": 100, "result": {...} }
```

---

## Deployment (Google Cloud Run)

The GitHub Actions workflow in `.github/workflows/deploy.yml` automatically deploys to Cloud Run when you push to the `develop` branch.

### Manual deploy

```bash
# Build and push
docker build -t europe-west1-docker.pkg.dev/PROJECT_ID/nd-marketing/nd-marketing-api:latest ./backend
docker push europe-west1-docker.pkg.dev/PROJECT_ID/nd-marketing/nd-marketing-api:latest

# Deploy
gcloud run deploy nd-marketing-api \
  --image europe-west1-docker.pkg.dev/PROJECT_ID/nd-marketing/nd-marketing-api:latest \
  --region europe-west1 \
  --platform managed \
  --allow-unauthenticated
```

---

## Development Notes

### Adding a new feature module

1. Create `backend/app/schemas/myfeature.py` (Pydantic models)
2. Create `backend/app/routers/myfeature.py` (FastAPI router)
3. Register in `backend/app/main.py`
4. If async jobs needed: add tasks to `backend/app/workers/tasks/`
5. Create `frontend/src/api/axios.js` typed helper
6. Create `frontend/src/pages/myfeature/` page components
7. Add route in `frontend/src/App.jsx`
8. Add nav item in `frontend/src/components/layout/Sidebar.jsx`

### Firestore data model

```
books/{bookId}
  ├── title, description, status, userId, ...
  └── chapters/{chapterId}
        ├── title, content (HTML), orderIndex, status
        └── ...

proposals/{proposalId}
jobs/{jobId}
customers/{customerId}
templates/{templateId}
assets/{assetId}
settings/{userId}   ← keyed by user ID (one doc per org)
publications/{publicationId}
  └── metrics[]     ← RF-MKT-11: dated snapshots (impressions, reactions,
                       comments, shares, clicks, leads), one per day
agent_runs/{runId}      ← RF-MKT-03: brief, stages (status, hand-off note, output)
review_queue/{kind:id}  ← RF-MKT-10: index of pieces waiting for a reviewer /
                          approver (the source of truth is each piece's `review`)
```

### LLM provider and model selection

`LLM_PROVIDER` picks the provider: `gemini` (default) or `nvidia`. Both are called through their OpenAI-compatible endpoints with the same client, retries and brand-guideline logic; if `LLM_PROVIDER=gemini` has no `GEMINI_API_KEY`, the app falls back to NVIDIA and logs a warning. After changing it: `docker compose up -d --force-recreate api worker`.

Gemini (company key since 2026-10-22): `GEMINI_DEFAULT_MODEL` defaults to `gemini-3.8-flash`. Measured on 2026-10-22 for a ~1,000-word chapter: 3.8-flash 27 s, 3.5-flash 17 s, 3.5-flash-lite 7 s, 3.1-pro-preview 58 s; the 2.5 models are no longer available to new users (404). Gemini 3 reasons before answering and those tokens count against `GEMINI_MAX_TOKENS` (default 16384): a low value cuts the text. `GEMINI_REASONING_EFFORT` (`minimal`/`low`/`medium`/`high`) is optional.

NVIDIA (fallback):

The LLM provider is NVIDIA NIM (OpenAI-compatible API). The model is configured with the `NVIDIA_DEFAULT_MODEL` env var; the default is `nvidia/nemotron-3.5-lightning-30b-a3b`.
Sampling is controlled with `NVIDIA_MAX_TOKENS` and `NVIDIA_TEMPERATURE`. `NVIDIA_ENABLE_THINKING` is only sent when set (`true` / `false`, default `false`); leave it empty for models that reject it. Each LLM call is retried up to `NVIDIA_RETRIES` times (default 2) on timeouts, 429 and 5xx; `NVIDIA_TIMEOUT_SECONDS` defaults to 240.

NVIDIA rotates the models on its free hosted API. If every generation fails with `404 Function '…' Not found for account`, the model was retired: choose a current one at build.nvidia.com/models and update `NVIDIA_DEFAULT_MODEL` (then `docker compose up -d --force-recreate api worker`). On 2026-10-20 `nemotron-3-super-120b-a12b` was retired and replaced by `nemotron-3.5-super-vl-120b-a12b`; `deepseek-ai/deepseek-v4.1-flash` timed out. On 2026-10-21 Super VL timed out on long chapters and returned intermittent HTTP 500, so the default moved to `nemotron-3.5-lightning-30b-a3b`. The project used Google Gemini until 2026-09-22; the module name `gemini_service.py` is kept for compatibility.

---

## License

Proprietary — NoonDalton © 2026
