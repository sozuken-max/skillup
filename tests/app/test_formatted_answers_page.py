"""REQ-007: answers show as sanitized Markdown, in a real browser against a live server."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import Browser

from app.main import create_app
from app.modules.chat.prompts import load_prompts
from tests.app.conftest import FakeLlm, answer, call_tools
from tests.app.test_chat_page import SETTINGS, LiveServer, browser, send

__all__ = ["browser"]  # the fixture, shared with the other page tests

TABLE = """Top titles by **median salary**:

| Title | Median (SGD) | Listings |
|---|---:|---:|
| Data Engineer | 7,500 | 120 |
| Data Analyst | 5,200 | 340 |

- based on 460 listings
- see [MyCareersFuture](https://www.mycareersfuture.gov.sg)"""

ATTACK = """Here you go.

<script>window.pwned = 1</script>
<img src="https://evil.example/x.png" onerror="window.pwned = 2">
<iframe src="https://evil.example/"></iframe>
<p onclick="window.pwned = 3">click me</p>

[bad link](javascript:window.pwned=4) and [good link](https://example.com)"""


@pytest.mark.req("REQ-007.AC-1")
def test_a_markdown_table_and_formatting_render(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer(TABLE)])) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        send(page, "Which data titles pay best?")
        page.wait_for_selector(".msg.assistant .answer table")
        reply = page.locator(".msg.assistant .answer")
        assert reply.locator("th").all_inner_texts() == ["Title", "Median (SGD)", "Listings"]
        assert reply.locator("tbody tr").count() == 2
        assert reply.locator("tbody tr").first.locator("td").all_inner_texts() == [
            "Data Engineer",
            "7,500",
            "120",
        ]
        assert reply.locator("strong").inner_text() == "median salary"
        assert reply.locator("li").count() == 2
        assert "|" not in reply.inner_text()
        assert "**" not in reply.inner_text()


@pytest.mark.req("REQ-007.AC-1")
def test_formatting_renders_while_the_answer_streams(browser: Browser) -> None:
    text = "| A | B |\n|---|---|\n| 1 | 2 |\n\nMore **soon**"
    with LiveServer(FakeLlm([answer(text)], piece_delay=0.05)) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        # Record every state of the answer: was there a table before the last words arrived?
        page.evaluate(
            """() => { window.seen = [];
              new MutationObserver(() => {
                const a = document.querySelector('.msg.assistant .answer');
                if (a) window.seen.push([a.querySelectorAll('td').length, a.textContent]);
              }).observe(document.body, {subtree: true, childList: true, characterData: true}); }"""
        )
        send(page, "Table please")
        page.wait_for_selector(".msg.assistant .answer strong:has-text('soon')")
        seen: list[tuple[int, str]] = page.evaluate("window.seen")
        assert any(cells == 2 and "soon" not in content for cells, content in seen)


@pytest.mark.req("REQ-007.AC-2")
def test_markup_in_the_answer_cannot_run_or_load_anything(browser: Browser) -> None:
    with LiveServer(FakeLlm([answer(ATTACK)])) as server:
        page = browser.new_page()
        urls: list[str] = []
        page.on("request", lambda request: urls.append(request.url))
        page.goto(f"{server.url}/v2/")
        send(page, "hello")
        page.wait_for_selector(".msg.assistant .answer a")
        reply = page.locator(".msg.assistant .answer")
        reply.get_by_text("click me").click()
        assert page.evaluate("window.pwned") is None
        assert reply.locator("script, img, iframe, [onclick], [onerror]").count() == 0
        assert reply.locator("a:not([href])").inner_text() == "bad link"  # link removed
        links = reply.locator("a[href]")
        assert links.count() == 1
        assert links.get_attribute("href") == "https://example.com"
        assert links.get_attribute("target") == "_blank"
        assert links.get_attribute("rel") == "noopener noreferrer nofollow"
        for url in urls:
            assert url.startswith(f"{server.url}/v2/"), url


@pytest.mark.req("REQ-007.AC-3")
def test_libraries_are_served_by_v2() -> None:
    client = TestClient(create_app(SETTINGS, llm=FakeLlm([]), servers={}))
    page = client.get("/v2/").text
    for name, marker in (
        ("marked.umd.js", "marked v18.2.0"),
        ("purify.min.js", "DOMPurify 3.4.18"),
    ):
        assert f'src="/v2/vendor/{name}"' in page
        response = client.get(f"/v2/vendor/{name}")
        assert response.status_code == 200
        assert "javascript" in response.headers["content-type"]
        assert marker in response.text


@pytest.mark.req("REQ-007.AC-4")
def test_prompt_asks_for_markdown_tables_and_no_html() -> None:
    system = load_prompts().system
    assert "Markdown" in system
    assert "table when you\n  compare or rank" in system
    assert "Don't write HTML" in system


@pytest.mark.req("REQ-007.AC-4")
def test_steps_stay_plain_text(browser: Browser) -> None:
    llm = FakeLlm(
        [call_tools(("test__echo", '{"text": "hi"}'), text="Let me **check**."), answer("Done.")]
    )
    with LiveServer(llm) as server:
        page = browser.new_page()
        page.goto(f"{server.url}/v2/")
        send(page, "hello")
        page.wait_for_selector(".msg.assistant .answer:has-text('Done.')")
        thought = page.locator(".msg.assistant .step.thought")
        assert thought.inner_text() == "Let me **check**."
        assert thought.locator("strong").count() == 0
