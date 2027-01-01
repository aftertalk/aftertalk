import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsError(Exception):
    """A setting is spelled in a form the engine does not read."""


class CliSettings(BaseSettings):
    """The settings the `aftertalk` command needs. It has no required fields, so no server secret is needed."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    # Refuse LLM and speech endpoints that resolve to private, loopback or link-local addresses.
    # Turn on for a shared or hosted engine; leave off when your own models run on localhost.
    block_private_addresses: bool = False
    # An HTTP proxy for provider calls (PROVIDER_PROXY). Proxy variables in the environment are ignored.
    # Refused together with block_private_addresses: a proxy would get around the address guard.
    provider_proxy: str | None = None

    @field_validator("provider_proxy")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        # docker-compose.yml passes PROVIDER_PROXY empty when .env does not set it.
        return value or None


class Settings(CliSettings):
    """Infrastructure settings, read from the environment. Providers come in each job request."""

    data_dir: str = "/data"
    engine_callback_secret: str = Field(min_length=16)
    web_url: str = "http://web:3000"
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    # Answer every job with a fixed result, without reading audio or calling a provider (ENGINE_STUB_PIPELINE).
    # For development until the pipeline is wired to jobs; without it `POST /jobs` answers 503.
    engine_stub_pipeline: bool = False


def _check_prefixed(cls: type[CliSettings]) -> None:
    """Engine settings have no prefix. A prefixed spelling would be ignored silently, so refuse it."""
    for field in cls.model_fields:
        name = field.upper()
        if f"AFTERTALK_{name}" in os.environ:
            raise SettingsError(f"AFTERTALK_{name} is not read; set {name} instead")


@lru_cache
def get_settings() -> Settings:
    _check_prefixed(Settings)
    return Settings()  # type: ignore[call-arg]


def get_cli_settings() -> CliSettings:
    """Read on every call (not cached): the command runs once, and tests change the environment."""
    _check_prefixed(CliSettings)
    return CliSettings()
