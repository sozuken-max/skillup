"""REQ-006 AC-6: the zero-token check that configured models are still available."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from typing import Any

import pytest

from scripts import check_openai_models as check

pytestmark = pytest.mark.req("REQ-006.AC-6")


class Response(io.BytesIO):
    def __enter__(self) -> Response:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def opener_with(statuses: dict[str, int | Exception]) -> tuple[Any, list[urllib.request.Request]]:
    seen: list[urllib.request.Request] = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        seen.append(request)
        outcome = statuses[request.full_url.rsplit("/", 1)[1]]
        if isinstance(outcome, Exception):
            raise outcome
        if outcome != 200:
            raise urllib.error.HTTPError(request.full_url, outcome, "x", {}, None)  # type: ignore[arg-type]
        return Response(b"{}")

    return opener, seen


def test_configured_models_are_the_options_models() -> None:
    assert check.configured_models() == ["gpt-5.6-luna", "gpt-6-luna", "gpt-6.2-sol"]


def test_all_available_passes_and_uses_the_models_endpoint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    opener, seen = opener_with(dict.fromkeys(check.configured_models(), 200))
    assert check.main(opener) == 0
    assert [r.full_url for r in seen] == [check.API + m for m in check.configured_models()]
    assert seen[0].get_header("Authorization") == "Bearer sk-test"
    assert seen[0].get_method() == "GET"  # listing a model costs no tokens
    assert "available" in capsys.readouterr().out


def test_retired_or_unreachable_models_fail(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    opener, _ = opener_with(
        {
            "gpt-6-luna": 200,
            "gpt-5.6-luna": 404,
            "gpt-6.2-sol": urllib.error.URLError("down"),
        }
    )
    assert check.main(opener) == 1
    out = capsys.readouterr().out
    assert "gpt-5.6-luna: not available" in out
    assert "gpt-6.2-sol: could not reach OpenAI" in out


def test_other_http_errors_are_reported() -> None:
    opener, _ = opener_with({"m": 401})
    assert check.problems(["m"], "bad-key", opener) == ["m: OpenAI answered HTTP 401"]


def test_without_a_key_it_skips(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert check.main() == 0
    assert "skipping" in capsys.readouterr().out
