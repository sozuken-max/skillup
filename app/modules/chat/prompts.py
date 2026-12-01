"""Prompts are Markdown files in app/prompts/chat/, read at startup (ADR-0006, REQ-001 AC-9)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts" / "chat"


@dataclass(frozen=True)
class Prompts:
    system: str  # Mya's instructions
    limit_reached: str  # the answer when a run hits a limit
    tool_result: str  # wraps every tool result: {tool} and {content} are filled in

    def wrap_tool_result(self, tool: str, content: str) -> str:
        # Plain replacement, not str.format: tool output may contain braces.
        return self.tool_result.replace("{tool}", tool).replace("{content}", content)


def load_prompts(directory: Path = PROMPTS_DIR) -> Prompts:
    def read(name: str) -> str:
        return (directory / name).read_text(encoding="utf-8").strip()

    return Prompts(
        system=read("system.md"),
        limit_reached=read("limit_reached.md"),
        tool_result=read("tool_result.md"),
    )
