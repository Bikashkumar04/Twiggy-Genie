from pathlib import Path
from typing import Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5433
    postgres_db: str | None = None
    postgres_user: str | None = None
    postgres_password: str | None = None
    postgres_connection_url: SecretStr | None = Field(default=None, validation_alias="DATABASE_URL")
    mcp_allowed_hosts: str = ""
    mcp_allowed_origins: str = ""
    render_external_hostname: str = ""
    order_simulator_in_api: bool = True

    @model_validator(mode="after")
    def validate_database_settings(self) -> Self:
        if self.postgres_connection_url is not None:
            self.database_url
        elif not all((self.postgres_db, self.postgres_user, self.postgres_password)):
            raise ValueError("Set DATABASE_URL or POSTGRES_DB, POSTGRES_USER, and POSTGRES_PASSWORD")
        return self

    @property
    def database_url(self) -> URL:
        if self.postgres_connection_url is not None:
            try:
                url = make_url(self.postgres_connection_url.get_secret_value())
            except (ArgumentError, ValueError):
                raise ValueError("DATABASE_URL must be a valid PostgreSQL URL") from None
            if url.drivername not in ("postgres", "postgresql", "postgresql+psycopg"):
                raise ValueError("DATABASE_URL must use PostgreSQL")
            return url.set(drivername="postgresql+psycopg")
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    auth_secret: SecretStr

    @field_validator("auth_secret")
    @classmethod
    def validate_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("AUTH_SECRET must be at least 32 bytes")
        return value


class GenieSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-20b"
    genie_mcp_url: str = "http://127.0.0.1:8000/mcp"
    genie_static_dir: Path | None = None
    geocoder_base_url: str | None = None


class DeliverySettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    delivery_speed_kph: float = Field(default=25, gt=0, le=150)
    delivery_pickup_minutes: int = Field(default=5, ge=0, le=120)
