from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from pair_review import core, topics


def run_cli(workspace: Path, *arguments: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pair_review.cli", "--workspace", str(workspace), *arguments],
        cwd=workspace,
        input=input_text,
        text=True,
        capture_output=True,
    )


def test_cli_end_to_end_without_mcp(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("ONE\ntwo\nthree\nfour\n", encoding="utf-8")
    proposed = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--title",
        "CLI test",
        "--agent",
        "opencode",
        "--session",
        "as1",
        "--review-id",
        "cr1",
    )
    assert proposed.returncode == 0, proposed.stderr
    proposal = json.loads(proposed.stdout)
    assert proposal["sessionId"] == "as1"
    assert proposal["reviewId"] == "cr1"
    assert proposal["topic"] == "as1@cr1"
    assert core.read_text(workspace / "a.txt") == "one\ntwo\nthree\nfour\n"
    loaded = core.load(workspace, proposal["id"])
    assert loaded["sessionId"] == "as1"
    assert loaded["reviewId"] == "cr1"
    assert loaded["topic"] == "as1@cr1"

    initial = run_cli(workspace, "feedback", proposal["id"])
    assert initial.returncode == 0
    first = json.loads(initial.stdout)
    revision = first["revision"]
    assert first["topic"] == "as1@cr1"
    assert first["sessionId"] == "as1"
    assert first["hunks"][0]["status"] == "pending"

    core.comment(workspace, proposal["id"], "h1", "Please explain", "reviewer")
    updated = run_cli(workspace, "feedback", proposal["id"])
    assert updated.returncode == 0
    second = json.loads(updated.stdout)
    assert second["comments"][-1]["body"] == "Please explain"
    assert second["revision"] != revision

    thinking = run_cli(
        workspace,
        "progress",
        proposal["id"],
        "--hunk",
        "h1",
        "--summary",
        "Checking the API contract",
        "--agent",
        "opencode",
    )
    assert thinking.returncode == 0
    assert json.loads(thinking.stdout)["summary"] == "Checking the API contract"
    assert core.activity(workspace, proposal["id"])[0]["hunk"] == "h1"

    replied = run_cli(
        workspace,
        "reply",
        proposal["id"],
        "--hunk",
        "h1",
        "--body-file",
        "-",
        "--agent",
        "opencode",
        input_text="Explanation from stdin\n",
    )
    assert replied.returncode == 0, replied.stderr
    assert json.loads(replied.stdout)["body"] == "Explanation from stdin\n"
    assert core.activity(workspace, proposal["id"]) == []

    inline = core.save_inline_draft(
        workspace,
        proposal["id"],
        {"side": "proposed", "startLine": 1, "endLine": 1},
        "Inline question",
    )
    core.submit_review(workspace, proposal["id"], f"thread:{inline['threadId']}")
    run_cli(
        workspace,
        "progress",
        proposal["id"],
        "--thread-id",
        inline["threadId"],
        "--summary",
        "Reading the quoted code",
        "--agent",
        "opencode",
    )
    threaded = run_cli(
        workspace,
        "reply-thread",
        proposal["id"],
        "--thread-id",
        inline["threadId"],
        "--body",
        "Inline answer",
        "--agent",
        "opencode",
    )
    assert threaded.returncode == 0, threaded.stderr
    assert json.loads(threaded.stdout)["threadId"] == inline["threadId"]
    assert core.activity(workspace, proposal["id"]) == []

    candidate.write_text("revised", encoding="utf-8")
    revised = run_cli(
        workspace,
        "revise",
        proposal["id"],
        "--candidate",
        ".pair-review/candidates/a.txt",
    )
    assert revised.returncode == 0, revised.stderr
    revised_result = json.loads(revised.stdout)
    assert revised_result["proposalRevision"] == 2
    assert revised_result["topic"] == "as1@cr1"
    assert revised_result["sessionId"] == "as1"
    assert revised_result["reviewId"] == "cr1"

    cleared = run_cli(workspace, "clear-progress", proposal["id"])
    assert cleared.returncode == 0
    assert "events" in json.loads(cleared.stdout)

    outside = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        "/outside/candidate",
    )
    assert outside.returncode == 1
    assert "inside the workspace" in json.loads(outside.stderr)["error"]["message"]

    unsupported = run_cli(workspace, "wait", proposal["id"])
    assert unsupported.returncode == 2
    assert "invalid choice" in unsupported.stderr.lower()


