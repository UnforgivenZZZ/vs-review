from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from pair_review import agents, core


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
        "ses_cli_test",
    )
    assert proposed.returncode == 0, proposed.stderr
    proposal = json.loads(proposed.stdout)
    assert core.read_text(workspace / "a.txt") == "one\ntwo\nthree\nfour\n"
    assert core.load(workspace, proposal["id"])["sessionId"] == "ses_cli_test"

    initial = run_cli(workspace, "feedback", proposal["id"])
    assert initial.returncode == 0
    first = json.loads(initial.stdout)
    revision = first["revision"]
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
    assert json.loads(revised.stdout)["proposalRevision"] == 2
    assert core.load(workspace, proposal["id"])["sessionId"] == "ses_cli_test"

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


def test_agent_registry_canonicalizes_names_and_sessions(monkeypatch):
    assert agents.canonical_agent("Qwen-Code") == "qwen"
    assert agents.canonical_agent("Claude-Code") == "claude"
    assert agents.canonical_agent("OpenCode-CLI") == "opencode"
    assert set(agents.default_adapters()) == {"opencode", "claude", "codex", "qwen"}
    monkeypatch.setenv("OPENCODE_SESSION_ID", "ses_env_1")
    assert agents.resolve_agent("opencode") == "opencode"
    assert agents.resolve_session("opencode") == "ses_env_1"
    assert agents.resolve_session("opencode", "ses_explicit") == "ses_explicit"
