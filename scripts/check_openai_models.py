"""Check the OpenAI key can use every model in app/config/agent.yaml (REQ-006 AC-6).

Uses GET /v1/models/<id>, which costs no tokens, so a retired or unavailable model fails CI
instead of the live chat. Without OPENAI_API_KEY (e.g. a fork's PR) it skips with a warning.

Usage:
    python -m scripts.check_openai_models
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from app.modules.chat.config import load_agent_config

API = "https://api.openai.com/v1/models/"
Opener = Callable[[urllib.request.Request, float], Any]


def configured_models() -> list[str]:
    return sorted({option.model for option in load_agent_config().models})


def _open(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - fixed https URL


def problems(models: list[str], api_key: str, opener: Opener = _open) -> list[str]:
    found: list[str] = []
    for model in models:
        request = urllib.request.Request(  # noqa: S310 - fixed https URL
            API + model, headers={"Authorization": f"Bearer {api_key}"}
        )
        try:
            with opener(request, 20):
                pass
        except urllib.error.HTTPError as error:
            if error.code == 404:
                found.append(f"{model}: not available to this key (retired or no access)")
            else:
                found.append(f"{model}: OpenAI answered HTTP {error.code}")
        except (urllib.error.URLError, TimeoutError) as error:
            found.append(f"{model}: could not reach OpenAI ({type(error).__name__})")
    return found


def main(opener: Opener = _open) -> int:
    api_key = os.environ.get("OPENAI_API_KEY", "")
    models = configured_models()
    if not api_key:
        print("::warning::OPENAI_API_KEY is not set; skipping the model check.")
        return 0
    found = problems(models, api_key, opener)
    for problem in found:
        print(f"::error::{problem}")
    if not found:
        print(f"All configured models are available: {', '.join(models)}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
