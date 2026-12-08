from pathlib import Path

from pydantic import Field, PostgresDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MANTLE_", hide_input_in_errors=True)

    database_url: SecretStr | None = None
    storage_path: Path = Path("data/storage")
    host: str = "127.0.0.1"
    port: int = 8000
    database_pool_min_size: int = Field(default=1, ge=0, le=100)
    database_pool_max_size: int = Field(default=10, ge=1, le=200)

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

    @model_validator(mode="after")
    def validate_pool_bounds(self) -> "Settings":
        if self.database_pool_min_size > self.database_pool_max_size:
            raise ValueError("The database pool minimum size exceeds its maximum size")
        return self
