from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./briefready.db"
    llm_provider: str = "openai"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"
    model_name: str = "deterministic-v1"
    model_version: str = "1.0.0"
    prompt_version: str = "v2"
    max_input_chars: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    nli_enabled: bool = True
    nli_model: str = "cross-encoder/nli-deberta-v3-xsmall"
    nli_revision: str = "a150876415327c80daeff35ca6f68f5ed8cf5c24"
    nli_validation_state: str = "benchmarked_holdout_12_authored"
    nli_entailment_threshold: float = 0.35
    nli_contradiction_threshold: float = 0.8
    pricing_file: str = "evaluations/datasets/model_pricing.json"
    secret_key_file: str = ".briefready_secret_key"
    generated_projects_dir: str = ".generated_projects"
    exports_dir: str = ".exports"
    deploy_target_url: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    xai_base_url: str = "https://api.x.ai/v1"
    xai_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_api_key: str = ""
    preview_timeout_seconds: int = 20
    build_timeout_seconds: int = 120
    auto_fix_max_cycles: int = 3
    # Round 3: authentication, sessions and collaboration.
    session_ttl_hours: float = 12
    # Optional short-TTL override (in seconds). When set, takes precedence over
    # SESSION_TTL_HOURS for session expiry metadata and cookie Max-Age.
    session_ttl_seconds: int | None = None
    session_cookie_name: str = "briefready_session"
    csrf_cookie_name: str = "briefready_csrf"
    cookie_samesite: str = "lax"  # use "none" + COOKIE_SECURE=true for cross-site deploys
    cookie_secure: bool = False
    invitation_ttl_hours: float = 72
    seed_demo_accounts: bool = True
    login_max_attempts_per_minute: int = 20
    # In-memory analysis endpoint rate limit (requests per minute per client IP).
    analysis_rate_limit_per_minute: int = 100
    # HTTP header used by the frontend to select the active workspace.
    workspace_header: str = "X-Workspace-Id"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("session_ttl_hours")
    @classmethod
    def _validate_session_ttl_hours(cls, value: float) -> float:
        if not (0 < value <= 24 * 30):
            raise ValueError("SESSION_TTL_HOURS must be greater than 0 and at most 720 (30 days)")
        return value

    @field_validator("session_ttl_seconds")
    @classmethod
    def _validate_session_ttl_seconds(cls, value: int | None) -> int | None:
        if value is None:
            return value
        if not (0 < value <= 24 * 30 * 3600):
            raise ValueError("SESSION_TTL_SECONDS must be greater than 0 and at most 2592000 (30 days)")
        return value

    @field_validator("analysis_rate_limit_per_minute")
    @classmethod
    def _validate_analysis_rate_limit(cls, value: int) -> int:
        if not (1 <= value <= 100000):
            raise ValueError("ANALYSIS_RATE_LIMIT_PER_MINUTE must be between 1 and 100000")
        return value

    @property
    def effective_session_ttl_seconds(self) -> int:
        """Session lifetime in seconds (SESSION_TTL_SECONDS wins when present)."""
        if self.session_ttl_seconds is not None:
            return int(self.session_ttl_seconds)
        return int(round(float(self.session_ttl_hours) * 3600))

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
