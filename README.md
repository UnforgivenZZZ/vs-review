# Pair Review 0.6.0

Two independent coding skills share a local Python CLI and one VS Code extension. Choose the skill for each task.

| Skill | Who starts the design? | When does code change? |
| --- | --- | --- |
| [pair-sketch](skills/pair-sketch/SKILL.md) | You sketch one core module at a time and discuss it with your agent. | Each submission applies to one file. The agent implements the submitted designs in the workspace. Two subagents test and review the completed task. |
| [pair-review](skills/pair-review/SKILL.md) | The agent prepares complete candidate files. | The review engine applies approved hunks when you submit your decisions. |

### Pair Review workflow

Agents submit complete candidate files and read published feedback through the local `pair-review` CLI, while reviewers inspect full diffs, discuss individual lines, draft Approve/Reject decisions, and apply changes through Submit in the current VS Code window. No MCP server is required. Pair Review publishes feedback events to a local topic; each agent starts its own background monitor for the topic using its harness's background-task facility.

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

The proposal review commands are `propose`, `revise`, `feedback`, `progress`, `clear-progress`, `reply`, `reply-thread`, and `subscribe`. Approve, Reject, Submit, and draft modification exist only in the VS Code review UI; agents cannot approve their own changes through the CLI.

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

Restart Qwen Code. The extension exposes `vs-review:pair-review` and `vs-review:pair-sketch`. For OpenCode, Claude Code, Codex CLI, or another agent, copy only the desired folder(s) from `skills/` to the agent's skills directory. For example, to install just Pair Sketch for Codex, copy `skills/pair-sketch/` into `~/.codex/skills/pair-sketch/`. Start the agent and VS Code in the same target project root.

### 3. Install the thin VS Code host

```bash
python3 scripts/package.py
```

In VS Code, select **Extensions: Install from VSIX…** and install the generated `dist/pair-review-mcp-0.6.0.vsix`. The agent and VS Code must open the same project root.

## Pair Sketch usage

Ask the agent to “Use pair-sketch to change cache eviction. Let me design the core logic.” Each file gets its own VS Code editor tab and discussion. Edit a copy of the source directly between the language-specific comments. Pseudocode, unfinished syntax and design notes are welcome.

```python
def get(self, key):
    # BEGIN SKETCH 1 · Sketch how a hit changes recency
    return self.items[key]
    # END SKETCH 1
```

- **Line buttons** jump to the marked sections in the same editor. Multiple locations in one file share one discussion. Files open in the same editor group.
- **Send question** shares just the question with this file's agent thread. Check **Include selection** or **Include sketch** to share code too. The latter sends the entire annotated document. Editing clears the attachment.
- **Submit** sends the current file’s edited sketch as design input to the agent. **Cancel** discards that file’s draft. Neither touches the original source directly or changes another file’s discussion, draft or decision.
- **Pair Sketch: Open Sketch** restores a tab. Unsent edits stay in VS Code workspace storage. The original annotated copy lives at `.pair-review/sketches/<id>/<filename>.sketch`. Its adjacent manifest, replies and local topic log preserve context. Keep `.pair-review/` out of version control.

The agent host must support background task completion notifications for automatic replies and subagents for independent final checks. The skill instructs the agent to launch one test runner and one PR-style reviewer in parallel, wait for both, and report results and unresolved findings. The extension itself does not launch models. Without wake-up support, resume the agent manually to read published state. Without delegation, the agent should disclose the limitation and run local checks.

### Sketch CLI

Use one request per core module. Pass non-overlapping workspace-relative ranges with 1-based inclusive line numbers. Optionally add a `--hint` for each range in the same order.

```bash
pair-review sketch --title "Cache eviction" --prompt "How does recency work?" \
  --source src/cache.py:24-31 --hint "Update recency on a hit" \
  --source src/cache.py:42-47 --hint "Choose the eviction policy" \
  --source tests/test_cache.py:15 --hint "Cover updating an existing entry"
```

This request creates two independent tabs, `cache.py.sketch` and `test_cache.py.sketch`. Syntax and comments follow the filename. For a new file use `pair-review sketch --title "Cache" --prompt "Sketch the interface" --target src/cache.py --language python`. This leaves the source path absent. The optional `--language` overrides filename detection. For formats without comments, markers are sketch-only annotations.

The JSON response lists each file under `sketches`. Top-level fields refer to the first file for single-file callers. Use each entry's own ID, topic and cursor to wait, respond and recover. The session ID may be shared.

```bash
pair-review subscribe "$topic" --session "$sessionId" --after "$topicCursor"
pair-review sketch-reply "$id" --session "$sessionId" --question "$questionId" --body "A cache hit makes that key the most recently used."
pair-review sketch-status "$id" --session "$sessionId"
```

The monitor returns `sketch-question`, `sketch-submitted` (with `sketch`), or `sketch-cancelled` in `kind`. New questions arrive in `comments` with an optional `quotedCode`. After answering, resume from the cursor of the last consumed event. Replies do not wake the monitor. Only the VS Code UI exposes Submit and Cancel. Each annotated sketch accepts up to 1 MiB of UTF-8 text. Edit the template before submitting.

## Pair Review usage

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

Pair Review does not spawn or resume agent processes and ships no per-agent wake adapters. The **agent's Skill** instructs it to start `pair-review subscribe` as a background task using its own harness's background execution feature (the mode that notifies/wakes the session when the task exits), then end its turn. When the task completes, the harness wakes the same session, the agent handles the incremental feedback in the monitor output, and starts a new monitor with the new `topicCursor`. Agents that cannot run background tasks with completion wake-up need their own adaptation; Pair Review does not provide a built-in fallback.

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
