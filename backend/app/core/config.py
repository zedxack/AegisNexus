from functools import lru_cache
from pathlib import Path

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

# Repo-root .env (used when running on the host); in Docker, real env vars win.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    app_name: str = "AegisNexus"
    app_version: str = "0.1.0"

    # Background maintenance loop (all intervals in seconds; tests use short ones).
    maintenance_enabled: bool = True
    partition_days_ahead: int = 3
    partition_check_interval_seconds: float = 3600
    prune_interval_seconds: float = 86400
    retention_days: int = 30
    offline_after_seconds: float = 60
    offline_check_interval_seconds: float = 15

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str
    postgres_password: str
    postgres_db: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
