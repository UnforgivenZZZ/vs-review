from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from pair_review import core, topics


class BridgeProcess:
    def __init__(self, workspace: Path):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "pair_review.bridge", "--workspace", str(workspace)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.next_id = 1

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        assert self.process.stdin is not None and self.process.stdout is not None
        request_id = self.next_id
        self.next_id += 1
        self.process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params or {}}) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("bridge process exited: " + self.process.stderr.read())
        response = json.loads(line)
        assert response["id"] == request_id
        if "error" in response:
            raise AssertionError(response["error"]["message"])
        return response["result"]

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)


def cli(workspace: Path, *arguments: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pair_review.cli", "--workspace", str(workspace), *arguments],
        cwd=workspace,
        input=input_text,
        text=True,
        capture_output=True,
    )


def start_subscribe(workspace: Path, topic: str, session: str, after: str | None) -> subprocess.Popen[str]:
    command = [
        sys.executable,
        "-m",
        "pair_review.cli",
        "--workspace",
        str(workspace),
        "subscribe",
        topic,
        "--session",
        session,
        "--poll",
        "0.05",
    ]
    if after is not None:
        command.extend(["--after", after])
    process = subprocess.Popen(
        command,
        cwd=workspace,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(0.15)
    return process


def finish_subscribe(process: subprocess.Popen[str], timeout: float = 10) -> dict[str, Any]:
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        assert process.returncode == 0, stderr
        return json.loads(stdout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_cli_bridge_topic_monitor_integration(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("ONE\ntwo\nthree\nfour\n", encoding="utf-8")
    proposed = cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--title",
        "Integration review",
        "--agent",
        "opencode",
        "--session",
        "as1",
        "--review-id",
        "cr1",
    )
    assert proposed.returncode == 0, proposed.stderr
    proposal = json.loads(proposed.stdout)
    assert proposal["topic"] == "as1@cr1"
    assert proposal["sessionId"] == "as1"

    bridge = BridgeProcess(workspace)
    monitor = None
    try:
        monitor = start_subscribe(workspace, "as1@cr1", "as1", proposal["topicCursor"])
        assert monitor.poll() is None, "monitor exited before feedback was published"
        bridge.request("draft", {"id": proposal["id"], "hunk": "h1", "value": {"decision": "accepted", "body": "Run the flow"}})
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "one\ntwo\nthree\nfour\n"
        bridge.request("submitReview", {"id": proposal["id"], "scope": "h1"})
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "ONE\ntwo\nthree\nfour\n"
        event = finish_subscribe(monitor)
        assert event["topic"] == "as1@cr1"
        assert event["sessionId"] == "as1"
        assert event["reviewId"] == "cr1"
        assert event["proposal"] == proposal["id"]
        assert event["topicCursor"] == event["id"]
        assert event["decisions"] == [{"hunk": "h1", "status": "accepted"}]
        assert [comment["body"] for comment in event["comments"]] == ["Run the flow"]
        assert event["comments"][0]["hunk"] == "h1"

        feedback = cli(workspace, "feedback", proposal["id"])
        assert feedback.returncode == 0, feedback.stderr
        state = json.loads(feedback.stdout)
        assert state["hunks"][0]["status"] == "accepted"
        assert state["comments"][0]["body"] == "Run the flow"
        assert state["revision"] == event["revision"]

        progress = cli(
            workspace,
            "progress",
            proposal["id"],
            "--hunk",
            "h1",
            "--summary",
            "Reviewing the accepted hunk",
            "--agent",
            "opencode",
        )
        assert progress.returncode == 0
        reply = cli(
            workspace,
            "reply",
            proposal["id"],
            "--hunk",
            "h1",
            "--body-file",
            "-",
            "--agent",
            "opencode",
            input_text="Shell integration reply\n",
        )
        assert reply.returncode == 0, reply.stderr
        state = json.loads(cli(workspace, "feedback", proposal["id"]).stdout)
        assert state["comments"][-1]["body"] == "Shell integration reply\n"

        # Revise via CLI, then arm a fresh monitor on the same session-scoped topic.
        candidate.write_text("REVISED\ntwo\nthree\nfour\n", encoding="utf-8")
        revised = cli(workspace, "revise", proposal["id"], "--candidate", ".pair-review/candidates/a.txt")
        assert revised.returncode == 0, revised.stderr
        revised_result = json.loads(revised.stdout)
        assert revised_result["topic"] == "as1@cr1"
        assert revised_result["proposalRevision"] == 2
        assert revised_result["topicCursor"] == event["id"]
        monitor = start_subscribe(workspace, "as1@cr1", "as1", revised_result["topicCursor"])
        assert monitor.poll() is None, "stale feedback event was replayed after revise"
        bridge.request("draft", {"id": proposal["id"], "hunk": "h1", "value": {"decision": "accepted", "body": "Second round"}})
        bridge.request("submitReview", {"id": proposal["id"], "scope": "all"})
        second = finish_subscribe(monitor)
        assert second["proposalRevision"] == 2
        assert second["revision"] != revised_result["revision"]
        assert second["decisions"] == [{"hunk": "h1", "status": "accepted"}]
        assert [comment["body"] for comment in second["comments"]] == ["Second round"]
        assert (workspace / "a.txt").read_text(encoding="utf-8") == "REVISED\ntwo\nthree\nfour\n"
        final = json.loads(cli(workspace, "feedback", proposal["id"]).stdout)
        assert [comment["body"] for comment in final["comments"][-1:]] == ["Second round"]
    finally:
        if monitor is not None and monitor.poll() is None:
            monitor.kill()
            monitor.wait(timeout=5)
        bridge.close()


def test_two_sessions_never_receive_each_others_feedback(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("NEW\n", encoding="utf-8")
    first = cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "as1",
        "--review-id",
        "cr1",
    )
    assert first.returncode == 0, first.stderr
    first_result = json.loads(first.stdout)
    second = cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "as2",
        "--review-id",
        "cr1",
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert first_result["topic"] == "as1@cr1"
    assert second_result["topic"] == "as2@cr1"

    bridge = BridgeProcess(workspace)
    wrong_monitor = start_subscribe(workspace, "as2@cr1", "as2", second_result["topicCursor"])
    try:
        bridge.request("draft", {"id": first_result["id"], "hunk": "general", "value": {"body": "only as1"}})
        bridge.request("submitReview", {"id": first_result["id"], "scope": "general"})
        time.sleep(0.3)
        assert wrong_monitor.poll() is None
        assert topics.latest(workspace, "as1@cr1")["sessionId"] == "as1"
        assert topics.latest(workspace, "as2@cr1") is None

        bridge.request("draft", {"id": second_result["id"], "hunk": "general", "value": {"body": "only as2"}})
        bridge.request("submitReview", {"id": second_result["id"], "scope": "general"})
        event = finish_subscribe(wrong_monitor)
        assert event["sessionId"] == "as2"
        assert event["proposal"] == second_result["id"]
    finally:
        if wrong_monitor.poll() is None:
            wrong_monitor.kill()
            wrong_monitor.wait(timeout=5)
        bridge.close()


def test_feedback_since_returns_only_new_items_with_locations(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("ONE\ntwo\nthree\nfour\n", encoding="utf-8")
    proposed = cli(
        workspace,
        "propose",
        "--target",
        "a.txt",
        "--candidate",
        ".pair-review/candidates/a.txt",
        "--session",
        "as1",
        "--review-id",
        "cr1",
    )
    assert proposed.returncode == 0, proposed.stderr
    proposal = json.loads(proposed.stdout)
    initial_cursor = proposal["topicCursor"]

    # Publish an inline comment first (no hunk decision).
    inline = core.save_inline_draft(
        workspace,
        proposal["id"],
        {"side": "original", "startLine": 2, "endLine": 3},
        "Inline question",
    )
    core.submit_review(workspace, proposal["id"], f"thread:{inline['threadId']}")
    first = json.loads(cli(workspace, "feedback", proposal["id"], "--since", initial_cursor).stdout)
    assert first["decisions"] == []
    assert len(first["comments"]) == 1
    comment = first["comments"][0]
    assert comment["body"] == "Inline question"
    for field in ("threadId", "side", "startLine", "endLine", "quotedCode", "hunk"):
        assert comment[field] == inline[field]
    assert first["topicCursor"] == topics.latest(workspace, "as1@cr1")["id"]
    cursor_after_first = first["topicCursor"]

    # Publish a hunk decision and comment in a second event.
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "Hunk note"})
    core.submit_review(workspace, proposal["id"], "h1")
    second = json.loads(cli(workspace, "feedback", proposal["id"], "--since", cursor_after_first).stdout)
    assert second["decisions"] == [{"hunk": "h1", "status": "accepted"}]
    assert [item["body"] for item in second["comments"]] == ["Hunk note"]
    assert second["topicCursor"] != cursor_after_first

    # Since the latest cursor, there is nothing new; full feedback still has history.
    empty = json.loads(cli(workspace, "feedback", proposal["id"], "--since", second["topicCursor"]).stdout)
    assert empty["decisions"] == []
    assert empty["comments"] == []
    full = json.loads(cli(workspace, "feedback", proposal["id"]).stdout)
    assert len(full["comments"]) == 2
    assert [hunk["status"] for hunk in full["hunks"]] == ["accepted"]

    unknown = cli(workspace, "feedback", proposal["id"], "--since", "not-a-cursor")
    assert unknown.returncode == 1
    assert "Unknown topic cursor" in json.loads(unknown.stderr)["error"]["message"]


def test_subscribe_settle_batches_burst_and_prints_new_items(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr1")
    monitor = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pair_review.cli",
            "--workspace",
            str(workspace),
            "subscribe",
            "as1@cr1",
            "--session",
            "as1",
            "--after",
            proposal["topicCursor"],
            "--settle",
            "0.5",
            "--poll",
            "0.05",
        ],
        cwd=workspace,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(0.15)
        core.draft(workspace, proposal["id"], "general", {"body": "first comment"})
        core.send_draft_comment(workspace, proposal["id"], "general")
        time.sleep(0.15)
        assert monitor.poll() is None, "subscribe exited before the settle window ended"
        core.draft(workspace, proposal["id"], "h1", {"decision": "rejected", "body": "second comment"})
        core.submit_review(workspace, proposal["id"], "h1")
        event = finish_subscribe(monitor)
        assert event["topicCursor"] == topics.cursor(workspace, "as1@cr1")
        assert event["decisions"] == [{"hunk": "h1", "status": "rejected"}]
        assert [comment["body"] for comment in event["comments"]] == ["first comment", "second comment"]
    finally:
        if monitor.poll() is None:
            monitor.kill()
            monitor.wait(timeout=5)


def test_legacy_session_proposal_without_review_id_recovers_manifest(workspace: Path):
    candidate = workspace / ".pair-review" / "candidates" / "a.txt"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("new", encoding="utf-8")
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="as1", review_id="cr1")
    proposal_file = workspace / ".pair-review" / "proposals" / f"{proposal['id']}.dff"
    data = json.loads(proposal_file.read_text(encoding="utf-8"))
    data.pop("reviewId", None)
    data.pop("topic", None)
    proposal_file.write_text(json.dumps(data), encoding="utf-8")
    topics.meta_path(workspace, "as1@cr1").unlink()

    loaded = core.load(workspace, proposal["id"])
    assert loaded["sessionId"] == "as1"
    assert loaded["reviewId"] == proposal["id"]
    assert loaded["topic"] == f"as1@{proposal['id']}"
    manifest = topics.resolve(workspace, f"as1@{proposal['id']}", "as1")
    assert manifest["proposal"] == proposal["id"]
    state = core.feedback(workspace, proposal["id"])
    assert state["topic"] == f"as1@{proposal['id']}"
    bridge = BridgeProcess(workspace)
    try:
        live = bridge.request("reviewState", {"id": proposal["id"]})
        assert live["feedback"]["topic"] == f"as1@{proposal['id']}"
    finally:
        bridge.close()

    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "legacy works"})
    core.submit_review(workspace, proposal["id"], "h1")
    event = topics.latest(workspace, f"as1@{proposal['id']}")
    assert event is not None
    assert event["proposal"] == proposal["id"]
    assert event["decisions"] == [{"hunk": "h1", "status": "accepted"}]


