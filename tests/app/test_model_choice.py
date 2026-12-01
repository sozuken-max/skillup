"""REQ-006 AC-1 to AC-4: model options in the API, the config rules, the OpenAI request and the
cost and log details. No live model."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app import main as app_main
from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.main import create_app
from app.modules.chat import config as chat_config
from app.modules.chat.config import MAX_OUTPUT_PRICE, MODELS, ConfigError, load_agent_config
from app.modules.chat.llm import LlmReply, OpenAiLlm
from tests.app.conftest import FakeLlm, answer
from tests.app.test_chat_agent import run

SETTINGS = Settings(environment="ci", version="t")


def client_with(llm: FakeLlm) -> TestClient:
    return TestClient(create_app(SETTINGS, llm=llm, servers={}))


def events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line]


@pytest.mark.req("REQ-006.AC-1")
def test_models_endpoint_lists_the_options_in_file_order() -> None:
    response = client_with(FakeLlm([])).get("/v2/api/models")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    options = response.json()["models"]
    assert [o["id"] for o in options] == ["fast", "reasoning", "deep"]
    assert all(set(o) == {"id", "label", "description", "default"} for o in options)
    assert [o["default"] for o in options] == [True, False, False]
    assert options[2]["label"] == "Deep reasoning"


@pytest.mark.req("REQ-006.AC-2")
def test_chosen_option_sets_the_model_settings_for_the_run() -> None:
    llm = FakeLlm([answer("deep answer")])
    response = client_with(llm).post("/v2/api/chat", json={"message": "hi", "model": "deep"})
    stream = events(response.text)
    assert stream[0]["model"] == "deep"
    assert llm.max_output_tokens == [6000]
    assert stream[-1]["answer"] == "deep answer"


@pytest.mark.req("REQ-006.AC-2")
def test_without_a_choice_the_default_option_runs() -> None:
    llm = FakeLlm([answer("fast answer")])
    stream = events(client_with(llm).post("/v2/api/chat", json={"message": "hi"}).text)
    assert stream[0]["model"] == "fast"
    assert llm.max_output_tokens == [800]


@pytest.mark.req("REQ-006.AC-2")
@pytest.mark.parametrize("model", ["gpt-6.2-astra", "gpt-6.2-sol", "Deep", "x" * 41])
def test_unknown_options_get_422_without_an_llm_call(model: str) -> None:
    llm = FakeLlm([answer("never")])
    response = client_with(llm).post("/v2/api/chat", json={"message": "hi", "model": model})
    assert response.status_code == 422
    assert llm.calls == []


@pytest.mark.req("REQ-006.AC-2")
def test_each_option_gets_its_own_openai_client(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[str, str | None]] = []

    class Recording:
        def __init__(self, client: Any, model: str, reasoning_effort: str | None = None) -> None:
            built.append((model, reasoning_effort))

    monkeypatch.setattr(app_main, "OpenAiLlm", Recording)
    create_app(Settings(environment="ci", version="t", openai_api_key="sk-test"), servers={})
    assert built == [("gpt-6-luna", "none"), ("gpt-5.6-luna", "medium"), ("gpt-6.2-sol", "low")]


def write_models(tmp_path: Path, index: int | None, field: str, value: Any) -> Path:
    """agent.yaml with one model option field changed, or with no options if index is None."""
    data = yaml.safe_load(chat_config.CONFIG_PATH.read_text())
    if index is None:
        data["models"] = []
    else:
        data["models"][index][field] = value
    path = tmp_path / "agent.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.mark.req("REQ-006.AC-3")
@pytest.mark.parametrize(
    ("index", "field", "value", "message"),
    [
        (0, "model", "gpt-6.2-astra", "model must be one of"),
        (2, "reasoning_effort", "none", "supports reasoning_effort"),
        (0, "reasoning_effort", "medium", "supports reasoning_effort"),
        (1, "reasoning_effort", "max", "reasoning_effort"),
        (1, "max_output_tokens", 8001, "max_output_tokens"),
        (1, "id", "fast", "unique"),
        (1, "default", True, "exactly one"),
        (0, "default", False, "exactly one"),
        (None, "", None, "models"),
        (0, "price", 1, "price"),
    ],
)
def test_startup_fails_on_bad_model_options(
    tmp_path: Path, index: int | None, field: str, value: Any, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_agent_config(write_models(tmp_path, index, field, value))


@pytest.mark.req("REQ-006.AC-3")
def test_allowlist_excludes_models_over_ten_dollars_per_million_output_tokens() -> None:
    assert MAX_OUTPUT_PRICE == 10.0
    assert all(info.output <= MAX_OUTPUT_PRICE for info in MODELS.values())
    assert "gpt-6.2-astra" not in MODELS
    assert "gpt-5.6-sol" not in MODELS


@pytest.mark.req("REQ-006.AC-3")
def test_unknown_option_lookup() -> None:
    config = load_agent_config()
    assert config.option(None) == config.default_option
    assert config.option("nope") is None


class Recorded:
    """Stands in for AsyncOpenAI().chat.completions with one recorded usage chunk."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    async def create(self, **request: Any) -> Any:
        self.requests.append(request)
        usage = SimpleNamespace(
            prompt_tokens=1000,
            completion_tokens=300,
            prompt_tokens_details=SimpleNamespace(cached_tokens=800),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=250),
        )

        async def replay() -> Any:
            yield SimpleNamespace(choices=[], usage=usage)

        return replay()


