"""Central settings. Everything comes from env / .env — no secrets in code."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_DIR = _BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_REPO_DIR / ".env"), str(_BACKEND_DIR / ".env")),
        extra="ignore",
    )

    # SEC
    sec_user_agent_email: str = "you@example.com"
    sec_user_agent_app: str = "research-agent"
    sec_max_rps: float = 8.0  # SEC fair-access limit is 10 req/s

    # DB
    database_url: str = "postgresql+psycopg://research:research@localhost:5432/research"

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, v: str) -> str:
        # Hosted Postgres (Neon, Render, Supabase) hands out postgres:// or postgresql:// URLs;
        # SQLAlchemy needs the driver named.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    # LLMs
    llm_fast_provider: str = "ollama"
    llm_fast_model: str = "gemma3:4b"
    llm_strong_provider: str = "ollama"
    llm_strong_model: str = "gemma3:4b"
    ollama_base_url: str = "http://localhost:11434"
    ollama_num_ctx: int = 8192
    llm_timeout_s: float = 180.0  # per call, measured after acquiring a concurrency slot
    llm_max_concurrency: int = 0  # 0 = auto: 1 for local Ollama, 4 for hosted APIs
    # Provider keys: read from .env here and passed to the client explicitly
    # (pydantic-settings does not export .env values into os.environ).
    openai_api_key: SecretStr = SecretStr("")
    google_api_key: SecretStr = SecretStr("")
    groq_api_key: SecretStr = SecretStr("")

    # Budget
    run_budget_usd: float = 0.50
    run_budget_tokens: int = 200_000

    # News
    tavily_api_key: str = ""

    # Tracing
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Tools
    tool_timeout_s: float = 12.0
    tool_max_retries: int = Field(default=2, ge=0, le=5)

    briefs_dir: Path = _REPO_DIR / "briefs"

    # App / auth
    environment: str = "dev"  # dev | prod
    jwt_secret: str = ""  # required in prod; generate with: python -c "import secrets;print(secrets.token_urlsafe(48))"
    jwt_issuer: str = "research-agent"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # Email/password sign-up. Off: users sign up with Google so one person can't farm
    # free credits with throwaway addresses. Admins still sign in with a password (CLI).
    allow_registration: bool = False
    max_concurrent_runs: int = 3  # per API process
    login_max_failures: int = 5  # per (email, ip) within the window below
    login_window_minutes: int = 15

    # Shared secret the web app sends on every call (X-Internal-Key). Set it when the API has
    # a public URL (e.g. Render free tier), so only the web app can call it. Empty = off.
    internal_api_key: SecretStr = SecretStr("")

    # Public URL of the web app (OAuth redirect + payment return URLs).
    app_url: str = "http://localhost:3000"

    # Google sign-in (OAuth 2.0 web client from Google Cloud Console).
    # Authorized redirect URI to register there: {APP_URL}/api/auth/google/callback
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    # Comma-separated email domains accepted from Google. Empty = any verified Google account.
    google_allowed_domains: str = "gmail.com,googlemail.com"

    # Credits: one per brief, for the lifetime of the account. Admins are unlimited.
    free_runs: int = Field(default=1, ge=0)

    # Razorpay (test mode works without KYC): a one-time pack of credits.
    razorpay_key_id: str = ""
    razorpay_key_secret: SecretStr = SecretStr("")
    razorpay_webhook_secret: SecretStr = SecretStr("")
    plan_name: str = "Basic"
    plan_price_minor: int = Field(default=85000, ge=100)  # smallest unit: 85000 paise = Rs 850
    plan_currency: str = "inr"
    plan_credits: int = Field(default=10, ge=1)

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())

    @property
    def billing_enabled(self) -> bool:
        return bool(self.razorpay_key_id and self.razorpay_key_secret.get_secret_value())

    @property
    def razorpay_test_mode(self) -> bool:
        return self.razorpay_key_id.startswith("rzp_test_")

    @property
    def public_app_url(self) -> str:
        return self.app_url.rstrip("/")

    @property
    def is_prod(self) -> bool:
        return self.environment.lower() == "prod"

    @property
    def sec_user_agent(self) -> str:
        return f"{self.sec_user_agent_app} {self.sec_user_agent_email}"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
