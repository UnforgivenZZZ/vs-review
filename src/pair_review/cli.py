from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import core, sketches, topics


def _candidate(workspace: Path, candidate: str) -> Path:
    root = workspace.resolve()
    path = Path(candidate)
    resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise ValueError("Candidate must be inside the workspace") from None
    return resolved


def _agent(arguments: argparse.Namespace) -> str:
    value = getattr(arguments, "agent", None)
    if value and value.strip():
        return value.strip().lower()
    configured = os.environ.get("PAIR_REVIEW_AGENT", "").strip()
    return configured.lower() if configured else "agent"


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

    sketch = subcommands.add_parser("sketch", help="Ask the user to sketch one module in VS Code")
    sketch.add_argument("--title", required=True)
    sketch.add_argument("--prompt", required=True)
    sketch.add_argument("--source", action="append", default=[], metavar="PATH:LINE[-END]",
                        help="Open a project-relative source range (1-based, inclusive). Repeat for more locations, primary first.")
    sketch.add_argument("--hint", action="append", default=[], help="Comment describing the task for each range, in --source order")
    sketch.add_argument("--target", help="Workspace-relative filename for a new module, without creating the source")
    sketch.add_argument("--language", help="Syntax override, e.g. python or typescript. Use for new modules without a source.")
    sketch.add_argument("--session")
    sketch.add_argument("--agent")

    status = subcommands.add_parser("sketch-status", help="Read a sketch and its published discussion")
    status.add_argument("id")
    status.add_argument("--session", required=True)

    answer = subcommands.add_parser("sketch-reply", help="Answer a published sketch question")
    answer.add_argument("id")
    answer.add_argument("--session", required=True)
    answer.add_argument("--question", required=True)
    _add_body(answer)

    propose = subcommands.add_parser("propose", help="Create a single-file proposal without modifying the source")
    propose.add_argument("--target", required=True, help="Project-relative target source path")
    propose.add_argument("--candidate", required=True, help="Complete candidate file inside the workspace")
    propose.add_argument("--title", default="Agent proposal")
    propose.add_argument("--agent", help="Agent name stored on the proposal")
    propose.add_argument("--session", help="Agent session ID; topic is scoped to this session (generated if omitted)")
    propose.add_argument("--review-id", help="Review ID unique within the session (defaults to proposal ID)")

    revise = subcommands.add_parser("revise", help="Refresh a proposal in place while preserving discussion history")
    revise.add_argument("proposal_id")
    revise.add_argument("--candidate", required=True, help="Complete candidate file inside the workspace")
    revise.add_argument("--title")
    revise.add_argument("--agent")

    feedback = subcommands.add_parser("feedback", help="Read submitted decisions and published comments")
    feedback.add_argument("proposal_id")
    feedback.add_argument("--since", help="Only return decisions and comments from topic events after this topicCursor")

    subscribe = subcommands.add_parser("subscribe", help="Wait for the next published feedback event on a topic")
    subscribe.add_argument("topic")
    subscribe.add_argument("--session", required=True, help="Agent session ID that owns the topic")
    subscribe.add_argument("--after", help="Last observed topicCursor; returns immediately if a newer event exists")
    subscribe.add_argument("--settle", type=float, default=0.0, help="After the first event, wait this many quiet seconds for more events")
    subscribe.add_argument("--poll", type=float, default=0.2, help="Local filesystem poll interval in seconds")
    subscribe.add_argument("--timeout", type=float, help="Optional timeout in seconds (default: wait forever)")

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
    if command == "sketch":
        return sketches.create(workspace, arguments.title, arguments.prompt, arguments.session, _agent(arguments),
                               sources=arguments.source, language=arguments.language, hints=arguments.hint, target=arguments.target)
    if command == "sketch-status":
        return sketches.state(workspace, arguments.id, arguments.session)
    if command == "sketch-reply":
        return sketches.reply(workspace, arguments.id, arguments.session, arguments.question, _body(arguments))
    if command == "propose":
        candidate = _candidate(workspace, arguments.candidate)
        after = core.read_text(candidate)
        if after is None:
            raise ValueError("Candidate file missing")
        return core.submit(
            workspace,
            arguments.target,
            after,
            arguments.title,
            _agent(arguments),
            arguments.session,
            arguments.review_id,
        )
    if command == "revise":
        agent = _agent(arguments) if arguments.agent else None
        candidate = _candidate(workspace, arguments.candidate)
        after = core.read_text(candidate)
        if after is None:
            raise ValueError("Candidate file missing")
        return core.revise(workspace, arguments.proposal_id, after, arguments.title, agent)
    if command == "feedback":
        return core.feedback(workspace, arguments.proposal_id, arguments.since)
    if command == "subscribe":
        return topics.subscribe(
            workspace,
            arguments.topic,
            arguments.session,
            arguments.after,
            arguments.poll,
            arguments.timeout,
            arguments.settle,
        )
    if command == "progress":
        return core.progress(
            workspace,
            arguments.proposal_id,
            arguments.summary,
            arguments.hunk,
            arguments.thread_id,
            _agent(arguments),
        )
    if command == "clear-progress":
        return {
            "events": core.clear_activity(
                workspace,
                arguments.proposal_id,
                arguments.hunk,
                _agent(arguments),
                arguments.thread_id,
            )
        }
    if command == "reply":
        return core.comment(
            workspace,
            arguments.proposal_id,
            arguments.hunk,
            _body(arguments),
            _agent(arguments),
        )
    if command == "reply-thread":
        return core.reply_thread(
            workspace,
            arguments.proposal_id,
            arguments.thread_id,
            _body(arguments),
            _agent(arguments),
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
