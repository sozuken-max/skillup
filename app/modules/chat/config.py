"""Agent settings from app/config/agent.yaml, checked against hard ceilings (REQ-001 AC-8,
REQ-006 AC-3, ADR-0013).

The ceilings and the model allowlist below are code on purpose: changing them needs a reviewed
PR, while the values under them can be tuned in the YAML file.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "agent.yaml"

Effort = Literal["none", "low", "medium", "high"]
MAX_OUTPUT_PRICE = 10.0  # USD per 1M output tokens; dearer models can't be configured (ADR-0013)


@dataclass(frozen=True)
class ModelInfo:
    # USD per 1M tokens, list prices as last checked (OpenAI pricing page, 2026-12-01).
    input: float
    cached_input: float
    output: float
    efforts: tuple[Effort, ...]  # reasoning efforts this model accepts here (Chat Completions)


# Pinned snapshot IDs as OpenAI lists them (ADR-0013). Never a family alias like "gpt-5.6".
MODELS: dict[str, ModelInfo] = {
    # Chat Completions only calls tools with reasoning off for GPT-6 Luna.
    "gpt-6-luna": ModelInfo(0.10, 0.01, 0.50, ("none",)),
    "gpt-5.6-luna": ModelInfo(0.20, 0.02, 1.20, ("none", "low", "medium", "high")),
    # GPT-6.2 Sol rejects "none".
    "gpt-6.2-sol": ModelInfo(2.00, 0.10, 10.00, ("low", "medium", "high")),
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
    tool_timeout_seconds: float = Field(gt=0, le=30)


class ModelOption(BaseModel):
    """One choice in the page's model picker (REQ-006)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9-]{1,30}$")
    label: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=120)
    model: str
    reasoning_effort: Effort | None = None
    max_output_tokens: int = Field(ge=1, le=8_000)  # includes reasoning tokens
    default: bool = False

    @model_validator(mode="after")
    def _allowlisted(self) -> Self:
        info = MODELS.get(self.model)
        if info is None:
            raise ValueError(f"model must be one of {sorted(MODELS)}")
        if self.reasoning_effort is not None and self.reasoning_effort not in info.efforts:
            raise ValueError(f"{self.model} supports reasoning_effort {list(info.efforts)}")
        return self


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    models: tuple[ModelOption, ...] = Field(min_length=1)
    limits: Limits
    runs_per_hour_per_ip: int = Field(ge=1, le=1_000)
    servers: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _one_default(self) -> Self:
        ids = [option.id for option in self.models]
        if len(set(ids)) != len(ids):
            raise ValueError("model option ids must be unique")
        if sum(option.default for option in self.models) != 1:
            raise ValueError("exactly one model option must be the default")
        return self

    @property
    def default_option(self) -> ModelOption:
        return next(option for option in self.models if option.default)

    def option(self, option_id: str | None) -> ModelOption | None:
        """The named option, the default for None, or None if there is no such option."""
        if option_id is None:
            return self.default_option
        return next((o for o in self.models if o.id == option_id), None)

    @staticmethod
    def cost_usd(
        model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0
    ) -> float:
        info = MODELS[model]
        cached = min(cached_tokens, input_tokens)
        return (
            (input_tokens - cached) * info.input
            + cached * info.cached_input
            + output_tokens * info.output
        ) / 1_000_000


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
