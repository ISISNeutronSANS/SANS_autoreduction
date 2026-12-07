"""Environment-based application settings."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    data_dir: Path = Path("./data")
    output_dir: Path = Path("./reduced")
    database_path: Path = Path("./state/sans-service.sqlite3")
    poll_interval_seconds: float = 10
    file_stability_seconds: float = 20
    reduction_command: str | None = None
    reduction_timeout_seconds: int = 7200
    hdf5_max_points: int = 20_000

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def command_argv(self) -> list[str] | None:
        if not self.reduction_command:
            return None
        try:
            value = json.loads(self.reduction_command)
        except json.JSONDecodeError as exc:
            raise ValueError("REDUCTION_COMMAND must be a JSON array of arguments") from exc
        if not isinstance(value, list) or not value or not all(isinstance(arg, str) for arg in value):
            raise ValueError("REDUCTION_COMMAND must be a non-empty JSON array of strings")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
