from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import agents, core


def _candidate(workspace: Path, candidate: str) -> Path:
    root = workspace.resolve()
    path = Path(candidate)
    resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise ValueError("Candidate must be inside the workspace") from None
    return resolved


def _body(arguments: argparse.Namespace) -> str:
    if arguments.body is not None:
        return arguments.body
    if arguments.body_file == "-":
        return sys.stdin.read()
    return Path(arguments.body_file).read_text(encoding="utf-8")


def _add_body(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--body", help="Comment text")
    group.add_argument("--body-file", help="File containing comment text, or - for stdin")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pair-review", description="Pair Review agent CLI")
    parser.add_argument("--workspace", default=".", help="Workspace root (defaults to the current directory)")
    subcommands = parser.add_subparsers(dest="command", required=True)

    propose = subcommands.add_parser("propose", help="Create a single-file proposal without modifying the source")
    propose.add_argument("--target", required=True, help="Project-relative target source path")
    propose.add_argument("--candidate", required=True, help="Complete candidate file inside the workspace")
    propose.add_argument("--title", default="Agent proposal")
    propose.add_argument("--agent", help="Agent name (defaults to auto-detection)")
    propose.add_argument("--session", help="Agent session/thread ID for CLI wake")

    revise = subcommands.add_parser("revise", help="Refresh a proposal in place while preserving discussion history")
    revise.add_argument("proposal_id")
    revise.add_argument("--candidate", required=True, help="Complete candidate file inside the workspace")
    revise.add_argument("--title")
    revise.add_argument("--agent")
    revise.add_argument("--session")

    feedback = subcommands.add_parser("feedback", help="Read submitted decisions and published comments")
    feedback.add_argument("proposal_id")

    progress = subcommands.add_parser("progress", help="Publish a short live reasoning/work summary")
    progress.add_argument("proposal_id")
    progress.add_argument("--summary", required=True)
    progress.add_argument("--hunk", default="general")
    progress.add_argument("--thread-id")
    progress.add_argument("--agent")

    clear = subcommands.add_parser("clear-progress", help="Clear an unfinished progress summary")
    clear.add_argument("proposal_id")
    clear.add_argument("--hunk", default="general")
    clear.add_argument("--thread-id")
    clear.add_argument("--agent")

    reply = subcommands.add_parser("reply", help="Reply to a hunk or the general discussion")
    reply.add_argument("proposal_id")
    reply.add_argument("--hunk", required=True)
    _add_body(reply)
    reply.add_argument("--agent")

    reply_thread = subcommands.add_parser("reply-thread", help="Reply to an inline discussion thread")
    reply_thread.add_argument("proposal_id")
    reply_thread.add_argument("--thread-id", required=True)
    _add_body(reply_thread)
    reply_thread.add_argument("--agent")

    return parser


def _dispatch(arguments: argparse.Namespace, workspace: Path) -> Any:
    command = arguments.command
    if command == "propose":
        agent = agents.resolve_agent(arguments.agent)
        session = agents.resolve_session(agent, arguments.session)
        candidate = _candidate(workspace, arguments.candidate)
        after = core.read_text(candidate)
        if after is None:
            raise ValueError("Candidate file missing")
        return core.submit(workspace, arguments.target, after, arguments.title, agent, session)
    if command == "revise":
        agent = agents.resolve_agent(arguments.agent) if arguments.agent else None
        session = arguments.session
        if session is None and agent is not None:
            session = agents.resolve_session(agent, None)
        candidate = _candidate(workspace, arguments.candidate)
        after = core.read_text(candidate)
        if after is None:
            raise ValueError("Candidate file missing")
        return core.revise(workspace, arguments.proposal_id, after, arguments.title, agent, session)
    if command == "feedback":
        return core.feedback(workspace, arguments.proposal_id)
    if command == "progress":
        return core.progress(
            workspace,
            arguments.proposal_id,
            arguments.summary,
            arguments.hunk,
            arguments.thread_id,
            agents.resolve_agent(arguments.agent),
        )
    if command == "clear-progress":
        return {
            "events": core.clear_activity(
                workspace,
                arguments.proposal_id,
                arguments.hunk,
                agents.resolve_agent(arguments.agent),
                arguments.thread_id,
            )
        }
    if command == "reply":
        return core.comment(
            workspace,
            arguments.proposal_id,
            arguments.hunk,
            _body(arguments),
            agents.resolve_agent(arguments.agent),
        )
    if command == "reply-thread":
        return core.reply_thread(
            workspace,
            arguments.proposal_id,
            arguments.thread_id,
            _body(arguments),
            agents.resolve_agent(arguments.agent),
        )
    raise ValueError(f"Unknown command: {command}")


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    workspace = Path(arguments.workspace).resolve()
    if not workspace.is_dir():
        sys.stderr.write(json.dumps({"error": {"message": "Workspace root does not exist"}}, ensure_ascii=False) + "\n")
        return 2
    try:
        result = _dispatch(arguments, workspace)
    except (OSError, ValueError) as error:
        sys.stderr.write(json.dumps({"error": {"message": str(error)}}, ensure_ascii=False) + "\n")
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
