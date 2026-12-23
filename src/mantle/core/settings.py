from ipaddress import IPv4Network, IPv6Network, ip_address
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from mantle_protocol.model_completion import ModelName, loopback_base_url
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PostgresDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

type TrustedProxies = tuple[IPv4Network | IPv6Network, ...]
type SmtpSecurity = Literal["starttls", "tls", "plain"]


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
    library_quota_bytes: int = Field(default=50_000_000_000, ge=1, le=5_000_000_000_000)
    s3_endpoint: str | None = None
    s3_bucket: str | None = Field(
        default=None, min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9.-]+[a-z0-9]$"
    )
    s3_region: str = Field(default="us-east-1", pattern=r"^[A-Za-z0-9-]{1,63}$")
    s3_access_key: SecretStr | None = Field(default=None, repr=False)
    s3_secret_key: SecretStr | None = Field(default=None, repr=False)
    secrets_dir: Path = Path("data/secrets")
    password_kdf: PasswordKdfSettings = Field(default_factory=PasswordKdfSettings)
    log_format: Literal["json", "text"] = "json"
    metrics_bind: str = "127.0.0.1:9090"
    host: str = "127.0.0.1"
    port: int = 8000
    web_dir: Path | None = None
    public_url: str | None = None
    office_url: str | None = None
    proxy_origin: str | None = None
    """Where local web services on devices open (M6-07); a hostname of its own."""
    office_preview_enabled: bool = False
    device_endpoint: str | None = None
    device_auth: Literal["mtls", "challenge"] = "mtls"
    device_host: str = "127.0.0.1"
    device_port: int = Field(default=8443, ge=1, le=65535)
    device_tls_cert: Path | None = None
    device_tls_key: Path | None = None
    device_client_dir: Path | None = None
    """Holds ``client.json``, the signed client release offered to connected devices (m15 §4)."""
    device_heartbeat_s: int = Field(default=25, ge=1, le=3600)
    trusted_proxies: TrustedProxies = ()
    features: Annotated[frozenset[str], NoDecode] = frozenset()
    approval_seconds: int = Field(default=86400, ge=60, le=2592000)
    longmemeval_path: Path | None = None
    embedding_socket: Path | None = None
    embedding_model: Literal["Qwen/Qwen3-Embedding-0.6B", "BAAI/bge-m3"] = (
        "Qwen/Qwen3-Embedding-0.6B"
    )
    local_model_url: str | None = None
    local_model: ModelName | None = None
    database_pool_min_size: int = Field(default=1, ge=0, le=100)
    database_pool_max_size: int = Field(default=10, ge=1, le=200)
    database_command_timeout: float = Field(default=5, gt=0, le=3600)
    notification_webhook_hosts: str = Field(default="", max_length=4096)
    smtp_host: str | None = Field(default=None, min_length=1)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_from: str | None = Field(default=None, repr=False)
    smtp_security: SmtpSecurity = "starttls"
    smtp_username: SecretStr | None = None
    smtp_password: SecretStr | None = None
    smtp_timeout: float = Field(default=10, gt=0, le=60)

    @model_validator(mode="after")
    def check_s3(self) -> "Settings":
        if all(
            value is None
            for value in (self.s3_endpoint, self.s3_bucket, self.s3_access_key, self.s3_secret_key)
        ):
            return self
        if (
            not self.s3_endpoint
            or not self.s3_bucket
            or not self.s3_access_key
            or not self.s3_secret_key
        ):
            raise ValueError("Incomplete S3 configuration")
        endpoint = urlsplit(self.s3_endpoint)
        if (
            not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.path not in ("", "/")
            or endpoint.query
            or endpoint.fragment
            or (
                endpoint.scheme != "https"
                and not (
                    endpoint.scheme == "http"
                    and endpoint.hostname in ("127.0.0.1", "localhost", "::1")
                )
            )
        ):
            raise ValueError("S3 requires an HTTPS origin or loopback HTTP")
        return self

    @field_validator("features", mode="before")
    @classmethod
    def parse_features(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(feature for item in value.split(",") if (feature := item.strip()))
        return value

    @field_validator("public_url", "office_url", "proxy_origin")
    @classmethod
    def validate_public_url(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        assert value is not None
        if any(
            character.isspace() or ord(character) < 32 or character in "\\?#" for character in value
        ):
            raise ValueError("MANTLE_PUBLIC_URL must be a trusted HTTP origin")
        try:
            origin = urlsplit(value)
            port = origin.port
        except ValueError:
            raise ValueError("MANTLE_PUBLIC_URL must be a trusted HTTP origin") from None
        if (
            not origin.hostname
            or origin.username is not None
            or origin.path not in ("", "/")
            or port == 0
        ):
            raise ValueError("MANTLE_PUBLIC_URL must be a trusted HTTP origin")
        if origin.scheme != "https":
            if origin.scheme != "http" or origin.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("MANTLE_PUBLIC_URL requires HTTPS except on loopback")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_editor(self) -> "Settings":
        # Session cookies are scoped to a hostname, regardless of port.
        if self.office_url and (
            not self.public_url
            or (urlsplit(self.office_url).hostname or "").rstrip(".")
            == (urlsplit(self.public_url).hostname or "").rstrip(".")
        ):
            raise ValueError("Office requires a separate hostname")
        # Proxied pages are untrusted: they must never see the instance's cookies or origin.
        if self.proxy_origin and (
            not self.public_url
            or (urlsplit(self.proxy_origin).hostname or "").rstrip(".").lower()
            in {
                (urlsplit(url).hostname or "").rstrip(".").lower()
                for url in (self.public_url, self.office_url)
                if url
            }
        ):
            raise ValueError("MANTLE_PROXY_ORIGIN requires a separate hostname")
        return self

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

    @field_validator("device_endpoint")
    @classmethod
    def validate_device_endpoint(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        assert value is not None
        message = "MANTLE_DEVICE_ENDPOINT must be a wss:// URL for /device/v4"
        if any(
            character.isspace() or ord(character) < 32 or character in "\\?#" for character in value
        ):
            raise ValueError(message)
        try:
            endpoint = urlsplit(value)
            port = endpoint.port
        except ValueError:
            raise ValueError(message) from None
        if (
            endpoint.scheme != "wss"
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.path != "/device/v4"
            or port == 0
        ):
            raise ValueError(message)
        return value

    @model_validator(mode="after")
    def require_device_origin(self) -> "Settings":
        if self.device_endpoint is not None and self.public_url is None:
            raise ValueError("Device enrollment requires MANTLE_PUBLIC_URL")
        if (
            self.device_endpoint is not None
            and self.device_auth == "mtls"
            and (self.device_tls_cert is None or self.device_tls_key is None)
        ):
            raise ValueError("Device mTLS needs MANTLE_DEVICE_TLS_CERT and MANTLE_DEVICE_TLS_KEY")
        return self

    @model_validator(mode="after")
    def validate_pool_bounds(self) -> "Settings":
        if self.database_pool_min_size > self.database_pool_max_size:
            raise ValueError("The database pool minimum size exceeds its maximum size")
        return self

    @model_validator(mode="after")
    def validate_local_models(self) -> "Settings":
        if self.longmemeval_path is not None and not self.longmemeval_path.is_absolute():
            raise ValueError("MANTLE_LONGMEMEVAL_PATH must be an absolute path")
        if self.embedding_socket is not None and not self.embedding_socket.is_absolute():
            raise ValueError("MANTLE_EMBEDDING_SOCKET must be an absolute path")
        if (self.local_model_url is None) != (self.local_model is None):
            raise ValueError("Configure both MANTLE_LOCAL_MODEL_URL and MANTLE_LOCAL_MODEL")
        if self.local_model_url is not None:
            loopback_base_url(self.local_model_url)
        return self

    @model_validator(mode="after")
    def validate_smtp(self) -> "Settings":
        username = self.smtp_username
        password = self.smtp_password
        if self.smtp_host is None:
            if any(
                value is not None for value in (self.smtp_port, self.smtp_from, username, password)
            ):
                raise ValueError("SMTP options require MANTLE_SMTP_HOST")
            return self
        if not self.smtp_from:
            raise ValueError("SMTP requires MANTLE_SMTP_FROM")
        if (username is None) != (password is None) or any(
            value is not None and not value.get_secret_value() for value in (username, password)
        ):
            raise ValueError("Provide both nonempty SMTP authentication settings or neither")
        if self.smtp_security == "plain" and (
            username is not None or not _local_smtp_host(self.smtp_host)
        ):
            raise ValueError("Plain SMTP is limited to unauthenticated local development")
        return self


def _local_smtp_host(host: str) -> bool:
    if host.lower() in {"localhost", "mailpit"}:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False
