---
name: pair-review
description: Use Pair Review when the user asks for proposal-first coding, candidate review, VS Code approval, or says to use pair-review; submit complete candidates through the pair-review CLI and collaborate only on published feedback without editing reviewed source files.
---

# Pair Review

Use the local `pair-review` CLI from the project root to submit complete candidate files for review in the user's current VS Code window. There is no MCP server and no polling/wait command: Pair Review pushes published feedback back into this session through the agent CLI.

All commands print JSON to stdout. Errors print JSON to stderr and return a non-zero exit code. Run `pair-review --help` if you need the command list.

## Agent CLI differences

Wake adapters are agent-specific: each coding agent CLI has its own non-interactive command format, session resume syntax, and permission/approval flags. Pair Review ships built-in adapters for OpenCode, Claude Code, Codex CLI, and Qwen Code in `src/pair_review/agents.py`, but when you use a different agent, when an agent's CLI format changes, or when a woken session has tools denied, you must adapt the CLI parameters or override the adapter in `.pair-review/wake.json`. For example, Qwen Code headless `-p` runs need `--approval-mode auto-edit --allowed-tools run_shell_command`, and Claude Code `-p` runs need `--permission-mode auto`. Before relying on wake, verify that a headless one-shot run of the agent can execute `pair-review`.

## Propose one logical change

1. Confirm the `pair-review` CLI is available in your shell. If it is unavailable, ask the user to install/link it rather than falling back to direct source edits.
2. Read the current source file and write the **complete modified file** under `.pair-review/candidates/` in the project. Keep each proposal focused on one understandable logical change.
3. Run:
   ```bash
   pair-review propose \
     --target src/example.py \
     --candidate .pair-review/candidates/src/example.py \
     --title "Describe the intent" \
     --agent opencode \
     --session "$OPENCODE_SESSION_ID"
   ```
   - `--target` is the project-relative source path.
   - `--candidate` is the complete candidate path inside the workspace.
   - `--agent` is your agent name (`opencode`, `claude`, `codex`, or `qwen-code`).
   - `--session` is your current session/thread ID when you can determine it. Read it from your environment or harness (`OPENCODE_SESSION_ID`, `QWEN_CODE_SESSION_ID`, `CLAUDE_SESSION_ID`, `CODEX_SESSION_ID`, or `PAIR_REVIEW_SESSION_ID`). If it is unavailable, omit it and Pair Review uses that agent CLI's `--continue`/`--last` fallback.
4. Return the proposal ID, target, and purpose. The VS Code extension automatically opens the review panel and full diff. Do not run `code`, `code -n`, or `open -a`, and do not switch workspaces.

A candidate's existence is not authorization. Keep source files unchanged until reviewer submission. Tests, formatters, and other scripts must not bypass review by writing targets. Do not delete files.

## Stop until a pushed message arrives

After `propose`, `revise`, `reply`, or `reply-thread`, **end your turn**. Pair Review pushes a new user message back into this session via your agent CLI when the reviewer publishes decisions or comments. Do not poll.

When a message starting with `[pair-review]` arrives:

1. Read its proposal ID (and revision), then run:
   ```bash
   pair-review feedback <proposal_id>
   ```
   Act only on submitted decisions and published comments returned by `feedback`. Accept/Reject drafts, `inlineDrafts`, and `state` are private to the reviewer; do not read, modify, or act on them.
2. Answer comments first:
   - Inline threads: use `pair-review reply-thread <proposal_id> --thread-id <threadId> --body-file -` and pipe the reply body on stdin. Match `threadId` and preserve `side`, `startLine`, `endLine`, and `quotedCode` when understanding the location.
   - Hunk/general discussion: use `pair-review reply <proposal_id> --hunk <hunk> --body-file -`.
3. If changes are requested, reread the current source, write a complete candidate, and run:
   ```bash
   pair-review revise <proposal_id> --candidate <candidate_path>
   ```
   Pass the same `--agent`/`--session` details. The existing review tab refreshes in place and every published comment and reply remains visible with its revision label. Reserve `propose` for an independent file change.
4. The user may submit one hunk at a time and may withdraw previously submitted decisions. Reread `feedback` and the current source file again before continuing any change.

While preparing a response, publish a short user-facing reasoning/work summary for the same hunk or thread:
```bash
pair-review progress <proposal_id> --hunk <h1|general> --summary "Checking the call graph"
```
Update that summary as your understanding advances. Share concise hypotheses, checks, and next steps rather than hidden chain-of-thought or private internal reasoning. A successful formal reply automatically hides its corresponding progress summary. If you stop without replying, clear it so the UI does not show a stale thinking state:
```bash
pair-review clear-progress <proposal_id> --hunk <h1|general>
```
Your own replies and progress events are not new user tasks.

When multiple proposals remain active, process every proposal mentioned in a pushed message; do not assume an older thread was resolved. Without a concrete development task, wait for the user instead of choosing code changes yourself.
