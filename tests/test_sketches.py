from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pair_review import core, sketches, topics
from pair_review.bridge import ReviewBridge


def test_sketch_and_review_are_independent(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", session="same")
    sketch = sketches.create(workspace, "Plan", "Use pseudocode", "same", "opencode")
    other = sketches.create(workspace, "Other", "Another module", "same", "opencode")
    identifier = sketch["id"]
    assert len({item["topic"] for item in (proposal, sketch, other)}) == 3
    with pytest.raises(ValueError, match="session"):
        sketches.state(workspace, identifier, "someone-else")
    with pytest.raises(ValueError, match="session"):
        sketches.reply(workspace, identifier, "someone-else", "q", "hello")
    with pytest.raises(ValueError, match="Unknown sketch question"):
        sketches.reply(workspace, identifier, "same", "q", "hello")
    with pytest.raises(ValueError, match="Sketch"):
        sketches.act(workspace, identifier, "submit", code="   ")
    with pytest.raises(ValueError, match="Question"):
        sketches.act(workspace, identifier, "ask", body="")
    with pytest.raises(ValueError, match="Invalid sketch ID"):
        sketches.state(workspace, "../a")
    assert topics.cursor(workspace, sketch["topic"]) == "0"
    sketches.act(workspace, identifier, "ask", "What's next?")
    assert topics.cursor(workspace, proposal["topic"]) == "0"
    assert topics.cursor(workspace, other["topic"]) == "0"


def test_cancel_is_terminal_and_never_shares_draft(workspace: Path):
    sketch = sketches.create(workspace, "Design", "Sketch it", "s", "agent")
    identifier = sketch["id"]
    state = sketches.act(workspace, identifier, "cancel", code="secret", body="private")
    assert state["status"] == "cancelled"
    assert state["sketch"] is None
    event = topics.subscribe(workspace, sketch["topic"], "s", after="0", timeout=1)
    assert event["kind"] == "sketch-cancelled"
    assert "secret" not in str(event) and "private" not in str(event)
    for action in ("ask", "submit", "cancel"):
        with pytest.raises(ValueError, match="already closed"):
            sketches.act(workspace, identifier, action, "hello", "code")
    with pytest.raises(ValueError, match="cancelled"):
        sketches.reply(workspace, identifier, "s", "q", "answer")


def test_concurrent_terminal_actions_have_one_winner(workspace: Path):
    sketch = sketches.create(workspace, "Design", "Sketch it", "s", "agent")

    def finish(action):
        try:
            return sketches.act(workspace, sketch["id"], action, code="class A(")["status"]
        except ValueError as exc:
            assert "already closed" in str(exc)
            return "closed"

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(finish, ["submit", "cancel"])).count("closed") == 1
    assert len(topics.events_after(workspace, sketch["topic"], "0")) == 1


def test_subscribe_includes_questions_between_polls_and_terminal_event(workspace: Path):
    sketch = sketches.create(workspace, "Design", "Sketch it", "s", "agent")
    identifier = sketch["id"]
    sketches.act(workspace, identifier, "ask", "1")
    sketches.act(workspace, identifier, "ask", "2")
    sketches.act(workspace, identifier, "submit", code="class Cache(\u2028  未完成")
    event = topics.subscribe(workspace, sketch["topic"], "s", after="0", timeout=1)
    assert event["kind"] == "sketch-submitted"
    assert event["sketch"] == "class Cache(\u2028  未完成"
    assert [m["body"] for m in event["comments"]] == ["1", "2"]
    assert event["topicCursor"] == topics.cursor(workspace, sketch["topic"])
    with pytest.raises(ValueError, match="already closed"):
        sketches.act(workspace, identifier, "cancel")


def test_sketch_html_treats_prompts_and_messages_as_text(workspace: Path):
    payload = "</script><script>alert(1)</script>"
    sketch = sketches.create(workspace, payload, payload, "s", "agent")
    sketches.act(workspace, sketch["id"], "ask", payload)
    html = ReviewBridge(workspace).handle("loadSketch", {"id": sketch["id"]})["html"]
    assert payload not in html
    assert "&lt;/script&gt;" in html
    assert "Content-Security-Policy" in html
