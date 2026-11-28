"""
Centralised application configuration using Pydantic Settings.
All values are loaded from environment variables (or .env file).
"""
from functools import lru_cache
from typing import List, Literal, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────────────────────
    app_name: str = "NoonDalton AI Marketing Suite"
    app_env: str = "development"
    app_debug: bool = False   # True only in local dev (docker-compose sets it): exposes /docs
    cors_origins: List[str] = ["http://localhost:5173", "http://localhost:3000"]

    # ── Keycloak ──────────────────────────────────────────────────────────────
    keycloak_url: str = "http://localhost:8080"
    keycloak_realm: str = "nd-marketing"
    keycloak_client_id: str = "nd-backend"
    keycloak_client_secret: str = ""
    # URL used by the backend to reach Keycloak when it differs from the
    # public one (e.g. http://keycloak:8080 inside docker-compose). The token
    # issuer is still validated against keycloak_url.
    keycloak_internal_url: str = ""
    # Extra public URLs Keycloak is reached through (comma-separated), e.g. the
    # ngrok domain of the public demo. Tokens issued there carry that issuer, so
    # it is accepted in addition to keycloak_url (local login keeps working).
    keycloak_public_urls: str = ""
    # Clients whose access tokens the API accepts (comma-separated `azp`).
    # Tokens minted for other clients of the realm (admin-cli, account…) are
    # rejected, as are ID / refresh tokens.
    keycloak_allowed_clients: str = "nd-frontend"

    @property
    def keycloak_jwks_url(self) -> str:
        base = self.keycloak_internal_url or self.keycloak_url
        return (
            f"{base}/realms/{self.keycloak_realm}"
            "/protocol/openid-connect/certs"
        )

    @property
    def keycloak_issuer(self) -> str:
        return f"{self.keycloak_url}/realms/{self.keycloak_realm}"

    @property
    def keycloak_allowed_client_ids(self) -> List[str]:
        return [c.strip() for c in self.keycloak_allowed_clients.split(",") if c.strip()]

    @property
    def keycloak_issuers(self) -> List[str]:
        """Every accepted token issuer: keycloak_url plus keycloak_public_urls."""
        bases = [self.keycloak_url] + [u.strip() for u in self.keycloak_public_urls.split(",")]
        out: List[str] = []
        for base in bases:
            base = base.rstrip("/")
            issuer = f"{base}/realms/{self.keycloak_realm}"
            if base and issuer not in out:
                out.append(issuer)
        return out

    # ── Google Cloud / Firestore ──────────────────────────────────────────────
    google_cloud_project: str = ""
    google_application_credentials: str = ""
    firestore_database: str = "(default)"

    # ── AI jobs per user ──────────────────────────────────────────────────────
    # How many AI jobs one user can have running at the same time, so one person
    # cannot fill the Celery queue and make everyone else wait.
    ai_max_active_jobs: int = 3

    # ── LLM provider ──────────────────────────────────────────────────────────
    # Both are reached through their OpenAI-compatible endpoints with the same
    # client; switch with LLM_PROVIDER in .env (no code change).
    #   gemini → company API key provided by the client (22-oct-2026). Default.
    #   nvidia → free hosted NIM models; fallback when there is no Gemini key.
    llm_provider: Literal["gemini", "nvidia"] = "gemini"

    # Scope guard: the AI only works on marketing (app/services/domain_guard.py). Kill switch in case the
    # classifier misbehaves in production: SCOPE_GUARD_ENABLED=false lets every request through.
    scope_guard_enabled: bool = True

    # ── Google Gemini (OpenAI-compatible endpoint) ───────────────────────────
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    # 22-oct-2026 test with the company key, ~1.000-word chapter: 3.8-flash 27 s,
    # 3.5-flash 17 s, 3.5-flash-lite 7 s, 3.1-pro-preview 58 s; 2.5-* retired (404).
    gemini_default_model: str = "gemini-3.8-flash"
    # Gemini 3 models reason before answering and that counts against max_tokens:
    # with 800 tokens a short post came back cut. Keep plenty of room.
    gemini_max_tokens: int = 16384
    gemini_temperature: float = 0.7
    gemini_top_p: float = 0.95
    # Optional reasoning_effort ("minimal" / "low" / "medium" / "high"); empty =
    # not sent, the model decides. Lower = faster, shallower.
    gemini_reasoning_effort: Optional[str] = None
    gemini_timeout_seconds: float = 240.0
    gemini_retries: int = 2

    # ── Embeddings for the knowledge base (semantic side of app/services/rag.py) ──────────────────────────
    # The question is embedded with Gemini (native REST API, same GEMINI_API_KEY) and compared against the
    # vectors precomputed by scripts/build_kb_embeddings.py. Anything missing (no key, no index, timeout, API
    # error) falls back to the lexical retrieval, so the chat never depends on this. EMBEDDINGS_ENABLED=false
    # turns it off.
    embeddings_enabled: bool = True
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768
    embedding_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    embedding_timeout_seconds: float = 4.0
    # Cosine floor for a chunk to enter through the semantic door. Calibrated on 28-nov-2026 with
    # scripts/probe_kb_search.py: in-domain questions (ES and EN) peak at 0.63-0.75, off-topic ones at 0.49-0.53.
    # Re-run the probe after changing the embedding model or the knowledge base substantially.
    embedding_min_similarity: float = 0.58

    # ── NVIDIA NIM (Nemotron) — fallback LLM provider ───────────────────────────
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    # NVIDIA rotates the models of its free hosted API, so keep this configurable.
    #   20-oct-2026: nemotron-3-super-120b-a12b retired (404 "Function not found").
    #   21-oct-2026: nemotron-3.5-super-vl-120b-a12b timed out on long chapters and
    #                answered HTTP 500 under load → nemotron-3.5-lightning-30b-a3b
    #                (fast and stable; used for the client demo).
    nvidia_default_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    # Room for the reasoning trace + a long chapter (reasoning also counts here).
    nvidia_max_tokens: int = 16384
    nvidia_temperature: float = 0.7
    nvidia_top_p: float = 0.95
    # Reasoning toggle sent as chat_template_kwargs.enable_thinking.
    #   None  (unset / empty) → not sent; the model uses its own default.
    #   False / True          → sent explicitly.
    # Lightning accepts the switch and writes much faster without reasoning, so the
    # default is False. Nemotron 3.5 Super VL returns HTTP 500 with False: leave it
    # empty (None) for models that reject the switch.
    nvidia_enable_thinking: Optional[bool] = False
    # Per-request timeout for the LLM provider. Without it the OpenAI client waits
    # up to 600 s (x2 internal retries) on a stalled NVIDIA request, and the job
    # looks frozen in the UI. A long chapter can need more than 120 s.
    nvidia_timeout_seconds: float = 240.0
    # Retries of ONE LLM call on transient provider errors (timeout, 429, 5xx,
    # connection). Task-level Celery retries redo the whole book; a chapter that
    # failed inside "generate all" was simply skipped before these existed.
    nvidia_retries: int = 2

    @field_validator("nvidia_enable_thinking", "gemini_reasoning_effort", mode="before")
    @classmethod
    def _empty_is_unset(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("llm_provider", "library_storage", mode="before")
    @classmethod
    def _provider_lower(cls, v):
        return v.strip().lower() if isinstance(v, str) else v

    # ── Supabase Storage ──────────────────────────────────────────────────────
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_storage_bucket: str = "nd-assets"

    @field_validator("supabase_url", mode="before")
    @classmethod
    def _supabase_base_url(cls, v):
        # The dashboard's "API URL" ends in /rest/v1/; the client needs the bare project URL.
        if not isinstance(v, str):
            return v
        v = v.strip().rstrip("/")
        for suffix in ("/rest/v1", "/storage/v1"):
            if v.endswith(suffix):
                v = v[: -len(suffix)]
        return v

    # ── Content library (RF-MKT-04) ───────────────────────────────────────────
    # Where brand files (logos, images, PDFs) go: "local" = a volume mounted at
    # library_storage_dir; "supabase" = the private bucket supabase_storage_bucket.
    library_storage: Literal["local", "supabase"] = "local"
    library_storage_dir: str = "/data/library"
    library_max_upload_mb: int = 5

    # ── Redis / Celery ────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance (singleton)."""
    return Settings()


settings = get_settings()
