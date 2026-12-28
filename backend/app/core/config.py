"""Application configuration.

Keep the working product name in one constant (`APP_NAME`) so it can be changed cleanly.
"""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.auth import canonical_origin

APP_NAME = "DueWatch"
APP_VERSION = "0.1.0"

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = APP_NAME
    app_version: str = APP_VERSION
    env: Environment = "development"
    log_level: str = "INFO"

    database_url: str = ""
    scheduler_secret: str = ""
    startup_db_connect_timeout_seconds: int = Field(default=10, ge=1, le=60)
    startup_db_max_attempts: int = Field(default=3, ge=1, le=10)
    startup_db_retry_delay_seconds: float = Field(default=2.0, ge=0, le=30)

    # Bounded, resumable hourly tick. The lease must outlast the soft budget so a
    # job running inside an active tick is never reclaimed by an overlapping tick.
    tick_batch_limit: int = Field(default=20, ge=1, le=100)
    tick_soft_budget_seconds: float = Field(default=45.0, gt=0, le=75)
    tick_job_lease_seconds: int = Field(default=300, ge=60, le=3600)
    tick_retry_base_seconds: int = Field(default=60, ge=1, le=3600)
    tick_retry_max_seconds: int = Field(default=3600, ge=1, le=86400)
    # Shared secret with the Pages Function proxy for signing the end-client IP
    # forwarded in X-Client-IP-Signature. Optional: when unset or blank, auth
    # rate limits fall back to the direct peer host instead of trusting headers.
    proxy_shared_secret: str = ""
    enable_test_auth: bool = False
    allowed_origins: str = Field(default="")

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""

    # Email reminders (Brevo HTTPS API). Sending is opt-in per deployment so a
    # missing or newly configured provider can never surprise existing users.
    email_sending_enabled: bool = False
    brevo_api_key: str = ""
    brevo_sender_email: str = ""
    brevo_sender_name: str = "DueWatch"
    email_daily_limit: int = Field(default=300, ge=1, le=300)
    email_max_attempts: int = Field(default=5, ge=1, le=20)
    email_retry_base_seconds: int = Field(default=300, ge=1, le=86400)
    email_retry_max_seconds: int = Field(default=3600, ge=1, le=86400)
    email_send_timeout_seconds: float = Field(default=10.0, gt=0, le=30)
    email_claim_lease_seconds: int = Field(default=300, ge=60, le=3600)

    @property
    def allowed_origin_list(self) -> list[str]:
        """Trusted browser origins for CSRF checks.

        Explicit ``ALLOWED_ORIGINS`` entries take precedence. When unset or
        blank, the public origin is derived from ``GOOGLE_REDIRECT_URI`` so the
        browser-facing origin works even though the backend host differs behind
        the Pages proxy. Never derives from request Host or forwarded headers.
        """
        origins: list[str] = []
        for raw in self.allowed_origins.split(","):
            origin = canonical_origin(raw)
            if origin is not None and origin not in origins:
                origins.append(origin)
        if origins:
            return origins
        redirect_origin = canonical_origin(self.google_redirect_uri, allow_path=True)
        return [redirect_origin] if redirect_origin is not None else []

    @model_validator(mode="after")
    def _validate_tick_timing(self) -> Self:
        if self.tick_job_lease_seconds <= self.tick_soft_budget_seconds:
            raise ValueError(
                "TICK_JOB_LEASE_SECONDS must be greater than TICK_SOFT_BUDGET_SECONDS."
            )
        if self.tick_retry_max_seconds < self.tick_retry_base_seconds:
            raise ValueError("TICK_RETRY_MAX_SECONDS must be at least TICK_RETRY_BASE_SECONDS.")
        if self.email_retry_max_seconds < self.email_retry_base_seconds:
            raise ValueError("EMAIL_RETRY_MAX_SECONDS must be at least EMAIL_RETRY_BASE_SECONDS.")
        return self

    def validate_startup(self) -> None:
        if self.env == "production" and self.enable_test_auth:
            raise RuntimeError("ENABLE_TEST_AUTH must never be enabled when ENV=production.")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_startup()
    return settings
