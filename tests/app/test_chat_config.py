"""REQ-001 AC-8: limits and model come from app/config/agent.yaml, checked against ceilings."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.core.config import Settings
from app.main import create_app
from app.modules.chat import config as chat_config
from app.modules.chat.config import ConfigError, load_agent_config

pytestmark = pytest.mark.req("REQ-001.AC-8")

SETTINGS = Settings(environment="ci", version="t")


def write_config(tmp_path: Path, **changes: object) -> Path:
    data = yaml.safe_load(chat_config.CONFIG_PATH.read_text())
    for key, value in changes.items():
        if key in data["limits"]:
            data["limits"][key] = value
        else:
            data[key] = value
    path = tmp_path / "agent.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def test_default_config_has_the_required_limits() -> None:
    config = load_agent_config()
    limits = config.limits
    assert (limits.run_seconds, limits.llm_calls, limits.tool_calls) == (45, 6, 8)
    assert (limits.total_tokens, limits.cost_usd) == (30_000, 0.06)
    assert config.runs_per_hour_per_ip == 20
    assert all(option.model in chat_config.MODELS for option in config.models)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("run_seconds", 56),
        ("llm_calls", 13),
        ("tool_calls", 21),
        ("total_tokens", 100_001),
        ("cost_usd", 0.11),
        ("tool_timeout_seconds", 31),
        ("llm_calls", 0),
    ],
)
def test_limits_above_their_ceiling_fail(tmp_path: Path, key: str, value: object) -> None:
    with pytest.raises(ConfigError, match=key):
        load_agent_config(write_config(tmp_path, **{key: value}))


@pytest.mark.parametrize(
    "model", ["gpt-4o-mini-2024-07-18", "gpt-5.6", "gpt-6.2-astra", "made-up-model"]
)
def test_model_must_be_an_allowlisted_snapshot(tmp_path: Path, model: str) -> None:
    data = yaml.safe_load(chat_config.CONFIG_PATH.read_text())
    data["models"][0]["model"] = model
    path = tmp_path / "agent.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigError, match="model must be one of"):
        load_agent_config(path)


def test_unknown_keys_and_unreadable_files_fail(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="surprise"):
        load_agent_config(write_config(tmp_path, surprise=1))
    bad = tmp_path / "bad.yaml"
    bad.write_text("- not\n- a mapping\n")
    with pytest.raises(ConfigError):
        load_agent_config(bad)


def test_startup_fails_on_a_bad_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_config, "CONFIG_PATH", write_config(tmp_path, llm_calls=99))
    with pytest.raises(ConfigError):
        create_app(SETTINGS)


def test_startup_fails_on_an_unknown_mcp_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_config, "CONFIG_PATH", write_config(tmp_path, servers=["nope"]))
    with pytest.raises(ConfigError, match="nope"):
        create_app(SETTINGS)
