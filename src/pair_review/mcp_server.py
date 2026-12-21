from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import core, wake

mcp = FastMCP(
    "pair-review",
    instructions=(
        "Propose complete candidate files and collaborate through published review feedback. "
        "Pass your agent name and, when known, your session ID to propose/revise so published "
        "feedback can be pushed back into your session via CLI. These tools never expose "
        "reviewer drafts and never accept or reject changes."
    ),
)
_workspace: Path | None = None

_SESSION_ENV = {
    "opencode": ("OPENCODE_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
    "claude": ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
    "codex": ("CODEX_SESSION_ID", "CODEX_THREAD_ID", "PAIR_REVIEW_SESSION_ID"),
    "qwen": ("QWEN_CODE_SESSION_ID", "QWEN_SESSION_ID", "PAIR_REVIEW_SESSION_ID"),
}


def _session_for(agent: str, session: str | None) -> str | None:
    if session:
        return session
    keys = _SESSION_ENV.get(wake.canonical_agent(agent), ("PAIR_REVIEW_SESSION_ID",))
    for key in keys:
        value = os.environ.get(key, "").strip()
        if value and core.SESSION_RE.fullmatch(value):
            return value
    return None


def root() -> Path:
    if _workspace is None:
        raise RuntimeError("Pair Review workspace is not configured")
    return _workspace


def _candidate(candidate: str) -> Path:
    workspace = root().resolve()
    path = Path(candidate)
    resolved = (workspace / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError:
        raise ValueError("Candidate must be inside the workspace") from None
    return resolved


@mcp.tool()
def propose(
    target: str,
    candidate: str,
    title: str = "Agent proposal",
    agent: str = "qwen-code",
    session: str | None = None,
) -> dict[str, Any]:
    """Create an immutable one-file proposal without modifying the target source file."""
    candidate_path = _candidate(candidate)
    after = core.read_text(candidate_path)
    if after is None:
        raise ValueError("Candidate file missing")
    return core.submit(root(), target, after, title, agent, _session_for(agent, session))


@mcp.tool()
def revise(
    proposal_id: str,
    candidate: str,
    title: str | None = None,
    agent: str | None = None,
    session: str | None = None,
) -> dict[str, Any]:
    """Refresh an existing proposal in place while preserving its complete discussion history."""
    candidate_path = _candidate(candidate)
    after = core.read_text(candidate_path)
    if after is None:
        raise ValueError("Candidate file missing")
    if session is None and agent is not None:
        session = _session_for(agent, None)
    return core.revise(root(), proposal_id, after, title, agent, session)


@mcp.tool()
def feedback(proposal_id: str) -> dict[str, Any]:
    """Read only submitted decisions and published comments for a proposal."""
    return core.feedback(root(), proposal_id)


@mcp.tool()
def progress(
    proposal_id: str,
    summary: str,
    hunk: str = "general",
    thread_id: str | None = None,
    agent: str = "qwen-code",
) -> dict[str, Any]:
    """Publish a short reasoning/progress summary without changing review feedback or source files."""
    return core.progress(root(), proposal_id, summary, hunk, thread_id, agent)


@mcp.tool()
def clear_progress(proposal_id: str, hunk: str = "general", thread_id: str | None = None, agent: str = "qwen-code") -> dict[str, Any]:
    """Clear an unfinished summary when no formal reply will be sent."""
    return {"events": core.clear_activity(root(), proposal_id, hunk, agent, thread_id)}


@mcp.tool()
def reply(proposal_id: str, hunk: str, body: str, agent: str = "qwen-code") -> dict[str, Any]:
    """Reply to a hunk or general discussion; use reply_thread for inline discussions."""
    return core.comment(root(), proposal_id, hunk, body, agent)


@mcp.tool()
def reply_thread(proposal_id: str, thread_id: str, body: str, agent: str = "qwen-code") -> dict[str, Any]:
    """Reply to an existing published inline thread while preserving its source anchor."""
    return core.reply_thread(root(), proposal_id, thread_id, body, agent)


def main() -> None:
    global _workspace
    parser = argparse.ArgumentParser(description="Pair Review MCP server")
    parser.add_argument("--workspace", required=True)
    arguments = parser.parse_args()
    _workspace = Path(arguments.workspace).resolve()
    if not _workspace.is_dir():
        parser.error("Workspace root does not exist")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
