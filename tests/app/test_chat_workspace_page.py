"""REQ-005 AC-3 to AC-8: the workspace-style page in a real browser against a live server."""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Browser, Page

from tests.app.conftest import FakeLlm, answer, call_tools
from tests.app.test_chat_page import LiveServer, browser, send

__all__ = ["browser"]  # the fixture, shared with the REQ-001 page tests

HIDDEN_FEATURES = ["cv", "resume", "jobs", "history", "sources", "knowledge", "account"]


def chat_requests(page: Page) -> list[Any]:
    bodies: list[Any] = []
    page.on(
        "request",
        lambda r: bodies.append(r.post_data_json) if r.url.endswith("/v2/api/chat") else None,
    )
    return bodies


@pytest.mark.req("REQ-005.AC-4")
def test_answer_grows_on_screen_while_it_streams(browser: Browser) -> None:
    text = "Alpha bravo charlie delta echo foxtrot golf hotel."
    with LiveServer(FakeLlm([answer(text)], piece_delay=0.25)) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        send(page, "spell it")
        answer_box = page.locator(".msg.assistant .answer")
        page.wait_for_function(
            "() => document.querySelector('.msg.assistant .answer')?.textContent.includes('bravo')"
        )
        partial = answer_box.inner_text()
        assert "Alpha bravo" in partial
        assert "hotel." not in partial
        page.wait_for_selector(".msg.assistant .answer:has-text('hotel.')")
        assert answer_box.inner_text() == text


@pytest.mark.req("REQ-005.AC-3")
def test_text_before_a_tool_call_becomes_a_step(browser: Browser) -> None:
    llm = FakeLlm(
        [call_tools(("test__echo", '{"text": "x"}'), text="Let me check."), answer("Done.")]
    )
    with LiveServer(llm) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        send(page, "check")
        page.wait_for_selector(".msg.assistant .answer:has-text('Done.')")
        assert page.locator(".msg.assistant .answer").inner_text() == "Done."
        steps = page.locator(".msg.assistant .step").all_inner_texts()
        assert any("Let me check." in step for step in steps)


@pytest.mark.req("REQ-005.AC-5")
def test_start_screen_then_conversation(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer("Hello!")])) as server:
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(f"{server.url}/v2/")
        assert page.locator("#sidebar").is_visible()
        assert page.locator("#new-chat").is_visible()
        assert page.locator("#nav-home").is_visible()
        assert page.locator("#topbar").is_visible()
        assert page.locator("#start h1").is_visible()
        assert page.locator("#start .prompt").count() == 3
        assert page.locator("#message").is_visible()
        send(page, "hi")
        page.wait_for_selector(".msg.assistant .answer:has-text('Hello!')")
        assert not page.locator("#start").is_visible()
        assert page.locator("#thread .msg.user").is_visible()
        composer = page.locator("#chat-form").bounding_box()
        assert composer is not None
        assert composer["y"] + composer["height"] > 900 - 140  # docked at the bottom


@pytest.mark.req("REQ-005.AC-6")
def test_suggested_prompt_sends_its_text(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer("Here you go.")])) as server:
        page = browser.new_page()
        sent = chat_requests(page)
        page.goto(f"{server.url}/v2/")
        prompt = page.locator("#start .prompt").first
        prompt_text = prompt.get_attribute("data-prompt")
        prompt.click()
        page.wait_for_selector(".msg.assistant .answer:has-text('Here you go.')")
        assert prompt_text
        assert sent[0]["message"] == prompt_text
        assert page.locator(".msg.user").inner_text() == prompt_text


@pytest.mark.req("REQ-005.AC-7")
def test_new_conversation_clears_screen_and_history(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer("First."), answer("Second.")])) as server:
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        sent = chat_requests(page)
        page.goto(f"{server.url}/v2/")
        send(page, "one")
        page.wait_for_selector(".msg.assistant .answer:has-text('First.')")
        page.click("#new-chat")
        assert page.locator("#thread .msg").count() == 0
        assert page.locator("#start").is_visible()
        assert page.evaluate("window.chatHistory.length") == 0
        send(page, "two")
        page.wait_for_selector(".msg.assistant .answer:has-text('Second.')")
        assert sent[1]["history"] == []


@pytest.mark.req("REQ-005.AC-7")
def test_new_conversation_is_reachable_on_a_phone(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer("First.")])) as server:
        page = browser.new_page(viewport={"width": 360, "height": 740})
        page.goto(f"{server.url}/v2/")
        send(page, "one")
        page.wait_for_selector(".msg.assistant .answer:has-text('First.')")
        page.click("#new-chat-mobile")
        assert page.locator("#thread .msg").count() == 0
        assert page.evaluate("document.documentElement.scrollWidth") <= 360


@pytest.mark.req("REQ-005.AC-8")
def test_unbuilt_features_are_in_the_page_but_hidden_and_unreachable(browser: Browser) -> None:
    with LiveServer(FakeLlm([])) as server:
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(f"{server.url}/v2/")
        flags = page.evaluate("window.FEATURES")
        assert flags == dict.fromkeys(HIDDEN_FEATURES, False)
        for feature in HIDDEN_FEATURES:
            elements = page.locator(f"[data-feature='{feature}']")
            assert elements.count() >= 1, feature
            for i in range(elements.count()):
                assert not elements.nth(i).is_visible(), feature
        for _ in range(40):
            page.keyboard.press("Tab")
            inside = page.evaluate(
                "!!document.activeElement && !!document.activeElement.closest('[data-feature]')"
            )
            assert not inside