def test_cli_reports_missing_candidate_and_workspace_errors(workspace: Path):
    missing = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/missing.txt",
    )
    assert missing.returncode == 1
    assert "missing" in json.loads(missing.stderr)["error"]["message"].lower()
    bad_workspace = subprocess.run(
        [sys.executable, "-m", "pair_review.cli", "--workspace", str(workspace / "missing"), "feedback", "x"],
        text=True,
        capture_output=True,
    )
    assert bad_workspace.returncode == 2


def test_topic_publish_and_subscribe_deliver_updates(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as2", review_id="cr2")
    assert proposal["topic"] == "as2@cr2"
    baseline = proposal["topicCursor"]
    assert baseline == "0"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pair_review.cli",
            "--workspace",
            str(workspace),
            "subscribe",
            "as2@cr2",
            "--session",
            "as2",
            "--after",
            baseline,
            "--poll",
            "0.05",
        ],
        cwd=workspace,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(0.2)
        assert process.poll() is None
        core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "Looks good"})
        core.submit_review(workspace, proposal["id"], "h1")
        stdout, stderr = process.communicate(timeout=8)
        assert process.returncode == 0, stderr
        event = json.loads(stdout)
        assert event["topic"] == "as2@cr2"
        assert event["sessionId"] == "as2"
        assert event["reviewId"] == "cr2"
        assert event["proposal"] == proposal["id"]
        assert event["revision"] == core.feedback(workspace, proposal["id"])["revision"]
        assert event["id"] != baseline
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)

    immediate = run_cli(workspace, "subscribe", "as2@cr2", "--session", "as2", "--after", baseline)
    assert immediate.returncode == 0
    assert json.loads(immediate.stdout)["proposal"] == proposal["id"]


def test_topics_are_isolated_by_session_and_review(workspace: Path):
    first = core.submit(workspace, "a.txt", "one-change", agent="opencode", session="as1", review_id="cr1")
    second = core.submit(workspace, "a.txt", "two-change", agent="opencode", session="as2", review_id="cr1")
    assert first["topic"] == "as1@cr1"
    assert second["topic"] == "as2@cr1"

    # A session cannot subscribe to another session's topic, even with the same review ID.
    wrong = run_cli(workspace, "subscribe", "as1@cr1", "--session", "as2", "--after", first["topicCursor"])
    assert wrong.returncode == 1
    assert "does not belong to this session" in json.loads(wrong.stderr)["error"]["message"]

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pair_review.cli",
            "--workspace",
            str(workspace),
            "subscribe",
            "as2@cr1",
            "--session",
            "as2",
            "--after",
            second["topicCursor"],
            "--poll",
            "0.05",
        ],
        cwd=workspace,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(0.2)
        # Publishing feedback for session as1 must not wake session as2's subscriber.
        core.draft(workspace, first["id"], "general", {"body": "for as1 only"})
        core.submit_review(workspace, first["id"], "general")
        time.sleep(0.25)
        assert process.poll() is None
        # Publishing feedback for as2/cr1 wakes only its own subscriber.
        core.draft(workspace, second["id"], "general", {"body": "for as2 only"})
        core.submit_review(workspace, second["id"], "general")
        stdout, stderr = process.communicate(timeout=8)
        assert process.returncode == 0, stderr
        event = json.loads(stdout)
        assert event["sessionId"] == "as2"
        assert event["reviewId"] == "cr1"
        assert event["proposal"] == second["id"]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_topic_identity_validation_and_feedback_only_publish(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("new", encoding="utf-8")
    bad_session = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "../escape",
        "--review-id",
        "cr1",
    )
    assert bad_session.returncode == 1
    assert "session" in json.loads(bad_session.stderr)["error"]["message"].lower()
    bad_review = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "as1",
        "--review-id",
        "../escape",
    )
    assert bad_review.returncode == 1
    assert "review" in json.loads(bad_review.stderr)["error"]["message"].lower()

    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr3")
    duplicate = run_cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "as1",
        "--review-id",
        "cr3",
    )
    assert duplicate.returncode == 1
    assert "already exists" in json.loads(duplicate.stderr)["error"]["message"].lower()

    assert topics.latest(workspace, "as1@cr3") is None
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "draft"})
    assert topics.latest(workspace, "as1@cr3") is None
    core.comment(workspace, proposal["id"], "h1", "agent reply", "opencode")
    assert topics.latest(workspace, "as1@cr3") is None
    core.draft(workspace, proposal["id"], "general", {"body": "send now"})
    core.send_draft_comment(workspace, proposal["id"], "general")
    event = topics.latest(workspace, "as1@cr3")
    assert event is not None
    assert event["topic"] == "as1@cr3"
    assert event["sessionId"] == "as1"
    assert event["reviewId"] == "cr3"
    assert event["proposal"] == proposal["id"]
    assert event["kind"] == "feedback"
