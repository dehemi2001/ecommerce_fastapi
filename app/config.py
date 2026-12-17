from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    secret_key: str = "dev-insecure-secret-key-change-in-production"
    debug: bool = True

    # Database: sqlite (default) or postgresql
    db_engine: str = "sqlite"
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "ecommerce_fastapi"
    db_user: str = "master"
    db_password: str = ""
    sqlite_path: Path = BASE_DIR / "db.sqlite3"
    database_url_override: str | None = None

    # SMTP
    email_host: str = ""
    email_port: int = 587
    email_host_user: str = ""
    email_host_password: str = ""
    email_use_tls: bool = True

    # PayPal
    paypal_client_id: str = (
        "ATRgIwkfnzwnYFUuTejWM9CEE7O-usHxU08MTEcN4m443nOsdKKIftHrm4MMc8tIXao-NV31ddnlZjZo"
    )

    # Sessions
    session_expire_seconds: int = 3600  # 1 hour idle timeout

    # Paths
    media_root: Path = BASE_DIR / "media"
    static_root: Path = BASE_DIR / "app" / "static"
    templates_dir: Path = BASE_DIR / "app" / "templates"

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        if self.db_engine == "postgresql":
            user = quote_plus(self.db_user)
            password = quote_plus(self.db_password)
            return (
                f"postgresql+asyncpg://{user}:{password}"
                f"@{self.db_host}:{self.db_port}/{self.db_name}"
            )
        return f"sqlite+aiosqlite:///{self.sqlite_path.as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
