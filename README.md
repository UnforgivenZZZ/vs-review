# Pair Review 0.4.0

A local-first reimplementation of Pair Review 0.4.0 using **Agent Skill + Python CLI + a thin VS Code host**. Agents submit complete candidate files and read published feedback through the local `pair-review` CLI, while reviewers inspect full diffs, discuss individual lines, draft Accept/Reject decisions, and apply changes through Submit in the current VS Code window. No MCP server is required.

## Architecture

```text
Agent Skill
   │ Guides proposals, replies, revisions, and CLI usage
   ▼
pair-review CLI ─────────┐
 propose / revise        │ Shares the Python core and .pair-review data
 feedback / reply        │
 progress / clear        │
                         ▼
VS Code thin host ── JSON-lines ── Python review bridge ── wake adapter
 Webview / native diff          draft / submit / inline comments  │
 Comments API                   conflict checks / atomic writes   ▼
                                                        Agent CLI resume
                                                        (same session)
```

All review rules and file writes live in the Python code under `src/pair_review/`. The `vscode/` directory only adapts VS Code APIs. An embedded window and native Comments API require a JavaScript host, but that host does not contain a second review engine.

The CLI only exposes agent operations: `propose`, `revise`, `feedback`, `progress`, `clear-progress`, `reply`, and `reply-thread`. Accept, Reject, Submit, and draft modification exist only in the VS Code review UI; agents cannot approve their own changes through the CLI.

## Features

- Full original, proposed, and submitted-result previews. The submitted result includes only accepted decisions that have been submitted.
- One review tab per file change, with per-hunk Accept, Reject, and Undo.
- Comment-driven `revise` updates refresh the existing tab and preserve every prior comment and reply with revision labels; superseded snapshots and state are archived.
- File-centric grouping: one outer group per file, internal hunk IDs hidden from the UI, and a file-scoped Compare full files action on the file bar.
- Diff syntax colors for keywords, statements, strings, numbers, and comments remain visible over added/removed line backgrounds.
- Distinct reviewer and agent cards with colored borders, role badges, and live thinking cards that disappear after the corresponding formal reply.
- Isolation between drafts and submitted feedback, with submission scopes for one hunk, one thread, one comment, or the entire proposal.
- Inline single-line and multi-line discussions on either the original or proposed side, preserving `threadId`, line ranges, side, and `quotedCode`.
- Automatic display of agent `reply-thread` responses in the original thread and review panel without refreshing.
- CLI wake adapters that push published feedback back into the agent's own session for OpenCode, Claude Code, Codex CLI, and Qwen Code with no agent polling or wait command, plus custom adapter commands. Wake adapters are agent-specific: each code agent CLI has its own non-interactive command format, session resume syntax, and permission/approval flags, so a new agent or a CLI change requires adapting its adapter parameters.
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
2. Run `pair-review propose --target <path> --candidate <path> --title <intent> --agent <agent> --session <session>` while leaving the source file unchanged.
3. Open the review panel and full diff automatically in the current VS Code window.
4. End the turn without polling. When the reviewer publishes a decision or comment, the bridge wakes the same agent session through its CLI with a `[pair-review]` prompt; the agent runs `pair-review feedback`, then responds through `reply`/`reply-thread` or `revise`.
5. After the reviewer submits, let the Python core apply the accepted hunks. A comment or draft never constitutes approval.

### CLI commands

All commands print JSON to stdout. Errors print JSON to stderr and exit non-zero.

| Command | Purpose |
| --- | --- |
| `pair-review propose --target <path> --candidate <path> [--title ...] [--agent ...] [--session ...]` | Create a single-file proposal from a complete candidate without modifying the source file |
| `pair-review revise <proposal_id> --candidate <path> [--title ...] [--agent ...] [--session ...]` | Refresh the same proposal and tab in place while preserving discussion history |
| `pair-review feedback <proposal_id>` | Read submitted decisions and published comments |
| `pair-review progress <proposal_id> --summary <text> [--hunk <h1\|general>] [--thread-id <id>] [--agent ...]` | Publish a short live reasoning/work summary without changing feedback or source files |
| `pair-review clear-progress <proposal_id> [--hunk ...] [--thread-id ...] [--agent ...]` | Clear an unfinished summary when no formal reply will be sent |
| `pair-review reply <proposal_id> --hunk <hunk> (--body <text> \| --body-file <path\|->) [--agent ...]` | Reply to a hunk or the general discussion |
| `pair-review reply-thread <proposal_id> --thread-id <id> (--body <text> \| --body-file <path\|->) [--agent ...]` | Reply to the exact published inline discussion thread |

Use `--body-file -` to pipe multiline comments or replies over stdin. There is no `wait` or polling command: an idle agent consumes no tokens and the bridge wakes the agent session via CLI only after published feedback.

