# Pair Review 0.4.0

A local-first reimplementation of Pair Review 0.4.0 using **Agent Skill + Python CLI + a thin VS Code host**. Agents submit complete candidate files and read published feedback through the local `pair-review` CLI, while reviewers inspect full diffs, discuss individual lines, draft Approve/Reject decisions, and apply changes through Submit in the current VS Code window. No MCP server is required. Pair Review publishes feedback events to a local topic; each agent starts its own background monitor for the topic using its harness's background-task facility.

## Architecture

```text
Agent Skill
   │ Guides proposals, replies, revisions, CLI monitor, and background wake-up
   ▼
pair-review CLI ─────────┐
 propose / revise        │ Shares the Python core and .pair-review data
 feedback / reply        │
 progress / subscribe    │
                         ▼
VS Code thin host ── JSON-lines ── Python review bridge
 Webview / native diff          draft / submit / inline comments
 Comments API                   conflict checks / atomic writes
                         │
                         ▼
             .pair-review/topics/<topic>.jsonl
                         ▲
                         │  pair-review subscribe <topic> --session <id> --after <cursor>
                Agent's own background monitor
                (harness completion notification wakes the same session)
```

All review rules and file writes live in the Python code under `src/pair_review/`. The `vscode/` directory only adapts VS Code APIs. An embedded window and native Comments API require a JavaScript host, but that host does not contain a second review engine.

The CLI only exposes agent operations: `propose`, `revise`, `feedback`, `progress`, `clear-progress`, `reply`, `reply-thread`, and `subscribe`. Approve, Reject, Submit, and draft modification exist only in the VS Code review UI; agents cannot approve their own changes through the CLI.

## Features

- Full original, proposed, and submitted-result previews. The submitted result includes only accepted decisions that have been submitted.
- One review tab per file change, with per-hunk Approve, Reject, and Submit controls plus one-click Approve all / Reject all for the whole review; approved/rejected changes are highlighted with VS Code theme background colors.
- Comment-driven `revise` updates refresh the existing tab and preserve every prior comment and reply with revision labels; superseded snapshots and state are archived.
- File-centric grouping: one outer group per file, internal hunk IDs hidden from the UI, and a file-scoped Compare full files action on the file bar.
- Diff syntax colors for keywords, statements, strings, numbers, and comments remain visible over added/removed line backgrounds.
- Distinct reviewer and agent cards with colored borders, role badges, and live thinking cards that disappear after the corresponding formal reply.
- Isolation between drafts and submitted feedback, with submission scopes for one hunk, one thread, one comment, or the entire proposal.
- Inline single-line and multi-line discussions on either the original or proposed side, preserving `threadId`, line ranges, side, and `quotedCode`.
- Automatic display of agent `reply-thread` responses in the original thread and review panel without refreshing.
- Local file-based pub/sub topics: published feedback appends an event to `.pair-review/topics/<topic>.jsonl`; `pair-review subscribe <topic> --session <id> --after <cursor>` waits locally and exits with the new event. Agents run their own background monitor so their harness wakes the same session; Pair Review ships no agent-specific wake adapters and no polling command.
- Independent Send comment actions that do not submit other comments or code decisions.
- Draft preservation when submission conflicts occur, preventing newer user work from being overwritten; safe withdrawal for new files.
- UTF-8, BOM, CRLF, new empty files, a 1 MiB file limit, atomic writes, and interrupted-transaction recovery.
- Full-document syntax highlighting through Pygments, preserving multiline comment and string context when rendering diff fragments.

## Installation

