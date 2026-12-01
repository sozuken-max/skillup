"""The v2 service skeleton: routes under /v2, health checks, settings and JSON logs."""

from __future__ import annotations

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.core.logging import JsonFormatter, configure_logging
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(Settings(environment="ci", version="abc123")))


def test_healthz_reports_ok_and_version_without_caching(client: TestClient) -> None:
    response = client.get("/v2/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "abc123"}
    assert response.headers["cache-control"] == "no-store"


def test_readyz_reports_ready(client: TestClient) -> None:
    response = client.get("/v2/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_index_serves_the_v2_page(client: TestClient) -> None:
    response = client.get("/v2/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert 'id="chat-form"' in response.text


@pytest.mark.parametrize("path", ["/healthz", "/readyz", "/api/chat"])
def test_nothing_is_served_outside_v2(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_root_redirects_to_v2(client: TestClient) -> None:
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/v2/"


def test_v2_without_trailing_slash_reaches_the_page(client: TestClient) -> None:
    response = client.get("/v2")
    assert response.status_code == 200
    assert 'id="chat-form"' in response.text


def test_docs_only_outside_deployed_environments() -> None:
    local = TestClient(create_app(Settings(environment="local", version="dev")))
    staging = TestClient(create_app(Settings(environment="staging", version="dev")))
    assert local.get("/v2/api/openapi.json").status_code == 200
    assert staging.get("/v2/api/openapi.json").status_code == 404
    assert staging.get("/v2/api/docs").status_code == 404


def test_settings_defaults_and_values() -> None:
    assert load_settings({}) == Settings(environment="local", version="dev")
    assert load_settings({"ENVIRONMENT": "prod", "APP_VERSION": "1a2b"}) == Settings(
        environment="prod", version="1a2b"
    )


def test_settings_reject_unknown_environment() -> None:
    with pytest.raises(ValueError, match="ENVIRONMENT"):
        load_settings({"ENVIRONMENT": "production"})


def test_json_formatter_includes_severity_message_and_extra_fields() -> None:
    record = logging.makeLogRecord(
        {"name": "t", "levelname": "INFO", "msg": "run %s", "args": ("done",), "run_id": "r1"}
    )
    entry = json.loads(JsonFormatter().format(record))
    assert entry == {"severity": "INFO", "message": "run done", "logger": "t", "run_id": "r1"}


def test_json_formatter_includes_exceptions() -> None:
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.getLogger("t").makeRecord(
            "t", logging.ERROR, __file__, 1, "failed", (), exc_info=sys.exc_info()
        )
    entry = json.loads(JsonFormatter().format(record))
    assert entry["severity"] == "ERROR"
    assert "RuntimeError: boom" in entry["exception"]


def test_configure_logging_installs_one_json_handler() -> None:
    configure_logging()
    configure_logging()
    handlers = logging.getLogger().handlers
    assert len(handlers) == 1
    assert isinstance(handlers[0].formatter, JsonFormatter)
