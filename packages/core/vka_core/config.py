"""Explicit, validated local configuration. Never log input values on failure."""

import re
from pathlib import Path
from typing import Literal

from dotenv.parser import parse_stream
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VKA_", extra="forbid", hide_input_in_errors=True)

    app_env: Literal["local", "test"] = "local"
    api_host: Literal["127.0.0.1", "localhost", "::1"] = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=60, allow_inf_nan=False)
    database_url: SecretStr | None = None
    api_imports_enabled: bool = False
    api_search_enabled: bool = False
    api_workspace_enabled: bool = False
    web_dist: Path | None = None
    search_model_root: Path | None = None
    search_assets: Path | None = None
    search_retrieval_mode: Literal["dense", "hybrid"] = "dense"
    search_cache_enabled: bool = False
    search_cache_socket: Path | None = None
    search_cache_ttl_seconds: int = Field(default=300, ge=1, le=3600)
    search_cache_timeout_seconds: float = Field(default=0.2, ge=0.05, le=1, allow_inf_nan=False)
    search_cache_maxmemory_bytes: int = Field(default=64 * 1024**2, ge=1024**2, le=256 * 1024**2)
    api_token: SecretStr | None = None
    api_owner_id: str = Field(default="local", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

    @model_validator(mode="after")
    def validate_import_api(self):
        if self.api_workspace_enabled:
            if not (self.api_imports_enabled and self.api_search_enabled):
                raise ValueError("workspace requires import and search APIs")
            if (
                self.web_dist is None
                or not self.web_dist.is_absolute()
                or ".." in self.web_dist.parts
                or "\0" in str(self.web_dist)
            ):
                raise ValueError("explicit absolute workspace build path required")
        if self.api_imports_enabled or self.api_search_enabled:
            if self.api_token is None or not re.fullmatch(
                r"[A-Za-z0-9_-]{32,128}", self.api_token.get_secret_value()
            ):
                raise ValueError("explicit local API token required")
            if self.database_url is None:
                raise ValueError("explicit database configuration required")
            # Configuration parsing only; this constructor never connects to PG.
            from vka_core.queue import QueueError, QueueRepository

            try:
                QueueRepository(self.database_url.get_secret_value())
            except (ValueError, QueueError):
                raise ValueError("invalid database configuration") from None
        if self.api_search_enabled:
            for path in (self.search_model_root, self.search_assets):
                if path is None or not path.is_absolute():
                    raise ValueError("explicit absolute search model paths required")
        if self.search_cache_enabled:
            if not self.api_search_enabled:
                raise ValueError("search API must be enabled for its cache")
            if (
                self.search_cache_socket is None
                or not self.search_cache_socket.is_absolute()
                or ".." in self.search_cache_socket.parts
                or "\0" in str(self.search_cache_socket)
            ):
                raise ValueError("explicit absolute private Redis socket required")
        return self


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    """Load on explicit request. Process environment overrides the optional .env file."""
    if env_file is not None and Path(env_file).exists():
        # python-dotenv otherwise warns and silently skips malformed bindings.
        # Use the parser from our pinned dependency; never include raw bindings in errors.
        with Path(env_file).open(encoding="utf-8") as stream:
            if any(binding.error for binding in parse_stream(stream)):
                raise ValueError("Invalid dotenv syntax")
    return Settings(_env_file=env_file, _env_file_encoding="utf-8")
