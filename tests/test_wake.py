from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from pair_review import core, wake


class FakeProcess:
    pid = 4242

    def poll(self):
        return None


def outbox_events(workspace: Path) -> list[dict]:
    directory = wake.outbox_dir(workspace)
    if not directory.exists():
        return []
    return [json.loads(file.read_text(encoding="utf-8")) for file in sorted(directory.glob("*.json"))]


def test_published_feedback_wakes_the_agents_own_session(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "ONE\ntwo\nthree\nFOUR\n", agent="OpenCode", session="ses_current_123")
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": "Please rename this"})
    assert outbox_events(workspace) == []
    core.submit_review(workspace, proposal["id"], "h1")
    events = outbox_events(workspace)
    assert len(events) == 1
    event = events[0]
    assert event["proposal"] == proposal["id"]
    assert event["agent"] == "OpenCode"
    assert event["sessionId"] == "ses_current_123"
    assert event["status"] == "pending"

    calls = []

    def spawn(argv, cwd, item):
        calls.append((argv, cwd, item))
        return FakeProcess()

    dispatched = wake.dispatch_once(workspace, spawn=spawn)
    assert len(dispatched) == 1
    argv, cwd, item = calls[0]
    assert cwd == workspace.resolve()
    assert argv[0] == "opencode"
    assert argv[1] == "run"
    assert argv[argv.index("--session") + 1] == "ses_current_123"
    assert "--auto" in argv
    prompt = argv[-1]
    assert proposal["id"] in prompt
    assert "Please rename this" not in prompt
    assert outbox_events(workspace) == []


def test_send_comment_and_coalesced_events_use_latest_revision(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "ONE\ntwo\nthree\nFOUR\n", agent="claude", session="claude-session-1")
    core.draft(workspace, proposal["id"], "h1", {"body": "First question"})
    core.send_draft_comment(workspace, proposal["id"], "h1")
    core.draft(workspace, proposal["id"], "h2", {"decision": "rejected", "body": "Second point"})
    core.submit_review(workspace, proposal["id"], "h2")
    assert len(outbox_events(workspace)) == 2
    calls = []

    def spawn(argv, cwd, item):
        calls.append((argv, item))
        return FakeProcess()

    dispatched = wake.dispatch_once(workspace, spawn=spawn)
    assert len(dispatched) == 1
    assert len(calls) == 1
    argv, item = calls[0]
    assert argv[:6] == ["claude", "-p", "--permission-mode", "auto", "--resume", "claude-session-1"]
    assert proposal["id"] in argv[-1]
    assert len(dispatched[0]["events"]) == 2
    assert outbox_events(workspace) == []


def test_headless_wake_adapters_enable_agent_tools(workspace: Path):
    expected = {
        "claude": [("--permission-mode", "auto")],
        "qwen-code": [("--approval-mode", "auto-edit"), ("--allowed-tools", "run_shell_command")],
    }
    for agent, flags in expected.items():
        for session in ("agent-session-1", None):
            proposal = core.submit(workspace, "a.txt", f"new {agent} {session}", agent=agent, session=session)
            core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": ""})
            core.submit_review(workspace, proposal["id"], "h1")
            calls = []
            wake.dispatch_once(workspace, spawn=lambda argv, cwd, item: calls.append(argv) or FakeProcess())
            argv = calls[0]
            for flag, value in flags:
                assert argv[argv.index(flag) + 1] == value


def test_missing_session_uses_cli_continue_fallback(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="codex")
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": ""})
    core.submit_review(workspace, proposal["id"], "h1")
    calls = []
    wake.dispatch_once(workspace, spawn=lambda argv, cwd, item: calls.append(argv) or FakeProcess())
    assert calls[0][:6] == ["codex", "exec", "--sandbox", "workspace-write", "resume", "--last"]
    assert len(calls[0]) == 7
    assert proposal["id"] in calls[0][-1]


def test_wake_config_can_add_and_disable_adapters(workspace: Path):
    config = workspace / ".pair-review" / "wake.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        json.dumps(
            {
                "adapters": {
                    "my-agent": {
                        "command": ["my-cli", "resume", "{session}", "--prompt", "{prompt}"],
                        "fallback": ["my-cli", "continue", "{prompt}"],
                    },
                    "qwen": None,
                }
            }
        ),
        encoding="utf-8",
    )
    proposal = core.submit(workspace, "a.txt", "new", agent="my-agent", session="custom-session")
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": ""})
    core.submit_review(workspace, proposal["id"], "h1")
    calls = []
    wake.dispatch_once(workspace, spawn=lambda argv, cwd, item: calls.append(argv) or FakeProcess())
    assert calls[0][:4] == ["my-cli", "resume", "custom-session", "--prompt"]
    assert len(calls[0]) == 5
    assert proposal["id"] in calls[0][-1]
    qwen = core.submit(workspace, "a.txt", "another", agent="qwen-code", session="qwen-session")
    core.draft(workspace, qwen["id"], "h1", {"decision": "accepted", "body": ""})
    core.submit_review(workspace, qwen["id"], "h1")
    # The disabled qwen adapter must not enqueue a wake event.
    assert outbox_events(workspace) == []


def test_spawn_failure_is_recorded_and_does_not_retry(workspace: Path):
    probe = core.submit(workspace, "a.txt", "new", agent="opencode", session="ses_fail")
    core.draft(workspace, probe["id"], "h1", {"decision": "accepted", "body": ""})
    core.submit_review(workspace, probe["id"], "h1")

    def fail(argv, cwd, item):
        raise FileNotFoundError("opencode")

    wake.dispatch_once(workspace, spawn=fail)
    events = outbox_events(workspace)
    assert len(events) == 1
    assert events[0]["status"] == "failed"
    assert "FileNotFoundError" in events[0]["error"]
    calls = []
    assert wake.dispatch_once(workspace, spawn=lambda argv, cwd, item: calls.append(argv) or FakeProcess()) == []
    assert calls == []


def test_worker_spawns_resume_command(workspace: Path):
    marker = workspace / "woke.txt"
    config = workspace / ".pair-review" / "wake.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    script = "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2], encoding='utf-8')"
    config.write_text(
        json.dumps(
            {
                "adapters": {
                    "worker-agent": {
                        "command": [sys.executable, "-c", script, str(marker), "{prompt}"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    proposal = core.submit(workspace, "a.txt", "new", agent="worker-agent", session="worker-session")
    core.draft(workspace, proposal["id"], "h1", {"decision": "accepted", "body": ""})
    core.submit_review(workspace, proposal["id"], "h1")
    worker = wake.WakeWorker(workspace)
    worker.start()
    try:
        worker.notify()
        deadline = time.time() + 8
        while not marker.exists() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        worker.stop()
    assert marker.exists()
    assert proposal["id"] in marker.read_text(encoding="utf-8")


def test_revise_preserves_or_updates_session_and_rejects_bad_session(workspace: Path):
    proposal = core.submit(workspace, "a.txt", "new", agent="opencode", session="ses_first")
    core.revise(workspace, proposal["id"], "revised")
    assert core.load(workspace, proposal["id"])["sessionId"] == "ses_first"
    core.revise(workspace, proposal["id"], "revised-again", session="ses_second")
    assert core.load(workspace, proposal["id"])["sessionId"] == "ses_second"
    try:
        core.submit(workspace, "a.txt", "bad", agent="opencode", session="bad session\n")
    except ValueError as error:
        assert "session" in str(error).lower()
    else:
        raise AssertionError("invalid session was accepted")
