"""
Centralised application configuration using Pydantic Settings.
All values are loaded from environment variables (or .env file).
"""
from functools import lru_cache
from typing import List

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
    app_debug: bool = True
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

    # ── Gemini (legacy, kept for reference / rollback) ─────────────────────────
    gemini_api_key: str = ""
    gemini_default_model: str = "gemini-3.6-flash"
    gemini_max_tokens: int = 8192
    gemini_temperature: float = 0.7

    # ── NVIDIA NIM (Nemotron) — active LLM provider ─────────────────────────────
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_default_model: str = "nvidia/nemotron-3-super-120b-a12b"
    nvidia_max_tokens: int = 8192
    nvidia_temperature: float = 0.7
    nvidia_top_p: float = 0.95
    # Nemotron 3 reasons by default. For writing/rewriting tasks that only adds
    # latency AND eats into max_tokens (long chapters got truncated). Off by default.
    nvidia_enable_thinking: bool = False
    # Per-request timeout for the LLM provider. Without it the OpenAI client waits
    # up to 600 s (x2 internal retries) on a stalled NVIDIA request, and the job
    # looks frozen in the UI. Celery already retries the whole task on failure.
    nvidia_timeout_seconds: float = 120.0

    # ── Supabase Storage ──────────────────────────────────────────────────────
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_storage_bucket: str = "nd-assets"

    # ── Redis / Celery ────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance (singleton)."""
    return Settings()


settings = get_settings()
