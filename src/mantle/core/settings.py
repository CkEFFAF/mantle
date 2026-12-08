from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PostgresDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

type TrustedProxies = tuple[IPv4Network | IPv6Network, ...]


class PasswordKdfSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    time_cost: int = Field(default=3, ge=1, le=10)
    memory_cost_kib: int = Field(default=65536, ge=8, le=262144)
    parallelism: int = Field(default=1, ge=1, le=8)
    concurrency: int = Field(default=4, ge=1, le=16)

    @model_validator(mode="after")
    def validate_memory_per_lane(self) -> "PasswordKdfSettings":
        if self.memory_cost_kib < 8 * self.parallelism:
            raise ValueError("Argon2 needs at least 8 KiB per lane")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MANTLE_", hide_input_in_errors=True)

    database_url: SecretStr | None = None
    storage_path: Path = Path("data/storage")
    secrets_dir: Path = Path("data/secrets")
    password_kdf: PasswordKdfSettings = Field(default_factory=PasswordKdfSettings)
    log_format: Literal["json", "text"] = "json"
    metrics_bind: str = "127.0.0.1:9090"
    host: str = "127.0.0.1"
    port: int = 8000
    trusted_proxies: TrustedProxies = ()
    database_pool_min_size: int = Field(default=1, ge=0, le=100)
    database_pool_max_size: int = Field(default=10, ge=1, le=200)
    database_command_timeout: float = Field(default=5, gt=0, le=3600)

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