### CLI wake: pushing comments back to the agent session

When the reviewer publishes decisions or comments (`Submit`, `Send comment`, or inline thread submission), the Python core writes a pending event under `.pair-review/wake/outbox/`. The VS Code bridge's `WakeWorker` coalesces events per proposal and spawns the configured CLI adapter for the proposal's `agent`, passing a fixed `[pair-review]` prompt. The prompt never includes raw comment text and never triggers a shell, so comments cannot inject commands. A wake runs only for published reviewer feedback; drafts, progress updates, and agent replies do not trigger one.

Built-in adapters are declared in `src/pair_review/agents.py` and run in the workspace root:

| Agent | With `--session` | Without session (fallback) |
| --- | --- | --- |
| `opencode` | `opencode run --session <session> --auto "<prompt>"` | `opencode run --continue --auto "<prompt>"` |
| `claude` | `claude -p --permission-mode auto --resume <session> "<prompt>"` | `claude -p --permission-mode auto --continue "<prompt>"` |
| `codex` | `codex exec --sandbox workspace-write resume <session> "<prompt>"` | `codex exec --sandbox workspace-write resume --last "<prompt>"` |
| `qwen` / `qwen-code` | `qwen -p "<prompt>" --resume <session> --approval-mode auto-edit --allowed-tools run_shell_command` | `qwen -p "<prompt>" --continue --approval-mode auto-edit --allowed-tools run_shell_command` |

Pass the agent's session ID to `propose`/`revise` as `--session` when available. The CLI also auto-detects common environment variables for the matching agent (`OPENCODE_SESSION_ID`, `QWEN_CODE_SESSION_ID`, `CLAUDE_SESSION_ID`/`CLAUDE_CODE_SESSION_ID`, `CODEX_SESSION_ID`/`CODEX_THREAD_ID`, or generic `PAIR_REVIEW_SESSION_ID`) and detects the agent from `PAIR_REVIEW_AGENT` or those environment variables; otherwise the fallback resumes the most recent session in the workspace. OpenCode clients share the background server, so `opencode run --session <id>` delivers the prompt into the session open in the TUI. For Claude Code, a running background session receives `claude --resume <id> "<prompt>"`; for other foreground TUIs, CLI resume continues the stored conversation in a new process.

Workspace overrides live in `.pair-review/wake.json`:

```json
{
  "enabled": true,
  "prompt": "[pair-review] Reviewer published feedback for proposal {proposal} (revision {proposalRevision}). Run `pair-review feedback {proposal}` and continue. Do not delete files.",
  "adapters": {
    "my-agent": {
      "command": ["my-cli", "resume", "{session}", "--prompt", "{prompt}"],
      "fallback": ["my-cli", "continue", "{prompt}"]
    },
    "qwen": null
  }
}
```

Wake adapters are agent-specific: every code agent CLI has its own non-interactive command format, session resume syntax, and permission/approval flags, so supporting a new agent or following a CLI change means updating that agent's adapter command (and verifying a headless one-shot run can invoke `pair-review`).

Adapter entries can be added or overridden; `null`, `false`, or `{"disabled": true}` disables one. Built-in adapters pass their headless auto-approval flags (`opencode --auto`, `claude --permission-mode auto`, `codex --sandbox workspace-write`, `qwen --approval-mode auto-edit --allowed-tools run_shell_command`) because non-interactive runs have no terminal to answer permission prompts; Qwen Code's `auto` mode does not enable tools in `-p` runs, so its adapter uses `auto-edit` plus a shell tool allowlist. Woken agents can be configured to auto-approve all non-destructive tools while still requiring approval for deletion: for OpenCode, put allow rules first and deletion commands (`rm *`, `rmdir *`, `git clean *`, `git rm *`, `find *-delete*`) last with `"effect": "ask"` in `opencode.json` `permissions`; for other agents pass their equivalent permission/sandbox flags in the adapter command. Wake logs are written to `.pair-review/wake/logs/` and `.pair-review/wake/wake.log`; failed spawns are retained in the outbox with `"status": "failed"`.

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

Tests cover the core state machine, submission scopes, withdrawals and conflicts, inline comments, the `pair-review` CLI end-to-end, wake dispatch/worker behavior, the bridge, and review-page DOM behavior. `test:host` packages the VSIX, installs it into isolated extensions/user-data directories inside the project, and uses a real VS Code Extension Host to verify automatic review, native diffs, inline submission, and source writes. It does not modify your everyday VS Code configuration.

Requirements source: `Pair_Review_Functional_Spec_v0.4.0.pdf`. The original `core.js` and Highlight.js are not bundled. The review engine uses Python `difflib`, `argparse`, and Pygments. Non-Python code only adapts VS Code APIs and Webview interactions.
