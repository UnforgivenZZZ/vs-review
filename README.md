# Pair Review MCP 0.4.0

A reimplementation of Pair Review 0.4.0 using **Qwen Skill + Python MCP + a thin VS Code host**. Agents can submit complete candidate files and read published feedback, while reviewers inspect full diffs, discuss individual lines, draft Accept/Reject decisions, and apply changes through Submit in the current VS Code window.

## Architecture

```text
Qwen Skill
   │ Guides proposals, waiting, replies, and revisions
   ▼
Python MCP server ───────┐
 propose / feedback      │ Shares the Python core and .pair-review data
 reply / progress        │
                         ▼
VS Code thin host ── JSON-lines ── Python review bridge ── wake adapter
 Webview / native diff          draft / submit / inline comments  │
 Comments API                   conflict checks / atomic writes   ▼
                                                        Agent CLI resume
                                                        (same session)
```

All review rules and file writes live in the Python code under `src/pair_review/`. The `vscode/` directory only adapts VS Code APIs. An embedded window and native Comments API require a JavaScript host, but that host does not contain a second review engine.

The MCP server does not expose tools for Accept, Reject, Submit, or modifying review drafts. Agents cannot approve their own changes through MCP.

## Features

- Full original, proposed, and submitted-result previews. The submitted result includes only accepted decisions that have been submitted.
- One review tab per file change, with per-hunk Accept, Reject, and Undo.
- Comment-driven `revise` updates refresh the existing tab and preserve every prior comment and reply with revision labels; superseded snapshots and state are archived.
- File-centric grouping: one outer group per file, internal hunk IDs hidden from the UI, and a file-scoped Compare full files action on the file bar.
- Diff syntax colors for keywords, statements, strings, numbers, and comments remain visible over added/removed line backgrounds.
- Distinct reviewer and agent cards with colored borders, role badges, and live thinking cards that disappear after the corresponding formal reply.
- Isolation between drafts and submitted feedback, with submission scopes for one hunk, one thread, one comment, or the entire proposal.
- Inline single-line and multi-line discussions on either the original or proposed side, preserving `threadId`, line ranges, side, and `quotedCode`.
- Automatic display of agent `reply_thread` responses in the original thread and review panel without refreshing.
- CLI wake adapters that push published feedback back into the agent's own session for OpenCode, Claude Code, Codex CLI, and Qwen Code with no agent polling or wait tool, plus custom adapter commands.
- Independent Send comment actions that do not submit other comments or code decisions.
- Draft preservation when submission conflicts occur, preventing newer user work from being overwritten; safe withdrawal for new files.
- UTF-8, BOM, CRLF, new empty files, a 1 MiB file limit, atomic writes, and interrupted-transaction recovery.
- Full-document syntax highlighting through Pygments, preserving multiline comment and string context when rendering diff fragments.

## Installation

