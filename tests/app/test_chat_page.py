"""REQ-001 AC-13 and AC-14: the chat page in a real browser against a live local server.

Needs Chromium for Playwright (`uv run playwright install chromium`, done in CI). Set
PLAYWRIGHT_CHROMIUM_EXECUTABLE to use an already installed browser instead.
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn
from playwright.sync_api import Browser, Page, Route, sync_playwright

from app.core.config import Settings
from app.main import create_app
from tests.app.conftest import FakeLlm, answer, call_tools, echo_server

SETTINGS = Settings(environment="ci", version="t")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LiveServer:
    def __init__(self, llm: FakeLlm) -> None:
        app = create_app(SETTINGS, llm=llm, servers={"test": lambda: echo_server([])})
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> LiveServer:
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("test server did not start")
            time.sleep(0.05)
        return self

    def __exit__(self, *_: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=executable)
        yield launched
        launched.close()


def send(page: Page, text: str) -> None:
    page.fill("#message", text)
    page.click("#send")


@pytest.mark.req("REQ-001.AC-13")
def test_page_shows_tool_steps_then_the_answer(browser: Browser) -> None:
    llm = FakeLlm([call_tools(("test__echo", '{"text": "hi"}')), answer("Here is your answer.")])
    with LiveServer(llm) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        send(page, "What do data analysts earn?")
        page.wait_for_selector(".msg.assistant .answer:has-text('Here is your answer.')")
        assert page.locator(".msg.user").inner_text() == "What do data analysts earn?"
        steps = page.locator(".msg.assistant .step")
        assert steps.count() == 1
        assert "test__echo" in steps.first.inner_text()
        # The next request carries the conversation so far.
        assert page.evaluate("window.chatHistory.length") == 2


@pytest.mark.req("REQ-001.AC-13")
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (422, "couldn't be sent"),
        (429, "Too many messages"),
        (500, "Something went wrong"),
        (None, "Connection lost"),
    ],
)
def test_page_explains_errors_and_retry_resends(
    browser: Browser, status: int | None, expected: str
) -> None:
    with LiveServer(FakeLlm([])) as server:
        page = browser.new_page()
        sent: list[Any] = []

        def fail(route: Route) -> None:
            sent.append(route.request.post_data_json)
            if status is None:
                route.abort("connectionreset")
            else:
                route.fulfill(status=status, body="{}", content_type="application/json")

        page.route("**/v2/api/chat", fail)
        page.goto(f"{server.url}/v2/")
        send(page, "hello there")
        error = page.wait_for_selector(".msg.error")
        assert error is not None
        assert expected in error.inner_text()
        page.click(".msg.error .retry")
        page.wait_for_function("document.querySelectorAll('.msg.error').length >= 1")
        page.wait_for_timeout(300)
        assert len(sent) == 2
        assert sent[0]["message"] == sent[1]["message"] == "hello there"


@pytest.mark.req("REQ-001.AC-13")
def test_page_fits_a_360px_screen_without_horizontal_scroll(browser: Browser) -> None:
    long_word = "x" * 300
    llm = FakeLlm(
        [call_tools(("test__echo", '{"text": "' + long_word + '"}')), answer(long_word * 2)]
    )
    with LiveServer(llm) as server:
        page = browser.new_page(viewport={"width": 360, "height": 740})
        page.goto(f"{server.url}/v2/")
        send(page, long_word)
        page.wait_for_selector(".msg.assistant .answer")
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        assert scroll_width <= 360
        assert page.locator("#message").is_visible()


@pytest.mark.req("REQ-001.AC-14")
def test_page_only_talks_to_v2(browser: Browser) -> None:
    llm = FakeLlm([call_tools(("test__echo", '{"text": "hi"}')), answer("Done.")])
    with LiveServer(llm) as server:
        page = browser.new_page()
        urls: list[str] = []
        page.on("request", lambda request: urls.append(request.url))
        page.goto(f"{server.url}/v2/")
        send(page, "hello")
        page.wait_for_selector(".msg.assistant .answer:has-text('Done.')")
        assert urls, "no requests recorded"
        for url in urls:
            assert url.startswith(f"{server.url}/v2/"), url
            assert "bq-model" not in url
            assert "/query" not in url