@pytest.mark.anyio
@pytest.mark.req("REQ-006.AC-4")
async def test_openai_request_carries_reasoning_effort_and_reads_token_details() -> None:
    completions = Recorded()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    items = [i async for i in OpenAiLlm(client, "gpt-6.2-sol", "low").stream([], [], 6000)]
    assert completions.requests[0]["reasoning_effort"] == "low"
    assert completions.requests[0]["max_completion_tokens"] == 6000
    assert items[-1] == LlmReply("", (), 1000, 300, cached_input_tokens=800, reasoning_tokens=250)
    plain = Recorded()
    client = SimpleNamespace(chat=SimpleNamespace(completions=plain))
    _ = [i async for i in OpenAiLlm(client, "gpt-6-luna").stream([], [], 800)]
    assert "reasoning_effort" not in plain.requests[0]


@pytest.mark.req("REQ-006.AC-4")
def test_cached_input_tokens_cost_the_cached_price() -> None:
    cost = chat_config.AgentConfig.cost_usd("gpt-6.2-sol", 1000, 300, cached_tokens=800)
    assert cost == pytest.approx((200 * 2.00 + 800 * 0.10 + 300 * 10.00) / 1_000_000)
    assert chat_config.AgentConfig.cost_usd("gpt-6-luna", 10, 0, cached_tokens=50) == (
        pytest.approx(10 * 0.01 / 1_000_000)
    )


@pytest.mark.anyio
@pytest.mark.req("REQ-006.AC-4")
async def test_log_line_names_the_option_and_token_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = load_agent_config()
    deep = config.option("deep")
    assert deep is not None
    reply = LlmReply("private answer", (), 1000, 300, cached_input_tokens=800, reasoning_tokens=250)
    llm = FakeLlm([reply])
    with caplog.at_level(logging.INFO):
        events = await run(llm, message="private question", option=deep)
    line = vars(next(r for r in caplog.records if r.getMessage() == "llm_call"))
    assert (line["option"], line["reasoning_effort"]) == ("deep", "low")
    assert (line["cached_input_tokens"], line["reasoning_tokens"]) == (800, 250)
    assert line["cost_usd"] == pytest.approx((200 * 2.00 + 800 * 0.10 + 300 * 10.00) / 1e6)
    assert events[0]["model"] == "deep"
    formatted = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    assert "private" not in formatted
