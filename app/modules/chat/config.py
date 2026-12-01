"""Agent settings from app/config/agent.yaml, checked against hard ceilings (REQ-001 AC-8).

The ceilings below are code on purpose: raising one needs a reviewed PR, while the values under
them can be tuned in the YAML file.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "agent.yaml"

# Allowed models: dated snapshots only, never aliases that can change underneath us (ADR-0006).
# USD per 1M tokens (input, output), list prices as last checked; used to estimate run cost.
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini-2024-07-18": (0.15, 0.60),
    "gpt-4.1-nano-2025-04-14": (0.10, 0.40),
    "gpt-4.1-mini-2025-04-14": (0.40, 1.60),
}


class ConfigError(ValueError):
    """The agent configuration is invalid; the app refuses to start."""


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_seconds: float = Field(gt=0, le=55)
    llm_calls: int = Field(ge=1, le=12)
    tool_calls: int = Field(ge=0, le=20)
    total_tokens: int = Field(ge=1, le=100_000)
    cost_usd: float = Field(gt=0, le=0.10)
    max_output_tokens: int = Field(ge=1, le=2_000)
    tool_timeout_seconds: float = Field(gt=0, le=30)


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str
    limits: Limits
    runs_per_hour_per_ip: int = Field(ge=1, le=1_000)
    servers: tuple[str, ...] = ()

    @field_validator("model")
    @classmethod
    def _allowlisted(cls, value: str) -> str:
        if value not in MODEL_PRICES:
            raise ValueError(f"must be one of {sorted(MODEL_PRICES)}")
        return value

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        input_price, output_price = MODEL_PRICES[self.model]
        return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def load_agent_config(path: Path | None = None) -> AgentConfig:
    source = path or CONFIG_PATH
    try:
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
        return AgentConfig.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
            for issue in error.errors()
        )
        raise ConfigError(f"{source}: {problems}") from None
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(f"{source}: {error}") from None
