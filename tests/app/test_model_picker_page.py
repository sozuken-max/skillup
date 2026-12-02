"""REQ-006 AC-5: the model picker on the page, in a real browser against a live server."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Browser

from tests.app.conftest import FakeLlm, answer
from tests.app.test_chat_page import LiveServer, browser, send

__all__ = ["browser"]  # the fixture, shared with the other page tests


@pytest.mark.req("REQ-006.AC-5")
def test_picker_lists_options_sends_the_choice_and_remembers_it(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer("Deep answer."), answer("Again.")])) as server:
        context = browser.new_context()
        page = context.new_page()
        bodies: list[Any] = []
        page.on(
            "request",
            lambda r: bodies.append(r.post_data_json) if r.url.endswith("/v2/api/chat") else None,
        )
        page.goto(f"{server.url}/v2/")
        picker = page.locator("#model-select")
        page.wait_for_function("document.querySelectorAll('#model-select option').length === 3")
        options = picker.locator("option")
        assert options.all_inner_texts() == ["Fast", "Reasoning", "Deep reasoning"]
        assert "GPT-6.2 Sol" in (options.nth(2).get_attribute("title") or "")
        assert picker.input_value() == "fast"  # the default

        picker.select_option("deep")
        send(page, "Which title pays best?")
        page.wait_for_selector(".msg.assistant .answer:has-text('Deep answer.')")
        assert bodies[0]["model"] == "deep"
        assert page.locator(".msg.assistant .model-tag").inner_text() == "Deep reasoning"

        page.reload()  # same browser: the choice is kept
        page.wait_for_function("document.querySelectorAll('#model-select option').length === 3")
        assert page.locator("#model-select").input_value() == "deep"
        context.close()
