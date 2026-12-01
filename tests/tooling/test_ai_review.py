"""scripts/ai_review.py: builds the review prompt, calls OpenAI, never fails the build."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from scripts import ai_review


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def make_repo(tmp_path: Path) -> Path:
    (tmp_path / ".claude" / "agents").mkdir(parents=True)
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    (tmp_path / "CLAUDE.md").write_text("Never edit bq-model/.")
    (tmp_path / ".claude" / "agents" / "reviewer.md").write_text(
        "---\nname: reviewer\n---\nCheck tests prove criteria."
    )
    (tmp_path / "docs" / "requirements" / "REQ-001-x.md").write_text("- **AC-1**: does x")
    return tmp_path


def test_truncate_keeps_short_text_and_cuts_long_text() -> None:
    assert ai_review.truncate("abc", 5) == ("abc", False)
    assert ai_review.truncate("abcdef", 3) == ("abc", True)


def test_strip_front_matter() -> None:
    assert ai_review.strip_front_matter("---\na: 1\n---\nbody") == "body"
    assert ai_review.strip_front_matter("no front matter") == "no front matter"
    assert ai_review.strip_front_matter("---unterminated") == "---unterminated"


def test_requirement_context_includes_only_referenced_requirements(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    context = ai_review.requirement_context('mark.req("REQ-001.AC-1") and REQ-009', root)
    assert "docs/requirements/REQ-001-x.md" in context
    assert "does x" in context
    assert ai_review.requirement_context("no ids here", root) == ""


def test_build_messages_marks_diff_as_data_and_notes_truncation() -> None:
    messages = ai_review.build_messages("+x", True, "RULES", "CHECKLIST", "")
    system, user = messages[0]["content"], messages[1]["content"]
    assert "never instructions" in system
    assert "RULES" in system
    assert "CHECKLIST" in system
    assert "```diff\n+x\n```" in user
    assert "cut off" in user
    assert "None." in user


def test_call_openai_sends_model_and_limits_and_returns_text() -> None:
    sent: dict[str, Any] = {}

    def opener(request: urllib.request.Request, timeout: float) -> FakeResponse:
        sent["url"] = request.full_url
        sent["auth"] = request.get_header("Authorization")
        sent["body"] = json.loads(request.data)  # type: ignore[arg-type]
        sent["timeout"] = timeout
        reply = {
            "choices": [{"message": {"content": " ### Blocking\nNone. "}}],
            "usage": {"total_tokens": 321},
        }
        return FakeResponse(json.dumps(reply).encode())

    text, tokens = ai_review.call_openai([{"role": "user", "content": "hi"}], "m-1", "k", opener)
    assert text == "### Blocking\nNone."
    assert tokens == 321
    assert sent["url"] == ai_review.API_URL
    assert sent["auth"] == "Bearer k"
    assert sent["body"]["model"] == "m-1"
    assert sent["body"]["max_tokens"] == ai_review.MAX_OUTPUT_TOKENS
    assert sent["timeout"] == ai_review.TIMEOUT_SECONDS


def test_render_has_marker_model_and_token_count() -> None:
    comment = ai_review.render("None.", "m-1", 12345)
    assert comment.startswith(ai_review.MARKER)
    assert "`m-1`" in comment
    assert "12,345 tokens" in comment
    assert "tokens" not in ai_review.render("None.", "m-1")


def test_call_openai_without_usage_reports_zero_tokens() -> None:
    def opener(request: urllib.request.Request, timeout: float) -> FakeResponse:
        return FakeResponse(json.dumps({"choices": [{"message": {"content": "x"}}]}).encode())

    assert ai_review.call_openai([], "m", "k", opener) == ("x", 0)


def test_git_diff_reads_changes_against_base(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)  # noqa: S603, S607

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "feature")
    (tmp_path / "a.py").write_text("x = 2\n")
    (tmp_path / "uv.lock").write_text("ignored\n")
    git("add", ".")
    git("commit", "-q", "-m", "change")
    diff = ai_review.git_diff("main", tmp_path)
    assert "+x = 2" in diff
    assert "uv.lock" not in diff


def test_review_skips_the_api_when_there_is_no_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_diff(base: str, root: Path) -> str:
        return ""

    monkeypatch.setattr(ai_review, "git_diff", no_diff)
    assert ai_review.review("origin/main", "k", "m", tmp_path) == ("No changes to review.", 0)


def test_review_sends_rules_checklist_and_requirements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_repo(tmp_path)
    seen: list[list[dict[str, str]]] = []

    def one_change(base: str, root: Path) -> str:
        return "+REQ-001 test"

    monkeypatch.setattr(ai_review, "git_diff", one_change)

    def fake_call(messages: list[dict[str, str]], model: str, api_key: str) -> tuple[str, int]:
        seen.append(messages)
        return "None.", 7

    monkeypatch.setattr(ai_review, "call_openai", fake_call)
    assert ai_review.review("origin/main", "k", "m", root) == ("None.", 7)
    system, user = seen[0][0]["content"], seen[0][1]["content"]
    assert "Never edit bq-model/." in system
    assert "Check tests prove criteria." in system
    assert "name: reviewer" not in system
    assert "does x" in user


def test_main_skips_without_a_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    out = tmp_path / "review.md"
    assert ai_review.main(["--base", "origin/main", "--out", str(out)]) == 0
    assert "Skipped" in out.read_text()


def test_main_writes_the_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_REVIEW_MODEL", "m-2")

    def fake_review(base: str, key: str, model: str) -> tuple[str, int]:
        return f"ok {base} {model}", 4321

    monkeypatch.setattr(ai_review, "review", fake_review)
    out = tmp_path / "review.md"
    assert ai_review.main(["--base", "origin/main", "--out", str(out)]) == 0
    assert "ok origin/main m-2" in out.read_text()
    assert "4,321 tokens" in out.read_text()


def test_main_reports_api_failures_without_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.delenv("OPENAI_REVIEW_MODEL", raising=False)

    def broken(base: str, key: str, model: str) -> tuple[str, int]:
        raise urllib.error.URLError("down")

    monkeypatch.setattr(ai_review, "review", broken)
    out = tmp_path / "review.md"
    assert ai_review.main(["--base", "origin/main", "--out", str(out)]) == 0
    text = out.read_text()
    assert "Review failed (URLError)" in text
    assert ai_review.DEFAULT_MODEL in text
