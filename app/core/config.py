"""Settings read once from environment variables. Secrets come from Secret Manager via env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Environment = Literal["local", "ci", "staging", "prod"]
_ENVIRONMENTS: tuple[Environment, ...] = ("local", "ci", "staging", "prod")


@dataclass(frozen=True)
class Settings:
    environment: Environment
    # Short commit SHA or image tag of the running build, shown by /v2/healthz.
    version: str


def load_settings(env: dict[str, str] | None = None) -> Settings:
    source = os.environ if env is None else env
    environment = source.get("ENVIRONMENT", "local")
    if environment not in _ENVIRONMENTS:
        raise ValueError(f"ENVIRONMENT must be one of {_ENVIRONMENTS}, got {environment!r}")
    return Settings(environment=environment, version=source.get("APP_VERSION", "dev"))