Requirements: Python 3.10+, Node.js 18+, [uv](https://docs.astral.sh/uv/), and VS Code 1.90+ with Comments API support.

### 1. Prepare the Python environment

```bash
uv sync
```

`uv run` also prepares dependencies when the MCP server or VS Code bridge starts for the first time. Set `pairReview.uvPath` in VS Code to use an absolute path to the uv executable.

### 2. Install the Qwen Skill and MCP server

```bash
qwen extensions link "/absolute/path/vs-review"
```

Review the local MCP startup configuration shown by the extension, then restart Qwen Code. The Skill is registered as `vs-review:pair-review`, and the MCP server is named `pair-review`. Start Qwen in the target project; `${workspacePath}` becomes the review root.

### 3. Install the thin VS Code host

```bash
python3 scripts/package.py
```

In VS Code, select **Extensions: Install from VSIX…** and install the generated `dist/pair-review-mcp-0.4.0.vsix`. Qwen and VS Code must open the same project root.

## Usage

Ask the agent directly:

```text
Use pair-review to modify src/example.py and separate reading from parsing.
```

The Skill guides the agent through this workflow:

1. Write a complete candidate under `.pair-review/candidates/`.
2. Call MCP `propose` (with `agent` and, when known, `session`) while leaving the source file unchanged.
3. Open the review panel and full diff automatically in the current VS Code window.
4. End the turn without polling. When the reviewer publishes a decision or comment, the bridge wakes the same agent session through its CLI with a `[pair-review]` prompt; the agent calls `feedback`, then responds through `reply`/`reply_thread` or `revise`.
5. After the reviewer submits, let the Python core apply the accepted hunks. A comment or draft never constitutes approval.

### MCP tools

| Tool | Purpose |
| --- | --- |
| `propose` | Create a single-file proposal from a complete candidate without modifying the source file; accepts optional `session` for CLI wake |
| `revise` | Refresh the same proposal and tab in place while preserving discussion history; accepts optional `session` |
| `feedback` | Read submitted decisions and published comments |
| `progress` | Publish a short live reasoning/work summary without changing feedback or source files |
| `clear_progress` | Clear an unfinished summary when no formal reply will be sent |
| `reply` | Reply to a hunk or the general discussion |
| `reply_thread` | Reply to the exact published inline discussion thread |

There is no `wait` or polling tool: an idle agent consumes no tokens and the bridge wakes the agent session via CLI only after published feedback.

### CLI wake: pushing comments back to the agent session

When the reviewer publishes decisions or comments (`Submit`, `Send comment`, or inline thread submission), the Python core writes a pending event under `.pair-review/wake/outbox/`. The VS Code bridge's `WakeWorker` coalesces events per proposal and spawns the configured CLI adapter for the proposal's `agent`, passing a fixed `[pair-review]` prompt. The prompt never includes raw comment text and never triggers a shell, so comments cannot inject commands. A wake runs only for published reviewer feedback; drafts, progress updates, and agent replies do not trigger one.

Built-in adapters (run in the workspace root):

| Agent | With `session` | Without session (fallback) |
| --- | --- | --- |
| `opencode` | `opencode run --session <session> --auto "<prompt>"` | `opencode run --continue --auto "<prompt>"` |
| `claude` | `claude -p --resume <session> "<prompt>"` | `claude -p --continue "<prompt>"` |
| `codex` | `codex exec --sandbox workspace-write resume <session> "<prompt>"` | `codex exec --sandbox workspace-write resume --last "<prompt>"` |
| `qwen` / `qwen-code` | `qwen -p "<prompt>" --resume <session>` | `qwen -p "<prompt>" --continue` |

Pass the agent's session ID to `propose`/`revise` as `session` when available. MCP `propose`/`revise` also auto-detect common environment variables for the matching agent (`OPENCODE_SESSION_ID`, `QWEN_CODE_SESSION_ID`, `CLAUDE_SESSION_ID`/`CLAUDE_CODE_SESSION_ID`, `CODEX_SESSION_ID`/`CODEX_THREAD_ID`, or generic `PAIR_REVIEW_SESSION_ID`); otherwise the fallback resumes the most recent session in the workspace. OpenCode clients share the background server, so `opencode run --session <id>` delivers the prompt into the session open in the TUI. For Claude Code, a running background session receives `claude --resume <id> "<prompt>"`; for other foreground TUIs, CLI resume continues the stored conversation in a new process.

Workspace overrides live in `.pair-review/wake.json`:

```json
{
  "enabled": true,
  "prompt": "[pair-review] Reviewer published feedback for proposal {proposal} (revision {proposalRevision}). Call feedback, reply, and revise if requested. Do not delete files.",
  "adapters": {
    "my-agent": {
      "command": ["my-cli", "resume", "{session}", "--prompt", "{prompt}"],
      "fallback": ["my-cli", "continue", "{prompt}"]
    },
    "qwen": null
  }
}
```

Adapter entries can be added or overridden; `null`, `false`, or `{"disabled": true}` disables one. Woken agents can be configured to auto-approve all non-destructive tools while still requiring approval for deletion: for OpenCode, put allow rules first and deletion commands (`rm *`, `rmdir *`, `git clean *`, `git rm *`, `find *-delete*`) last with `"effect": "ask"` in `opencode.json` `permissions`; for other agents pass their equivalent permission/sandbox flags in the adapter command. Wake logs are written to `.pair-review/wake/logs/` and `.pair-review/wake/wake.log`; failed spawns are retained in the outbox with `"status": "failed"`.

## Data and boundaries

The implementation uses the `.pair-review/proposals/*.dff`, `revisions/`, `state/`, `comments/`, `activity/`, `candidates/`, and `wake/` layout. A `.dff` file is JSON containing the latest complete original and proposed text, not a unified diff. `revisions/` archives every superseded candidate and its review state. Activity events are transient UI updates and do not change the agent feedback revision. `wake/` holds transient outbox events and adapter logs. Add `.pair-review/` to the target project's `.gitignore`.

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

Tests cover the core state machine, submission scopes, withdrawals and conflicts, inline comments, the MCP stdio handshake, the bridge, and review-page DOM behavior. `test:host` packages the VSIX, installs it into isolated extensions/user-data directories inside the project, and uses a real VS Code Extension Host to verify automatic review, native diffs, inline submission, and source writes. It does not modify your everyday VS Code configuration.

Requirements source: `Pair_Review_Functional_Spec_v0.4.0.pdf`. The original `core.js` and Highlight.js are not bundled. The review engine uses the official Python MCP SDK, Python `difflib`, and Pygments. Non-Python code only adapts VS Code APIs and Webview interactions.
