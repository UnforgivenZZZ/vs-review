---
name: pair-review
description: Use Pair Review when the user asks for proposal-first coding, candidate review, VS Code approval, or says to use pair-review; submit complete candidates through MCP and collaborate only on published feedback without editing reviewed source files.
---

# Pair Review

Submit complete candidates through the `pair-review` MCP server for review in the user's current VS Code window. The available MCP tools are `propose`, `revise`, `feedback`, `progress`, `clear_progress`, `reply`, and `reply_thread`. There is no polling or wait tool: Pair Review pushes published feedback back into this session through the agent's CLI.

## Propose one logical change

1. Confirm that the `pair-review` MCP server is connected. If it is unavailable, ask the user to install or enable the extension rather than falling back to direct source edits.
2. Read the current source file and write the **complete modified file** under `.pair-review/candidates/` in the project. Keep each proposal focused on one understandable logical change.
3. Call `propose`:
   - `target` is the project-relative source path.
   - `candidate` is the complete candidate path.
   - `title` describes the intent.
   - `agent` is your agent name (`opencode`, `claude`, `codex`, or `qwen-code`).
   - `session` is your current session/thread ID when you can determine it. Read it from your environment or harness (for example `OPENCODE_SESSION_ID`, `QWEN_CODE_SESSION_ID`, `CLAUDE_SESSION_ID`, `CODEX_SESSION_ID`, or `PAIR_REVIEW_SESSION_ID`); if it is unavailable, omit it and Pair Review will use that agent CLI's `--continue`/`--last` fallback.
4. Return the proposal ID, target, and purpose. The VS Code extension automatically opens the review panel and full diff. Do not run `code`, `code -n`, or `open -a`, and do not switch workspaces.

A candidate's existence is not authorization. Keep source files unchanged until reviewer submission. Tests, formatters, and other scripts must not bypass review by writing targets. Do not delete files.

## Stop until a pushed message arrives

After calling `propose`, `revise`, `reply`, or `reply_thread`, **end your turn**. Pair Review pushes a new user message back into this session via your agent CLI when the reviewer publishes decisions or comments. Do not poll for feedback.

When a message starting with `[pair-review]` arrives:

1. Read its proposal ID (and revision), then call `feedback` for that proposal. Act only on submitted decisions and published comments returned by `feedback`. Accept/Reject drafts, `inlineDrafts`, and `state` are private to the reviewer; do not read, modify, or act on them.
2. Answer comments first with `reply_thread` for inline threads (matching `threadId`, preserving `side`, `startLine`, `endLine`, `quotedCode`) and `reply` for hunk or general discussion.
3. If changes are requested, reread the current source, write a complete candidate, and call `revise` with the same proposal ID and the same `agent`/`session` details. The existing review tab refreshes in place and every published comment and reply remains visible with its revision label. Reserve `propose` for an independent file change.
4. The user may submit one hunk at a time and may withdraw previously submitted decisions. Reread `feedback` and the current source file again before continuing any change.

While preparing a response, call `progress` with a short user-facing reasoning or work summary for the same hunk or thread. Update that summary as your understanding advances. Share concise hypotheses, checks, and next steps rather than hidden chain-of-thought or private internal reasoning. Send the completed response through `reply` or `reply_thread`; a successful formal reply automatically hides its corresponding progress summary. If you stop without replying, call `clear_progress` for that scope so the UI does not show a stale thinking state. Your own replies and progress events are not new user tasks.

When multiple proposals remain active, process every proposal mentioned in a pushed message; do not assume an older thread was resolved. Without a concrete development task, wait for the user instead of choosing code changes yourself.