Requirements: Python 3.10+, Node.js 18+, [uv](https://docs.astral.sh/uv/), and VS Code 1.90+ with Comments API support.

### 1. Prepare the Python environment and CLI

```bash
uv sync
uv tool install --editable "/absolute/path/vs-review"
pair-review --help
```

`uv tool install --editable` puts `pair-review` in your uv tool bin (usually `~/.local/bin`); make sure that directory is on the PATH seen by your agent terminal. Alternatively run it as `uv run --project "/absolute/path/vs-review" pair-review ...`, or create a small wrapper script. `uv run` also prepares dependencies when the VS Code bridge starts for the first time; set `pairReview.uvPath` in VS Code to use an absolute path to the uv executable.

### 2. Install the Agent Skill

For Qwen Code:

```bash
qwen extensions link "/absolute/path/vs-review"
```

Restart Qwen Code. The Skill is registered as `vs-review:pair-review`. For OpenCode, Claude Code, Codex CLI, or another agent, copy `skills/pair-review/SKILL.md` to that agent's Skill location. Start the agent and VS Code in the same target project root.

### 3. Install the thin VS Code host

```bash
python3 scripts/package.py
```

In VS Code, select **Extensions: Install from VSIX…** and install the generated `dist/pair-review-mcp-0.4.0.vsix`. The agent and VS Code must open the same project root.

## Usage

Ask the agent directly:

```text
Use pair-review to modify src/example.py and separate reading from parsing.
```

The Skill guides the agent through this workflow:

1. Write a complete candidate under `.pair-review/candidates/`.
2. Run `pair-review propose --target <path> --candidate <path> --title <intent> --agent <agent> --session <session-id> --review-id <review-id>` while leaving the source file unchanged. Save the returned `sessionId`, `topic`, and `topicCursor`.
3. Open the review panel and full diff automatically in the current VS Code window.
4. Start a background task using the agent harness's background execution mode that runs `pair-review subscribe <topic> --session <session-id> --after <topicCursor> --settle 15` and wakes the session when it completes; then end the turn without polling.
5. When the monitor exits after published feedback, its JSON output already contains the new `decisions` and `comments` (and the new `topicCursor`); respond through `reply`/`reply-thread` or `revise`, reusing that `topicCursor` for the next background monitor. Use `pair-review feedback <proposal_id> --since <previousCursor>` only when you need to re-read incremental items.
6. After the reviewer submits, let the Python core apply the accepted hunks. A comment or draft never constitutes approval.

### CLI commands

All commands print JSON to stdout. Errors print JSON to stderr and exit non-zero.

| Command | Purpose |
| --- | --- |
| `pair-review propose --target <path> --candidate <path> [--title ...] [--agent ...] [--session <session-id>] [--review-id <review-id>]` | Create a single-file proposal from a complete candidate without modifying the source file; returns `id`, `sessionId`, `reviewId`, `topic`, `topicCursor`, `revision`, and hunk IDs |
| `pair-review revise <proposal_id> --candidate <path> [--title ...] [--agent ...]` | Refresh the same proposal and tab in place while preserving discussion history, session/review identity, and topic; returns `topic`, `topicCursor`, and `revision` |
| `pair-review feedback <proposal_id>` | Read the full current feedback state; with `--since <topicCursor>`, return only new `decisions` and published `comments` from topic events after that cursor (with location fields) |
| `pair-review subscribe <topic> --session <session-id> [--after <cursor>] [--settle <seconds>] [--poll <seconds>]` | Verify the topic belongs to that session, block locally until a newer event exists, optionally wait `<seconds>` of quiet time to batch a burst, then print the event plus aggregated new `decisions`/`comments` and `topicCursor` and exit; no model call while waiting |
| `pair-review progress <proposal_id> --summary <text> [--hunk <h1\|general>] [--thread-id <id>] [--agent ...]` | Publish a short live reasoning/work summary without changing feedback or source files |
| `pair-review clear-progress <proposal_id> [--hunk ...] [--thread-id ...] [--agent ...]` | Clear an unfinished summary when no formal reply will be sent |
| `pair-review reply <proposal_id> --hunk <hunk> (--body <text> \| --body-file <path\|->) [--agent ...]` | Reply to a hunk or the general discussion |
| `pair-review reply-thread <proposal_id> --thread-id <id> (--body <text> \| --body-file <path\|->) [--agent ...]` | Reply to the exact published inline discussion thread |

Use `--body-file -` to pipe multiline comments or replies over stdin. There is no `wait` or polling command: an idle agent consumes no tokens.

### Topic pub/sub and agent-side monitor

Each proposal has an immutable session-scoped topic derived from its agent session ID and review ID: `<session>@<review>`. `--session` is required for isolation (if omitted at `propose`, a unique `session-...` ID is generated and returned); `--review-id` defaults to the proposal ID. Review IDs are unique within a session (`as1@cr1` cannot be created twice), while different sessions may use the same review ID (`as1@cr1` and `as2@cr1` are separate topics).

When the reviewer publishes decisions or comments (`Submit`, `Send comment`, or inline thread submission), the Python core appends a JSON event to `.pair-review/topics/<topic>.jsonl` and a topic manifest `.pair-review/topics/<topic>.json` binds it to the session, review, and proposal:

```json
{
  "version": 1,
  "id": "<event-uuid>",
  "topic": "as1@cr1",
  "sessionId": "as1",
  "reviewId": "cr1",
  "proposal": "<proposal-id>",
  "proposalRevision": 1,
  "revision": "<feedback-revision-hash>",
  "kind": "feedback",
  "decisions": [{"hunk": "h1", "status": "accepted"}],
  "comments": [{"id": "<comment-id>", "hunk": "h1", "threadId": "<thread-id>", "side": "original", "startLine": 2, "endLine": 3, "quotedCode": "..."}],
  "at": "2026-12-20T00:00:00Z"
}
```

Events contain only the new decisions and published comments for that review action (with their location fields), never full history. Drafts, progress updates, and agent replies do not publish topic events.

`pair-review subscribe <topic> --session <session-id> --after <topicCursor> [--settle 15]`:

- resolves the topic manifest and rejects the subscription if the topic does not belong to `--session`;
- only delivers events whose `topic`, `sessionId`, `reviewId`, and `proposal` match the manifest;
- returns immediately if the topic's latest event ID differs from `--after`;
- otherwise waits by polling the local topic file (default every 0.2 seconds, no model calls);
- with `--settle`, keeps waiting until no new event arrives for that many seconds, coalescing a burst of reviewer comments into one wake-up;
- prints JSON containing the event metadata, aggregated new `decisions`/`comments`, and `topicCursor`, then exits 0;
- when `--after` is omitted, waits for an event published after the subscriber started.

`feedback <proposal_id> --since <topicCursor>` returns the same incremental `decisions`/`comments` shape by aggregating topic events after the cursor, without full comment history. `topicCursor` is the ID of the latest topic event (`"0"` if none). It is returned by `propose`, `revise`, `feedback`, and `subscribe`; using it instead of `revision` avoids replaying an old feedback event after `revise` changes the feedback revision.

Pair Review does not spawn or resume agent processes and ships no per-agent wake adapters. The **agent's Skill** instructs it to start `pair-review subscribe` as a background task using its own harness's background execution feature (the mode that notifies/wakes the session when the task exits), then end its turn. When the task completes, the harness wakes the same session, the agent calls `pair-review feedback <proposal_id>`, handles the published feedback, and starts a new monitor with the new `topicCursor`. Agents that cannot run background tasks with completion wake-up need their own adaptation; Pair Review does not provide a built-in fallback.

## Data and boundaries

The implementation uses the `.pair-review/proposals/*.dff`, `revisions/`, `state/`, `comments/`, `activity/`, `candidates/`, and `topics/` layout. A `.dff` file is JSON containing the latest complete original and proposed text, not a unified diff. `revisions/` archives every superseded candidate and its review state. Activity events are transient UI updates and do not change the agent feedback revision. `topics/` stores per-session/per-review topic manifests and append-only feedback events. Add `.pair-review/` to the target project's `.gitignore`.

The scope matches 0.4.0: UTF-8 text, one file per proposal, and a maximum file size of 1 MiB. Deletion or rename proposals, binary files, permission changes, and multi-file atomic transactions are not supported. Large, complex diffs may fall back to one hunk. This collaboration workflow cannot prevent other processes from writing files directly.

## Development and verification

```bash
uv sync --extra dev
uv run pytest
npm install --ignore-scripts
npm test
npm run check
npm run test:host
python3 scripts/package.py
```

Tests cover the core state machine, submission scopes, withdrawals and conflicts, inline comments, the `pair-review` CLI end-to-end, topic publish/subscribe delivery, the bridge, and review-page DOM behavior. `test:host` packages the VSIX, installs it into isolated extensions/user-data directories inside the project, and uses a real VS Code Extension Host to verify automatic review, native diffs, inline submission, and source writes. It does not modify your everyday VS Code configuration.

Requirements source: `Pair_Review_Functional_Spec_v0.4.0.pdf`. The original `core.js` and Highlight.js are not bundled. The review engine uses Python `difflib`, `argparse`, and Pygments. Non-Python code only adapts VS Code APIs and Webview interactions.
