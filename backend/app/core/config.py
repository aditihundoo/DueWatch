"""Application configuration.

Keep the working product name in one constant (`APP_NAME`) so it can be changed cleanly.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    enable_test_auth: bool = False
    allowed_origins: str = Field(default="http://localhost:5173")

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""

    @property
    def allowed_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    def validate_startup(self) -> None:
        if self.env == "production" and self.enable_test_auth:
            raise RuntimeError("ENABLE_TEST_AUTH must never be enabled when ENV=production.")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_startup()
    return settings
