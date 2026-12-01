"""Settings read once from environment variables. Secrets come from Secret Manager via env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

Environment = Literal["local", "ci", "staging", "prod"]
_ENVIRONMENTS: tuple[Environment, ...] = ("local", "ci", "staging", "prod")


@dataclass(frozen=True)
class Settings:
    environment: Environment
    # Short commit SHA or image tag of the running build, shown by /v2/healthz.
    version: str
    # From Secret Manager (openai-api-key). Empty means chat replies with a generic error.
    openai_api_key: str = field(default="", repr=False)


def load_settings(env: dict[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env
    environment = source.get("ENVIRONMENT", "local")
    if environment not in _ENVIRONMENTS:
        raise ValueError(f"ENVIRONMENT must be one of {_ENVIRONMENTS}, got {environment!r}")
    return Settings(
        environment=environment,
        version=source.get("APP_VERSION", "dev"),
        openai_api_key=source.get("OPENAI_API_KEY", ""),
    )
