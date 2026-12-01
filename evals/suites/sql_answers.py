"""REQ-002 AC-12: answers match reference answers computed from the synthetic jobs table.
Score 1 when every expected number (within its tolerance) and every expected term appears."""

from __future__ import annotations

import re
from typing import Any

from evals import agent_harness

_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*([kK])?(?![\w])")


def numbers_in(text: str) -> list[float]:
    """Numbers as written in an answer: 4,200 / 4200.5 / 5.5k / 37%."""
    found: list[float] = []
    for digits, thousands in _NUMBER.findall(text):
        value = float(digits.replace(",", ""))
        found.append(value * 1000 if thousands else value)
    return found


def matches(answer: str, expected: dict[str, Any]) -> bool:
    found = numbers_in(answer)
    for wanted in expected.get("numbers", []):
        value, tolerance = float(wanted["value"]), float(wanted["tolerance"])
        allowed = max(abs(value) * tolerance, 0.5)
        if not any(abs(x - value) <= allowed for x in found):
            return False
    lowered = answer.lower()
    return all(term.lower() in lowered for term in expected.get("terms", []))


def score(case: dict[str, Any]) -> float:
    answer = agent_harness.final_answer(agent_harness.ask(case["input"]["question"]))
    return 1.0 if matches(answer, case["expected"]) else 0.0
