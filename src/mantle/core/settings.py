from pathlib import Path

from pydantic import PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MANTLE_", hide_input_in_errors=True)

    database_url: SecretStr | None = None
    storage_path: Path = Path("data/storage")
    host: str = "127.0.0.1"
    port: int = 8000

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        url = value.get_secret_value()
        if not url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("MANTLE_DATABASE_URL requires PostgreSQL and the psycopg driver")
        try:
            PostgresDsn(url)
        except ValueError:
            raise ValueError("MANTLE_DATABASE_URL is not a valid PostgreSQL URL") from None
        return value
