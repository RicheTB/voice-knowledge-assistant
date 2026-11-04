"""Explicit, validated local configuration. Never log input values on failure."""

from pathlib import Path
from typing import Literal

from dotenv.parser import parse_stream
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VKA_", extra="forbid", hide_input_in_errors=True)

    app_env: Literal["local", "test"] = "local"
    api_host: Literal["127.0.0.1", "localhost", "::1"] = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=60, allow_inf_nan=False)
    database_url: SecretStr | None = None


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Load on explicit request. Process environment overrides the optional .env file."""
    if env_file is not None and Path(env_file).exists():
        # python-dotenv otherwise warns and silently skips malformed bindings.
        # Use the parser from our pinned dependency; never include raw bindings in errors.
        with Path(env_file).open(encoding="utf-8") as stream:
            if any(binding.error for binding in parse_stream(stream)):
                raise ValueError("Invalid dotenv syntax")
    return Settings(_env_file=env_file, _env_file_encoding="utf-8")