def test_sketch_cli_bridge_discussion_and_submit(workspace: Path):
    created = cli(workspace, "sketch", "--title", "Eviction", "--prompt", "Sketch the cache API")
    assert created.returncode == 0, created.stderr
    sketch = json.loads(created.stdout)
    identifier, session = sketch["id"], sketch["sessionId"]
    bridge = BridgeProcess(workspace)
    try:
        assert "Your sketch" in bridge.request("loadSketch", {"id": identifier})["html"]
        monitor = start_subscribe(workspace, sketch["topic"], session, "0")
        bridge.request("sketchAction", {"id": identifier, "action": "ask", "body": "Order?", "code": "def get("})
        event = finish_subscribe(monitor)
        assert event["kind"] == "sketch-question" and "sketch" not in event
        question = event["comments"][0]
        assert question["quotedCode"] == "def get("
        result = cli(workspace, "sketch-reply", identifier, "--session", session, "--question", question["id"],
                     "--body-file", "-", input_text="Try an example.\nAccess A twice.")
        assert result.returncode == 0, result.stderr
        state = bridge.request("sketchState", {"id": identifier})
        assert state["status"] == "open" and state["sketch"] is None
        assert state["topicCursor"] == event["topicCursor"]
        assert state["messages"][-1]["questionId"] == question["id"]
        assert state["messages"][-1]["body"] == "Try an example.\nAccess A twice."
        monitor = start_subscribe(workspace, sketch["topic"], session, event["topicCursor"])
        rough = "class Cache(\n  get k -> touch k, return value"
        bridge.request("sketchAction", {"id": identifier, "action": "submit", "code": rough})
        final = finish_subscribe(monitor)
        assert final["kind"] == "sketch-submitted" and final["sketch"] == rough
        assert not final["comments"]
        recovered = json.loads(cli(workspace, "sketch-status", identifier, "--session", session).stdout)
        assert recovered["status"] == "submitted" and recovered["sketch"] == rough
        assert (workspace / "a.txt").read_text() == "one\ntwo\nthree\nfour\n"
        assert not (workspace / ".pair-review" / "proposals").exists()
    finally:
        bridge.close()


