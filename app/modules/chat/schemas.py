"""Request body of POST /v2/api/chat (REQ-001 AC-3). Unknown fields are rejected."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

HISTORY_TURNS = 12
HISTORY_CHARS = 800


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2_000)
    history: list[Turn] = Field(default_factory=list[Turn], max_length=200)
    # A model option id from app/config/agent.yaml (REQ-006); None means the default option.
    model: str | None = Field(default=None, max_length=40)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be empty")
        return value

    def recent_history(self) -> list[dict[str, str]]:
        """The last 12 turns, each cut to 800 characters."""
        return [
            {"role": turn.role, "content": turn.content[:HISTORY_CHARS]}
            for turn in self.history[-HISTORY_TURNS:]
        ]