def test_sketch_cli_locations_and_new_file_language(workspace: Path):
    source = workspace / "cache file.py"
    source.write_text("# comment\nclass Cache:\n    pass\n", encoding="utf-8")
    request = cli(workspace, "sketch", "--title", "Plan", "--prompt", "Sketch it",
                  "--source", "cache file.py:2-3", "--source", "a.txt:1")
    assert request.returncode == 0, request.stderr
    created = json.loads(request.stdout)
    expected = [
        {"path": "cache file.py", "startLine": 2, "endLine": 3},
        {"path": "a.txt", "startLine": 1, "endLine": 1},
    ]
    assert [s for item in created["sketches"] for s in item["sources"]] == expected
    status = cli(workspace, "sketch-status", created["id"], "--session", created["sessionId"])
    assert json.loads(status.stdout)["sources"] == expected[:1]
    fresh = cli(workspace, "sketch", "--title", "New file", "--prompt", "Outline", "--language", "go")
    assert json.loads(fresh.stdout)["language"] == "go"
    assert json.loads(fresh.stdout)["sources"] == []


def test_three_sketch_tabs_share_a_session_but_not_discussions(workspace: Path):
    names = ["model.py", "train.py", "tests/test_model.py"]
    original = "".join(f"value_{i} = {i}\n" for i in range(1, 500))
    for name in names:
        path = workspace / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(original)
    result = cli(workspace, "sketch", "--session", "demo", "--title", "Activation", "--prompt", "设计接口",
                 "--source", "model.py:53-91", "--hint", "激活函数",
                 "--source", "train.py:63-77", "--hint", "参数",
                 "--source", "train.py:131-139", "--hint", "初始化",
                 "--source", "train.py:327-329", "--hint", "存储",
                 "--source", "train.py:469-485", "--hint", "命令行",
                 "--source", "tests/test_model.py:72-96", "--hint", "单测")
    assert result.returncode == 0, result.stderr
    entries = json.loads(result.stdout)["sketches"]
    assert [entry["target"] for entry in entries] == names
    assert len({entry["topic"] for entry in entries}) == 3
    bridge = BridgeProcess(workspace)
    try:
        for entry, count in zip(entries, [1, 4, 1]):
            tab = bridge.request("loadSketch", {"id": entry["id"]})
            snapshot = Path(entry["file"]).read_text()
            assert snapshot.count("# BEGIN SKETCH") == count
            assert snapshot.count("# END SKETCH") == count
            assert tab["filename"] == Path(entry["file"]).name
            assert "value_499 = 499" in tab["html"]
            bridge.request("sketchAction", {"id": entry["id"], "action": "ask", "body": entry["target"]})
        for entry in entries:
            event = json.loads(cli(workspace, "subscribe", entry["topic"], "--session", "demo",
                                   "--after", "0", "--timeout", "1").stdout)
            assert [c["body"] for c in event["comments"]] == [entry["target"]]
            reply = cli(workspace, "sketch-reply", entry["id"], "--session", "demo",
                        "--question", event["comments"][0]["id"], "--body", "Reply " + entry["target"])
            assert reply.returncode == 0, reply.stderr
        for entry in entries:
            messages = bridge.request("sketchState", {"id": entry["id"]})["messages"]
            assert [m["body"] for m in messages] == [entry["target"], "Reply " + entry["target"]]
            assert (workspace / entry["target"]).read_text() == original
    finally:
        bridge.close()
